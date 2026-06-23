"""
Lightweight result persistence layer.

Sentiment results are appended to a daily rotating NDJSON file
(one JSON object per line) — easy to stream-parse for large datasets.

Network map snapshots are written as full pretty-printed JSON files,
timestamped per run.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class ResultStorage:
    """
    Handles all disk I/O for pipeline outputs.

    Args:
        results_dir: Base directory for all output files.
    """

    def __init__(self, results_dir: str = "results") -> None:
        self._base = Path(results_dir)
        self._base.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Sentiment pipeline outputs
    # ------------------------------------------------------------------

    def save_sentiment_batch(self, results: list[dict[str, Any]]) -> Path:
        """
        Append a batch of SentimentResult dicts to the daily NDJSON file.

        File name format: sentiment_YYYY-MM-DD.ndjson
        Each line is a standalone JSON object for incremental processing.
        """
        if not results:
            return self._base / "sentiment_empty.ndjson"

        today = datetime.utcnow().strftime("%Y-%m-%d")
        file_path = self._base / f"sentiment_{today}.ndjson"

        with file_path.open("a", encoding="utf-8") as fh:
            for record in results:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

        logger.info("Saved %d sentiment records → %s", len(results), file_path)
        return file_path

    # ------------------------------------------------------------------
    # Network mapper outputs
    # ------------------------------------------------------------------

    def save_network_map(self, data: dict[str, Any]) -> Path:
        """
        Write a full network map snapshot to a timestamped JSON file.

        File name format: network_<handle>_YYYYMMDD_HHMMSS.json
        """
        handle = data.get("target_handle", "unknown")
        ts = datetime.utcnow().strftime("%Y%m%d_%H%M%S")
        file_path = self._base / f"network_{handle}_{ts}.json"
        file_path.write_text(
            json.dumps(data, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        logger.info("Saved network map for @%s → %s", handle, file_path)
        return file_path

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def list_sentiment_files(self) -> list[Path]:
        """Return all sentiment NDJSON files sorted newest-first."""
        return sorted(self._base.glob("sentiment_*.ndjson"), reverse=True)

    def list_network_files(self, handle: str | None = None) -> list[Path]:
        """Return all network map JSON files, optionally filtered by handle."""
        pattern = f"network_{handle}_*.json" if handle else "network_*.json"
        return sorted(self._base.glob(pattern), reverse=True)
