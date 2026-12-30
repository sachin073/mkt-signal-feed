"""Ingestion flow: fetch posts from a source, save them, confirm the fetch."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.sources.base import PostSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class PollResult:
    fetched: int
    saved: int
    posts: tuple[RawPost, ...] = ()


def poll_once(source: PostSource, store: Store) -> PollResult:
    """Fetch new posts, save them to SQLite, and mark the fetch as done."""
    logger.info("poll: fetching new posts")
    posts = source.fetch_new_posts()
    saved = store.save_raw_posts(posts)
    source.commit()
    logger.info("poll: fetched %d, saved %d new", len(posts), saved)
    return PollResult(fetched=len(posts), saved=saved, posts=tuple(posts))
