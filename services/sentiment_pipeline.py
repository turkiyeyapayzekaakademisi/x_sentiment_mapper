"""
Module 2: Scheduled Sentiment Analysis Pipeline

Flow per run:
  1. Check daily budget — abort early if exhausted.
  2. Calculate safe batch size (never exceeds remaining budget).
  3. Build X API search query with keyword + lang filter.
  4. Fetch tweets via XClient.search_recent_tweets().
  5. Consume budget for the fetched count.
  6. For each tweet, call Gemini API with a Pydantic-enforced response schema.
  7. Persist results to a daily NDJSON file.

Gemini structured output guarantee:
  The response_schema parameter forces Gemini to emit valid JSON that
  matches the SentimentResult Pydantic model exactly.  No post-processing
  regex or JSON-extraction heuristics are needed.
"""
from __future__ import annotations

import logging
import time
from typing import Any

from google import genai
from google.genai import types as genai_types

from config import settings
from models.schemas import SentimentResult, TweetData
from services.x_client import XClient
from utils.budget import DailyBudgetManager
from utils.storage import ResultStorage

logger = logging.getLogger(__name__)


class SentimentPipeline:
    """
    Orchestrates the keyword → fetch → analyse → persist pipeline.

    Args:
        x_client:   Injected XClient (default: new instance from settings).
        storage:    Injected ResultStorage.
        budget:     Injected DailyBudgetManager.
        gemini:     Injected google.genai.Client (default: from settings).
    """

    def __init__(
        self,
        x_client: XClient | None = None,
        storage: ResultStorage | None = None,
        budget: DailyBudgetManager | None = None,
        gemini: genai.Client | None = None,
    ) -> None:
        self._x = x_client or XClient()
        self._storage = storage or ResultStorage(settings.RESULTS_DIR)
        self._budget = budget or DailyBudgetManager(
            daily_limit=settings.DAILY_TWEET_READ_BUDGET,
            results_dir=settings.RESULTS_DIR,
        )
        self._gemini = gemini or genai.Client(api_key=settings.GEMINI_API_KEY)

    # ------------------------------------------------------------------
    # Main pipeline entry point
    # ------------------------------------------------------------------

    def run(self) -> list[dict[str, Any]]:
        """
        Execute one pipeline run.

        Returns the list of SentimentResult dicts written this run,
        or an empty list if the budget was exhausted.
        """
        logger.info(
            "Pipeline run started. Budget remaining: %d/%d tweets.",
            self._budget.remaining,
            self._budget.daily_limit,
        )

        # Guard: skip if budget is already spent for today
        if self._budget.is_exhausted:
            logger.warning("Daily budget exhausted. Skipping pipeline run.")
            return []

        # Calculate how many tweets we can safely fetch this run
        batch_size = self._budget.safe_batch_size(
            desired=settings.TWEETS_PER_SEARCH_PAGE,
            api_min=10,
        )
        if batch_size == 0:
            logger.warning("safe_batch_size returned 0. Skipping.")
            return []

        # Build the X API query string
        query = build_search_query(
            keyword=settings.SEARCH_KEYWORD,
            lang=settings.SEARCH_LANG_FILTER,
        )
        logger.info("Searching X for: %r  (max_results=%d)", query, batch_size)

        # Fetch tweets from X
        raw_tweets = self._x.search_recent_tweets(query=query, max_results=batch_size)
        if not raw_tweets:
            logger.info("No tweets returned. Nothing to analyse.")
            return []

        # Register consumption BEFORE analysis so a crash mid-analysis
        # doesn't cause the budget to be re-spent on a restart.
        self._budget.consume(len(raw_tweets))
        logger.info("Fetched %d tweets. Starting Gemini analysis.", len(raw_tweets))

        # Analyse each tweet with Gemini
        results: list[dict[str, Any]] = []
        for tweet_dict in raw_tweets:
            tweet = TweetData(**tweet_dict)
            sentiment = self.analyse_tweet(tweet)
            if sentiment is not None:
                results.append(sentiment.model_dump())
            # Throttle Gemini calls to respect free-tier RPM limits
            time.sleep(settings.GEMINI_CALL_DELAY_SECONDS)

        # Persist
        if results:
            self._storage.save_sentiment_batch(results)

        logger.info(
            "Pipeline run complete. Analysed: %d/%d tweets successfully.",
            len(results),
            len(raw_tweets),
        )
        return results

    # ------------------------------------------------------------------
    # Gemini structured-output analysis
    # ------------------------------------------------------------------

    def analyse_tweet(self, tweet: TweetData) -> SentimentResult | None:
        """
        Submit a single tweet to Gemini for sentiment analysis.

        The response_schema parameter constrains Gemini to return JSON
        that exactly matches the SentimentResult Pydantic model.
        Validation is performed by Pydantic after parsing — if Gemini
        somehow deviates, the error is caught and logged (not raised).

        Returns SentimentResult on success, None on any failure.
        """
        prompt = _build_analysis_prompt(tweet)

        try:
            response = self._gemini.models.generate_content(
                model=settings.GEMINI_MODEL,
                contents=prompt,
                config=genai_types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=SentimentResult,
                    temperature=0.1,  # low temperature for consistent classification
                ),
            )
        except Exception as exc:
            logger.error(
                "Gemini API call failed for tweet %s: %s", tweet.tweet_id, exc
            )
            return None

        # Parse and validate the structured output
        try:
            result = SentimentResult.model_validate_json(response.text)
            # Ensure tweet_id matches the source tweet
            result = result.model_copy(update={"tweet_id": tweet.tweet_id})
            return result
        except Exception as exc:
            logger.error(
                "SentimentResult validation failed for tweet %s: %s\nRaw: %s",
                tweet.tweet_id,
                exc,
                response.text[:200],
            )
            return None


# ------------------------------------------------------------------
# Pure helper functions (no I/O, fully testable)
# ------------------------------------------------------------------

def build_search_query(keyword: str, lang: str = "tr") -> str:
    """
    Construct an X API v2 recent-search query string.

    Automatically excludes retweets and replies to reduce noise.
    Language filter is appended only when lang is non-empty.

    Examples:
        _build_search_query("Ankara", "tr")
        → 'Ankara lang:tr -is:retweet -is:reply'

        _build_search_query("Ankara", "")
        → 'Ankara -is:retweet -is:reply'
    """
    parts = [keyword, "-is:retweet", "-is:reply"]
    if lang:
        parts.insert(1, f"lang:{lang}")
    return " ".join(parts)


def _build_analysis_prompt(tweet: TweetData) -> str:
    """
    Build the Gemini analysis prompt for a single tweet.

    The prompt is intentionally terse — the schema enforces structure,
    so we only need to provide context and the tweet text.
    """
    created = tweet.created_at.strftime("%Y-%m-%d %H:%M UTC") if tweet.created_at else "unknown"
    return (
        f"Aşağıdaki tweet'i analiz et ve duygu durumunu belirle.\n\n"
        f"Tweet ID: {tweet.tweet_id}\n"
        f"Tarih: {created}\n"
        f"İçerik: {tweet.text}\n\n"
        "Yanıtını yalnızca belirtilen JSON şemasına göre döndür."
    )
