"""PostSource interface shared by all channel sources."""

from __future__ import annotations

from abc import ABC, abstractmethod

from signalfeed.models import RawPost


class PostSource(ABC):
    """A channel source that returns new posts.

    Option A (Bot API) and Option B (TDLib) both implement this interface.
    """

    @abstractmethod
    def fetch_new_posts(self) -> list[RawPost]:
        """Fetch posts that were not fetched before."""

    def commit(self) -> None:
        """Mark the fetched posts as handled. Called after the posts are saved."""
