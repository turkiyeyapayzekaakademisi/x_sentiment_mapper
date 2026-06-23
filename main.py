"""
main.py — CLI entry point for the X Sentiment Mapper project.

Subcommands:
  map        Run the Network Mapper for a target X handle.
  pipeline   Run one sentiment pipeline cycle immediately (bypass scheduler).
  schedule   Start the blocking daily scheduler.
  budget     Print today's API budget status.

Example usage:
  python main.py map --handle BBCArabic --max-followers 500
  python main.py pipeline
  python main.py schedule
  python main.py budget
"""
from __future__ import annotations

import argparse
import json
import logging
import sys

# Configure root logger before any local imports that use it
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[logging.StreamHandler(sys.stdout)],
)

logger = logging.getLogger("main")

# Local imports come after logging setup
from config import settings
from services.network_mapper import NetworkMapper
from services.sentiment_pipeline import SentimentPipeline
from utils.budget import DailyBudgetManager


# ------------------------------------------------------------------
# Subcommand handlers
# ------------------------------------------------------------------

def cmd_map(args: argparse.Namespace) -> None:
    """Handle the 'map' subcommand."""
    mapper = NetworkMapper()
    try:
        result = mapper.run(
            handle=args.handle,
            max_followers=args.max_followers,
            max_following=args.max_following,
            save=not args.no_save,
        )
        summary = NetworkMapper.summary(result)
        print(json.dumps(summary, indent=2, ensure_ascii=False))
    except ValueError as exc:
        logger.error("%s", exc)
        sys.exit(1)


def cmd_pipeline(_args: argparse.Namespace) -> None:
    """Handle the 'pipeline' subcommand (single immediate run)."""
    pipeline = SentimentPipeline()
    results = pipeline.run()
    logger.info("Pipeline finished. %d results produced.", len(results))
    if results:
        print(json.dumps(results[0], indent=2, ensure_ascii=False))
        if len(results) > 1:
            print(f"  ... and {len(results) - 1} more (see results/ directory)")


def cmd_schedule(_args: argparse.Namespace) -> None:
    """Handle the 'schedule' subcommand (blocking daily scheduler)."""
    from scheduler.job_runner import start_scheduler
    start_scheduler()


def cmd_budget(_args: argparse.Namespace) -> None:
    """Handle the 'budget' subcommand — print today's API budget status."""
    budget = DailyBudgetManager(
        daily_limit=settings.DAILY_TWEET_READ_BUDGET,
        results_dir=settings.RESULTS_DIR,
    )
    status = {
        "daily_limit": budget.daily_limit,
        "consumed_today": budget.consumed_today,
        "remaining": budget.remaining,
        "is_exhausted": budget.is_exhausted,
        "estimated_cost_usd": round(budget.consumed_today * 0.005, 4),
    }
    print(json.dumps(status, indent=2))


def cmd_search(args: argparse.Namespace) -> None:
    """Handle the 'search' subcommand: fetch from X and publish to RabbitMQ."""
    from services.sentiment_pipeline import build_search_query
    from services.x_client import XClient
    from utils.rabbitmq import RabbitMQManager
    from utils.budget import DailyBudgetManager
    from pathlib import Path
    import json

    cache_file = Path(settings.RESULTS_DIR) / "search_cache.json"
    tweets = []

    if args.use_cache:
        if cache_file.exists():
            try:
                all_cached = json.loads(cache_file.read_text(encoding="utf-8"))
                # Slice up to requested limit
                tweets = all_cached[:args.limit]
                logger.info(
                    "Local cache'den (%s) %d tweet yüklendi (X API ve okuma bütçesi kullanılmadı).",
                    cache_file,
                    len(tweets),
                )
            except Exception as err:
                logger.error("Cache dosyası okunurken hata oluştu: %s. X API'ye bağlanılıyor...", err)
        else:
            logger.warning("Local cache dosyası bulunamadı (%s). X API'ye bağlanılıyor...", cache_file)

    # If cache not used or empty, query X API
    if not tweets:
        budget = DailyBudgetManager(
            daily_limit=settings.DAILY_TWEET_READ_BUDGET,
            results_dir=settings.RESULTS_DIR,
        )

        limit = args.limit
        if not args.no_budget:
            if budget.is_exhausted:
                logger.error("Günlük tweet okuma bütçesi tükendi! Bütçeyi aşmak için --no-budget parametresini kullanabilirsiniz.")
                sys.exit(1)
            if limit > budget.remaining:
                logger.info(
                    "Kalan bütçe (%d), talep edilen limitten (%d) daha az. Limit %d olarak ayarlandı.",
                    budget.remaining,
                    limit,
                    budget.remaining,
                )
                limit = budget.remaining

        query = build_search_query(args.word, lang=args.lang)
        logger.info("X API'den '%s' sorgusu için maks %d tweet aranıyor...", query, limit)

        x_client = XClient()
        tweets = x_client.search_recent_tweets_paginated(query=query, limit=limit)

        if not tweets:
            logger.info("Arama sonucu hiç tweet bulunamadı.")
            return

        logger.info("%d tweet bulundu.", len(tweets))

        # Save the freshly fetched results to local cache
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(json.dumps(tweets, indent=2, ensure_ascii=False), encoding="utf-8")
            logger.info("Arama sonuçları local cache'e kaydedildi: %s", cache_file)
        except Exception as err:
            logger.warning("Cache yazılırken hata oluştu: %s", err)

        if not args.no_budget:
            budget.consume(len(tweets))

    logger.info("Tweetler RabbitMQ kuyruğuna yazılıyor...")
    mq = RabbitMQManager()
    mq.publish_tweets(tweets)
    logger.info("Tweetler RabbitMQ'ya başarıyla gönderildi. İşlemek için 'consume' komutunu çalıştırın.")


def cmd_consume(args: argparse.Namespace) -> None:
    """Handle the 'consume' subcommand: listen to RabbitMQ, analyze via Gemini, write to Excel."""
    from services.sentiment_pipeline import SentimentPipeline
    from models.schemas import TweetData
    from utils.rabbitmq import RabbitMQManager
    from utils.excel import append_sentiment_to_excel
    import time
    from typing import Any

    pipeline = SentimentPipeline()
    mq = RabbitMQManager()
    output_path = args.output

    logger.info("RabbitMQ kuyruğu dinleniyor. Sonuçlar %s dosyasına yazılacak...", output_path)

    def process_tweet(tweet_dict: dict[str, Any]) -> bool:
        try:
            created_at_str = tweet_dict.get("created_at")
            if created_at_str and isinstance(created_at_str, str):
                from datetime import datetime
                tweet_dict["created_at"] = datetime.fromisoformat(created_at_str)

            tweet = TweetData(**tweet_dict)
            logger.info("Tweet %s analiz ediliyor...", tweet.tweet_id)

            sentiment = pipeline.analyse_tweet(tweet)
            if sentiment is None:
                logger.error("Tweet %s analiz edilemedi (Gemini hatası). Yeniden denenecek.", tweet.tweet_id)
                return False

            append_sentiment_to_excel(
                file_path=output_path,
                tweet=tweet_dict,
                sentiment=sentiment.model_dump(),
            )

            logger.info("Tweet %s analiz edildi ve Excel güncellendi.", tweet.tweet_id)
            time.sleep(settings.GEMINI_CALL_DELAY_SECONDS)
            return True

        except Exception as e:
            logger.exception("Tweet işlenirken beklenmeyen hata oluştu: %s", e)
            return False

    mq.start_consuming(process_tweet)


# ------------------------------------------------------------------
# Argument parser setup
# ------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="x_sentiment_mapper",
        description="X (Twitter) network mapper and sentiment analysis pipeline.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # --- map ---
    p_map = sub.add_parser("map", help="Map followers/following for a target handle.")
    p_map.add_argument("--handle", required=True, help="Target X handle (without @).")
    p_map.add_argument(
        "--max-followers",
        type=int,
        default=1000,
        dest="max_followers",
        help="Max followers to fetch (default: 1000).",
    )
    p_map.add_argument(
        "--max-following",
        type=int,
        default=1000,
        dest="max_following",
        help="Max following to fetch (default: 1000).",
    )
    p_map.add_argument(
        "--no-save",
        action="store_true",
        help="Skip persisting the result to disk.",
    )
    p_map.set_defaults(func=cmd_map)

    # --- pipeline ---
    p_pipe = sub.add_parser(
        "pipeline",
        help="Run one sentiment pipeline cycle immediately.",
    )
    p_pipe.set_defaults(func=cmd_pipeline)

    # --- schedule ---
    p_sched = sub.add_parser(
        "schedule",
        help="Start the blocking daily scheduler.",
    )
    p_sched.set_defaults(func=cmd_schedule)

    # --- budget ---
    p_budget = sub.add_parser("budget", help="Print today's API budget status.")
    p_budget.set_defaults(func=cmd_budget)

    # --- search ---
    p_search = sub.add_parser(
        "search",
        help="Search tweets on X and publish them to RabbitMQ queue.",
    )
    p_search.add_argument(
        "--word", "-w",
        required=True,
        help="Keyword to search for on X.",
    )
    p_search.add_argument(
        "--limit", "-l",
        type=int,
        default=100,
        help="Max number of tweets to fetch (default: 100).",
    )
    p_search.add_argument(
        "--lang", "-g",
        default="tr",
        help="Language filter for X search (default: tr).",
    )
    p_search.add_argument(
        "--no-budget",
        action="store_true",
        help="Bypass daily budget checks.",
    )
    p_search.add_argument(
        "--use-cache", "-c",
        action="store_true",
        help="Use locally cached search results instead of fetching from X API.",
    )
    p_search.set_defaults(func=cmd_search)

    # --- consume ---
    p_consume = sub.add_parser(
        "consume",
        help="Consume tweets from RabbitMQ, run sentiment analysis, and save to Excel.",
    )
    p_consume.add_argument(
        "--output", "-o",
        default="results/search_results.xlsx",
        help="Target Excel file path (default: results/search_results.xlsx).",
    )
    p_consume.set_defaults(func=cmd_consume)

    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
