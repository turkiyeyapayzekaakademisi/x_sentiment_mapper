"""
Core X (Twitter) API v2 client.

Design decisions:
  - Two auth modes:
      app_client  → Bearer Token only (app-only auth).
                    Used for: tweet search, user lookup by username.
      user_client → OAuth 1.0a User Context.
                    Used for: followers / following endpoints.
                    (These endpoints require user context on X API v2.)
  - Pagination is handled manually (not via tweepy.Paginator) so that
    exponential backoff can be applied independently on each page request.
  - Rate limit header hints (x-rate-limit-reset) are respected when present.
"""
from __future__ import annotations

import logging
from collections.abc import Generator
from typing import Any

import tweepy

from config import settings
from utils.backoff import exponential_backoff

logger = logging.getLogger(__name__)

# Fields requested for every user lookup
_USER_FIELDS = ["id", "name", "username", "description", "public_metrics"]

# Fields requested for every tweet lookup
_TWEET_FIELDS = ["id", "text", "author_id", "created_at", "lang"]


class XClient:
    """
    Thin, testable wrapper around tweepy.Client (X API v2).

    Instantiate once and reuse; the underlying tweepy clients are stateless
    with respect to authentication credentials.
    """

    def __init__(self) -> None:
        # App-only client — bearer token, suitable for public read operations
        self._app = tweepy.Client(
            bearer_token=settings.X_BEARER_TOKEN,
            wait_on_rate_limit=False,  # backoff managed by our own decorator
        )
        # User-context client — OAuth 1.0a, required for followers/following
        self._user = tweepy.Client(
            consumer_key=settings.X_API_KEY,
            consumer_secret=settings.X_API_SECRET,
            access_token=settings.X_ACCESS_TOKEN,
            access_token_secret=settings.X_ACCESS_TOKEN_SECRET,
            wait_on_rate_limit=False,
        )

    # ------------------------------------------------------------------
    # User lookup
    # ------------------------------------------------------------------

    @exponential_backoff(max_retries=5)
    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        """
        Look up a public user by their X handle (without the @ prefix).

        Returns a normalized dict or None if the user does not exist.
        Uses app-only auth (bearer token).
        """
        response = self._app.get_user(
            username=username,
            user_fields=_USER_FIELDS,
        )
        if response.data is None:
            logger.warning("User @%s not found.", username)
            return None
        return _normalize_user(response.data)

    # ------------------------------------------------------------------
    # Network graph endpoints (user context required)
    # ------------------------------------------------------------------

    def get_following(
        self, user_id: str, max_results: int = 1000
    ) -> list[dict[str, Any]]:
        """
        Return accounts that *user_id* is following, up to *max_results*.

        Paginates automatically; each page call is individually wrapped
        with exponential backoff via _fetch_user_page().
        """
        return list(
            self._paginate_users(
                endpoint=self._app.get_users_following,
                user_id=user_id,
                max_results=max_results,
                label="following",
            )
        )

    def get_followers(
        self, user_id: str, max_results: int = 1000
    ) -> list[dict[str, Any]]:
        """
        Return accounts that follow *user_id*, up to *max_results*.
        """
        return list(
            self._paginate_users(
                endpoint=self._app.get_users_followers,
                user_id=user_id,
                max_results=max_results,
                label="followers",
            )
        )

    # ------------------------------------------------------------------
    # Tweet search (app-only auth)
    # ------------------------------------------------------------------

    @exponential_backoff(max_retries=5)
    def search_recent_tweets(
        self,
        query: str,
        max_results: int = 10,
    ) -> list[dict[str, Any]]:
        """
        Search tweets from the last 7 days matching *query*.

        X API v2 enforces: 10 ≤ max_results ≤ 100 for recent search.
        The query is built from SEARCH_KEYWORD + optional lang filter
        by the caller; this method takes a raw query string.

        Returns a list of normalized tweet dicts.
        """
        # Clamp to X API limits
        clamped = max(10, min(100, max_results))
        if clamped != max_results:
            logger.debug(
                "search_recent_tweets: clamped max_results %d → %d",
                max_results,
                clamped,
            )

        response = self._app.search_recent_tweets(
            query=query,
            max_results=clamped,
            tweet_fields=_TWEET_FIELDS,
        )

        if not response.data:
            logger.info("No tweets returned for query: %r", query)
            return []

        return [_normalize_tweet(t) for t in response.data]

    def search_recent_tweets_paginated(
        self,
        query: str,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """
        Search recent tweets with pagination up to `limit` records.
        """
        collected: list[dict[str, Any]] = []
        next_token: str | None = None

        while len(collected) < limit:
            remaining = limit - len(collected)
            # clamp page size between 10 and 100 per API specs
            to_fetch = max(10, min(100, remaining))

            page = self._fetch_search_page(
                query=query,
                max_results=to_fetch,
                next_token=next_token,
            )

            if not page or not page.data:
                break

            for tweet in page.data:
                if len(collected) >= limit:
                    break
                collected.append(_normalize_tweet(tweet))

            next_token = getattr(page.meta, "next_token", None) if page.meta else None
            if not next_token:
                break

            logger.info("Fetched %d tweets so far...", len(collected))

        return collected

    @exponential_backoff(max_retries=5)
    def _fetch_search_page(
        self,
        query: str,
        max_results: int,
        next_token: str | None = None,
    ) -> Any:
        """Fetch a single page of recent search results with backoff protection."""
        kwargs: dict[str, Any] = {
            "query": query,
            "max_results": max_results,
            "tweet_fields": _TWEET_FIELDS,
        }
        if next_token:
            kwargs["next_token"] = next_token
        return self._app.search_recent_tweets(**kwargs)

    # ------------------------------------------------------------------
    # Internal pagination machinery

    # ------------------------------------------------------------------

    def _paginate_users(
        self,
        endpoint: Any,
        user_id: str,
        max_results: int,
        label: str = "users",
    ) -> Generator[dict[str, Any], None, None]:
        """
        Manual paginator for followers / following endpoints.

        Each page request is wrapped in _fetch_user_page() which applies
        exponential backoff independently per page — unlike tweepy.Paginator
        which would expose raw exceptions to the caller.
        """
        per_page = min(1000, max_results)  # X API max per page is 1000
        collected = 0
        pagination_token: str | None = None

        while collected < max_results:
            to_fetch = min(per_page, max_results - collected)
            page = self._fetch_user_page(
                endpoint=endpoint,
                user_id=user_id,
                max_results=to_fetch,
                pagination_token=pagination_token,
            )

            if page is None or not page.data:
                logger.debug("No more %s data for user %s.", label, user_id)
                break

            for user in page.data:
                if collected >= max_results:
                    return
                yield _normalize_user(user)
                collected += 1

            # Advance to next page if available
            next_token = getattr(page.meta, "next_token", None) if page.meta else None
            if not next_token:
                break
            pagination_token = next_token
            logger.debug("Fetched page of %s: %d total so far.", label, collected)

        logger.info("Finished fetching %s for user %s: %d records.", label, user_id, collected)

    @exponential_backoff(max_retries=5, base_delay=2.0)
    def _fetch_user_page(
        self,
        endpoint: Any,
        user_id: str,
        max_results: int,
        pagination_token: str | None,
    ) -> Any:
        """
        Execute a single paginated users request with backoff protection.

        Keeping this as a separate decorated method ensures that the backoff
        decorator fires on every individual page request, not just the first.
        """
        kwargs: dict[str, Any] = {
            "id": user_id,
            "max_results": max_results,
            "user_fields": _USER_FIELDS,
        }
        if pagination_token:
            kwargs["pagination_token"] = pagination_token
        return endpoint(**kwargs)


# ------------------------------------------------------------------
# Normalization helpers (keep tweepy objects out of business logic)
# ------------------------------------------------------------------

def _normalize_user(user: Any) -> dict[str, Any]:
    """Convert a tweepy User object to a plain dict."""
    metrics = user.public_metrics or {}
    return {
        "user_id": str(user.id),
        "username": user.username,
        "name": user.name,
        "description": getattr(user, "description", None),
        "followers_count": metrics.get("followers_count"),
        "following_count": metrics.get("following_count"),
    }


def _normalize_tweet(tweet: Any) -> dict[str, Any]:
    """Convert a tweepy Tweet object to a plain dict."""
    return {
        "tweet_id": str(tweet.id),
        "text": tweet.text,
        "author_id": str(tweet.author_id),
        "created_at": tweet.created_at.isoformat() if tweet.created_at else None,
        "lang": getattr(tweet, "lang", None),
    }
