"""
Central configuration module.
All settings are loaded from the .env file via pydantic-settings.
Environment variables are case-insensitive.
"""
from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application-wide settings loaded from environment variables / .env file."""

    # --- X (Twitter) API v2 credentials ---
    X_BEARER_TOKEN: str
    X_API_KEY: str
    X_API_SECRET: str
    X_ACCESS_TOKEN: str
    X_ACCESS_TOKEN_SECRET: str

    # --- Gemini API ---
    GEMINI_API_KEY: str
    GEMINI_MODEL: str = "gemini-2.5-flash"
    # Throttle between sequential Gemini calls to respect free-tier RPM limits
    GEMINI_CALL_DELAY_SECONDS: float = 1.5

    # --- Pipeline budget controls ---
    # X Pay-Per-Use pricing: $0.005 per tweet read.
    # 200 tweets/day ≈ $1.00/day ≈ $30/month.  Adjust to your budget.
    DAILY_TWEET_READ_BUDGET: int = 200
    # X API enforces min=10, max=100 for recent-search per request.
    # Keep this low (10-20) to spread requests and respect the budget.
    TWEETS_PER_SEARCH_PAGE: int = 10
    SEARCH_KEYWORD: str = "Ankara"
    SEARCH_LANG_FILTER: str = "tr"   # Set to "" to disable language filtering

    # --- Scheduler ---
    SCHEDULE_HOUR: int = 8    # Run pipeline daily at 08:00 UTC
    SCHEDULE_MINUTE: int = 0

    # --- Storage ---
    RESULTS_DIR: str = "results"

    # --- RabbitMQ ---
    RABBITMQ_HOST: str = "localhost"
    RABBITMQ_PORT: int = 5672
    RABBITMQ_QUEUE: str = "x_sentiment_queue"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
    )


settings = Settings()
