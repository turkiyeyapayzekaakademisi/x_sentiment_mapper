"""
DailyBudgetManager — tracks X API tweet-read consumption per UTC calendar day.

State is persisted to a JSON sidecar file so the counter survives process
restarts within the same day. At midnight UTC the counter auto-resets.

X Pay-Per-Use pricing reference (as of 2026):
  - $0.005 per tweet read
  - $0.01  per profile lookup
  - No hard monthly cap; costs accumulate linearly.

The manager surfaces two key helpers:
  - remaining         → how many reads are left today
  - safe_batch_size() → largest safe fetch that won't exceed the daily limit
"""
from __future__ import annotations

import json
import logging
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)


class DailyBudgetManager:
    """
    Thread-unsafe (single-process) daily read-budget tracker for X API.

    Args:
        daily_limit:  Maximum tweet reads allowed per UTC calendar day.
        results_dir:  Directory where the persistent state file is written.
    """

    _STATE_FILENAME = ".budget_state.json"

    def __init__(self, daily_limit: int, results_dir: str = "results") -> None:
        self._daily_limit = daily_limit
        self._state_file = Path(results_dir) / self._STATE_FILENAME
        self._state_file.parent.mkdir(parents=True, exist_ok=True)
        self._state = self._load_state()

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def daily_limit(self) -> int:
        return self._daily_limit

    @property
    def consumed_today(self) -> int:
        self._maybe_reset()
        return self._state["consumed"]

    @property
    def remaining(self) -> int:
        """Tweet reads still available today."""
        self._maybe_reset()
        return max(0, self._daily_limit - self._state["consumed"])

    @property
    def is_exhausted(self) -> bool:
        """True when the daily budget is fully consumed."""
        return self.remaining == 0

    def consume(self, count: int) -> None:
        """
        Register that *count* tweets have been read.
        Logs a warning if consumption exceeds the daily limit.
        """
        self._maybe_reset()
        self._state["consumed"] += count
        self._save_state()

        if self._state["consumed"] > self._daily_limit:
            logger.warning(
                "Budget EXCEEDED: consumed=%d > limit=%d.",
                self._state["consumed"],
                self._daily_limit,
            )
        else:
            logger.info(
                "Budget: +%d consumed | total=%d/%d | remaining=%d",
                count,
                self._state["consumed"],
                self._daily_limit,
                self.remaining,
            )

    def safe_batch_size(self, desired: int, api_min: int = 10) -> int:
        """
        Return the largest fetch count that satisfies all constraints:
          1. Does not exceed the remaining daily budget.
          2. Is not larger than *desired*.
          3. Is at least *api_min* (X API minimum for recent-search is 10).

        Returns 0 if the budget is exhausted.
        """
        if self.is_exhausted:
            return 0
        safe = min(desired, self.remaining)
        # Round up to api_min so we never send an invalid request
        return max(safe, api_min) if safe > 0 else 0

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _maybe_reset(self) -> None:
        """Reset the counter when a new UTC day begins."""
        today = str(date.today())
        if self._state.get("date") != today:
            logger.info("Budget counter reset for %s.", today)
            self._state = {"date": today, "consumed": 0}
            self._save_state()

    def _load_state(self) -> dict:
        if self._state_file.exists():
            try:
                return json.loads(self._state_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                logger.warning("Could not load budget state: %s. Starting fresh.", exc)
        return {"date": str(date.today()), "consumed": 0}

    def _save_state(self) -> None:
        self._state_file.write_text(
            json.dumps(self._state, indent=2), encoding="utf-8"
        )
