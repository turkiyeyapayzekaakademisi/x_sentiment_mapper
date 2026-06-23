"""
Module 1: User Network Mapper

Fetches the followers and following lists for a target X handle.
Persists the result as a timestamped JSON snapshot.

Usage (programmatic):
    mapper = NetworkMapper()
    result = mapper.run("elonmusk", max_each=500)

Usage (from main.py CLI):
    python main.py map --handle elonmusk --max 500
"""
from __future__ import annotations

import logging
from datetime import datetime
from typing import Any

from models.schemas import NetworkMapResult, UserData
from services.x_client import XClient
from utils.storage import ResultStorage

logger = logging.getLogger(__name__)


class NetworkMapper:
    """
    Orchestrates the network mapping flow:
      1. Resolve handle → user_id
      2. Fetch followers (paginated, with backoff)
      3. Fetch following (paginated, with backoff)
      4. Persist snapshot to disk
    """

    def __init__(
        self,
        client: XClient | None = None,
        storage: ResultStorage | None = None,
    ) -> None:
        self._client = client or XClient()
        self._storage = storage or ResultStorage()

    def run(
        self,
        handle: str,
        max_followers: int = 1000,
        max_following: int = 1000,
        save: bool = True,
    ) -> NetworkMapResult:
        """
        Execute the full network map for *handle*.

        Args:
            handle:        Target X username (without @).
            max_followers: Maximum number of follower records to fetch.
            max_following: Maximum number of following records to fetch.
            save:          Whether to persist the result to disk.

        Returns:
            A NetworkMapResult instance with populated follower/following lists.

        Raises:
            ValueError: If the handle cannot be resolved to a user.
        """
        handle = handle.lstrip("@")
        logger.info("Starting network map for @%s.", handle)

        # Step 1: Resolve handle to numeric user_id
        user = self._client.get_user_by_username(handle)
        if user is None:
            raise ValueError(f"Cannot resolve X handle: @{handle}")

        user_id = user["user_id"]
        logger.info("Resolved @%s → user_id=%s", handle, user_id)

        # Step 2: Fetch followers
        logger.info("Fetching up to %d followers...", max_followers)
        raw_followers = self._client.get_followers(user_id, max_results=max_followers)
        followers = [UserData(**u) for u in raw_followers]
        logger.info("Fetched %d followers.", len(followers))

        # Step 3: Fetch following
        logger.info("Fetching up to %d following...", max_following)
        raw_following = self._client.get_following(user_id, max_results=max_following)
        following = [UserData(**u) for u in raw_following]
        logger.info("Fetched %d following.", len(following))

        # Step 4: Build result model
        result = NetworkMapResult(
            target_handle=handle,
            followers=followers,
            following=following,
            fetched_at=datetime.utcnow(),
        )

        # Step 5: Persist
        if save:
            self._storage.save_network_map(result.model_dump(mode="json"))

        logger.info(
            "Network map complete for @%s: %d followers, %d following.",
            handle,
            len(followers),
            len(following),
        )
        return result

    # ------------------------------------------------------------------
    # Convenience analysis methods
    # ------------------------------------------------------------------

    @staticmethod
    def mutual_followers(result: NetworkMapResult) -> list[UserData]:
        """Return users who both follow and are followed by the target handle."""
        follower_ids = {u.user_id for u in result.followers}
        return [u for u in result.following if u.user_id in follower_ids]

    @staticmethod
    def summary(result: NetworkMapResult) -> dict[str, Any]:
        """Return a concise summary dict for logging or display."""
        return {
            "handle": result.target_handle,
            "followers_fetched": len(result.followers),
            "following_fetched": len(result.following),
            "mutual_count": len(NetworkMapper.mutual_followers(result)),
            "fetched_at": result.fetched_at.isoformat(),
        }
