"""
Scheduler module — wraps APScheduler for the daily sentiment pipeline job.

The pipeline runs once per day at SCHEDULE_HOUR:SCHEDULE_MINUTE (UTC).
The scheduler blocks the main thread; run this as a long-lived process
(e.g. a systemd service or Docker container).

Usage:
    from scheduler.job_runner import start_scheduler
    start_scheduler()
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from config import settings
from services.sentiment_pipeline import SentimentPipeline

logger = logging.getLogger(__name__)


def _run_sentiment_pipeline() -> None:
    """
    Scheduled job: instantiate a fresh SentimentPipeline and execute one run.
    Errors are caught so a transient failure does not crash the scheduler.
    """
    logger.info("Scheduled pipeline job triggered.")
    try:
        pipeline = SentimentPipeline()
        results = pipeline.run()
        logger.info("Scheduled run finished: %d results.", len(results))
    except Exception as exc:
        logger.exception("Scheduled pipeline run failed: %s", exc)


def start_scheduler() -> None:
    """
    Start the blocking APScheduler process.

    Registers the daily sentiment pipeline job and blocks indefinitely.
    Send SIGINT / SIGTERM to stop gracefully.
    """
    scheduler = BlockingScheduler(timezone="UTC")

    trigger = CronTrigger(
        hour=settings.SCHEDULE_HOUR,
        minute=settings.SCHEDULE_MINUTE,
        timezone="UTC",
    )

    scheduler.add_job(
        func=_run_sentiment_pipeline,
        trigger=trigger,
        id="daily_sentiment_pipeline",
        name=f"Sentiment pipeline for '{settings.SEARCH_KEYWORD}'",
        replace_existing=True,
        misfire_grace_time=3600,  # allow up to 1-hour late start
    )

    logger.info(
        "Scheduler started. Pipeline will run daily at %02d:%02d UTC.",
        settings.SCHEDULE_HOUR,
        settings.SCHEDULE_MINUTE,
    )

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")
