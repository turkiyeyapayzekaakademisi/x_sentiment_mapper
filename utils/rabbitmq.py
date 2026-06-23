"""
Utility module for RabbitMQ integrations using Pika.
Handles publishing and consuming tweet data with persistent queues.
"""
from __future__ import annotations

import json
import logging
import pika
from typing import Any, Callable

from config import settings

logger = logging.getLogger(__name__)


class RabbitMQManager:
    """Manages the lifecycle and connection of RabbitMQ queues."""

    def __init__(self) -> None:
        self.host = settings.RABBITMQ_HOST
        self.port = settings.RABBITMQ_PORT
        self.queue = settings.RABBITMQ_QUEUE

    def _get_connection(self) -> pika.BlockingConnection:
        """Establish a connection to RabbitMQ."""
        return pika.BlockingConnection(
            pika.ConnectionParameters(
                host=self.host,
                port=self.port,
                connection_attempts=3,
                retry_delay=2,
            )
        )

    def publish_tweets(self, tweets: list[dict[str, Any]]) -> None:
        """Publish a list of tweets to the persistent queue."""
        if not tweets:
            logger.info("No tweets to publish.")
            return

        connection = self._get_connection()
        channel = connection.channel()
        # Declare queue as durable to survive broker restarts
        channel.queue_declare(queue=self.queue, durable=True)

        for tweet in tweets:
            body = json.dumps(tweet, ensure_ascii=False)
            channel.basic_publish(
                exchange="",
                routing_key=self.queue,
                body=body.encode("utf-8"),
                properties=pika.BasicProperties(
                    delivery_mode=pika.DeliveryMode.Persistent
                ),
            )
            logger.debug("Published tweet %s to RabbitMQ", tweet.get("tweet_id"))

        logger.info("Successfully published %d tweets to queue %r", len(tweets), self.queue)
        connection.close()

    def start_consuming(self, callback: Callable[[dict[str, Any]], bool]) -> None:
        """
        Listen to RabbitMQ queue and consume messages one by one.
        
        The callback must accept a deserialized tweet dict and return True on success,
        which triggers basic_ack, or False on failure, which triggers basic_nack.
        """
        connection = self._get_connection()
        channel = connection.channel()
        channel.queue_declare(queue=self.queue, durable=True)

        # Set prefetch limit to 1 so RabbitMQ doesn't dispatch new messages
        # to this worker until it has acknowledged the previous one
        channel.basic_qos(prefetch_count=1)

        def on_message(ch, method, properties, body) -> None:
            try:
                tweet = json.loads(body.decode("utf-8"))
            except Exception as err:
                logger.error("Failed to parse message body as JSON: %s", err)
                # Acknowledge corrupted messages so they don't block the queue
                ch.basic_ack(delivery_tag=method.delivery_tag)
                return

            logger.info("Received tweet %s from queue.", tweet.get("tweet_id"))
            success = False
            try:
                # Call consumer callback
                success = callback(tweet)
            except Exception as err:
                logger.exception("Error during callback execution: %s", err)

            if success:
                ch.basic_ack(delivery_tag=method.delivery_tag)
                logger.info("Acknowledged tweet %s.", tweet.get("tweet_id"))
            else:
                # Requeue message on failure so it can be retried later
                ch.basic_nack(delivery_tag=method.delivery_tag, requeue=True)
                logger.warning("Nacked tweet %s (requeued).", tweet.get("tweet_id"))

        channel.basic_consume(queue=self.queue, on_message_callback=on_message)
        logger.info("RabbitMQ consumer started. Listening on queue: %s", self.queue)

        try:
            channel.start_consuming()
        except KeyboardInterrupt:
            logger.info("Consumer stopped via KeyboardInterrupt.")
            channel.stop_consuming()
        finally:
            if not connection.is_closed:
                connection.close()
