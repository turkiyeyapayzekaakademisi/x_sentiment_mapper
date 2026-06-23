"""
Exponential backoff utility for X API (Twitter) error handling.

Handles:
  - tweepy.TooManyRequests (HTTP 429) — rate limit exceeded
  - tweepy.TwitterServerError (HTTP 5xx) — transient server errors

Strategy: truncated exponential backoff with optional ±10% jitter to
prevent thundering-herd spikes when multiple workers hit a limit together.
If the response includes a Retry-After or x-rate-limit-reset header, that
value takes precedence over the computed delay.
"""
from __future__ import annotations

import functools
import logging
import random
import time
from collections.abc import Callable
from typing import Any, TypeVar

import tweepy

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


def exponential_backoff(
    max_retries: int = 5,
    base_delay: float = 2.0,
    max_delay: float = 900.0,
    jitter: bool = True,
) -> Callable[[F], F]:
    """
    Decorator that retries a callable on X API rate-limit or server errors.

    Args:
        max_retries: Total attempts before re-raising the last exception.
        base_delay:  Initial sleep duration in seconds (doubles each retry).
        max_delay:   Hard ceiling for the computed delay (default 15 min,
                     matching X API's rate-limit reset window).
        jitter:      Add up to 10 % random noise to avoid coordinated retries.

    Usage:
        @exponential_backoff(max_retries=5)
        def call_x_api(...):
            ...
    """

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            last_exc: Exception | None = None

            for attempt in range(max_retries):
                try:
                    return func(*args, **kwargs)

                except tweepy.TooManyRequests as exc:
                    last_exc = exc
                    if attempt == max_retries - 1:
                        logger.error(
                            "Rate limit not recovered after %d attempts on %s. Raising.",
                            max_retries,
                            func.__name__,
                        )
                        raise

                    # Prefer the header hint if available
                    header_delay = _parse_retry_after(exc)
                    delay = header_delay or min(base_delay * (2**attempt), max_delay)
                    if jitter and not header_delay:
                        delay += random.uniform(0.0, delay * 0.1)

                    logger.warning(
                        "429 on %s (attempt %d/%d). Sleeping %.1fs.",
                        func.__name__,
                        attempt + 1,
                        max_retries,
                        delay,
                    )
                    time.sleep(delay)

                except tweepy.TwitterServerError as exc:
                    last_exc = exc
                    if attempt == max_retries - 1:
                        raise

                    delay = min(base_delay * (2**attempt), max_delay)
                    logger.warning(
                        "5xx on %s (attempt %d/%d). Sleeping %.1fs.",
                        func.__name__,
                        attempt + 1,
                        max_retries,
                        delay,
                    )
                    time.sleep(delay)

            raise last_exc  # type: ignore[misc]

        return wrapper  # type: ignore[return-value]

    return decorator


def _parse_retry_after(exc: tweepy.TooManyRequests) -> float | None:
    """
    Extract wait time from the response headers of a 429 error.

    Checks Retry-After first, then x-rate-limit-reset (Unix timestamp).
    Returns None if no header is available or parsing fails.
    """
    try:
        headers = exc.response.headers  # type: ignore[union-attr]
        if "Retry-After" in headers:
            return float(headers["Retry-After"])
        if "x-rate-limit-reset" in headers:
            remaining = float(headers["x-rate-limit-reset"]) - time.time()
            return max(0.0, remaining)
    except Exception:
        pass
    return None
