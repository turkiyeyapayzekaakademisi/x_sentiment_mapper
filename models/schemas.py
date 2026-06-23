"""
Shared Pydantic schemas used across the project.

SentimentResult is the canonical structured-output contract between the
sentiment pipeline and the Gemini API.  Its shape is enforced at the API
level via the response_schema parameter — Gemini will not deviate from it.
"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class SentimentResult(BaseModel):
    """
    Structured Gemini output schema for tweet sentiment analysis.

    This model is passed directly to the Gemini SDK as response_schema,
    which constrains the model output to valid JSON matching these fields.
    """

    tweet_id: str = Field(description="Unique ID of the analyzed tweet")
    sentiment: Literal["Pozitif", "Negatif", "Nötr"] = Field(
        description="Overall sentiment classification of the tweet"
    )
    sentiment_score: float = Field(
        ge=-1.0,
        le=1.0,
        description=(
            "Continuous sentiment score. "
            "-1.0 = en negatif, 0.0 = nötr, 1.0 = en pozitif"
        ),
    )
    key_topic: str = Field(
        description=(
            "Primary topic detected in the tweet. "
            "Examples: Trafik, Hava Durumu, Siyaset, Belediye, Kültürel Etkinlik, "
            "Ulaşım, Ekonomi, Turizm"
        )
    )
    summary_reason: str = Field(
        description=(
            "One Turkish sentence explaining why this sentiment was assigned."
        )
    )


class TweetData(BaseModel):
    """Normalized tweet payload from X API v2."""

    tweet_id: str
    text: str
    author_id: str
    created_at: datetime | None = None
    lang: str | None = None


class UserData(BaseModel):
    """Normalized user payload from X API v2."""

    user_id: str
    username: str
    name: str
    description: str | None = None
    followers_count: int | None = None
    following_count: int | None = None


class NetworkMapResult(BaseModel):
    """Complete snapshot of a target account's social graph."""

    target_handle: str
    followers: list[UserData] = Field(default_factory=list)
    following: list[UserData] = Field(default_factory=list)
    fetched_at: datetime = Field(default_factory=datetime.utcnow)
