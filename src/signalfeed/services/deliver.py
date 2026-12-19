"""Select new posts and send the digest to the target Telegram channel."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from signalfeed.config import ConfigError, DigestConfig
from signalfeed.models import RawPost, utc_now
from signalfeed.persistence.store import Store
from signalfeed.services.digest import build_digest, post_key

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class SendResult:
    items: int
    messages: int
    digest_id: int | None = None


def select_unsent_posts(
    store: Store,
    digest_config: DigestConfig,
    *,
    now: datetime | None = None,
    all_posts: bool = False,
) -> list[RawPost]:
    """Return newest posts that were not sent before.

    With all_posts=True, skip the time window and the max_items limit,
    so every unsent post in the store is returned.
    """
    now = now or utc_now()
    cutoff = now - timedelta(hours=digest_config.window_hours)
    sent = store.list_sent_keys()
    posts = [
        post
        for post in store.list_raw_posts()
        if post_key(post) not in sent
        and (all_posts or post.posted_at >= cutoff)
    ]
    posts.sort(key=lambda post: (post.posted_at, post.message_id), reverse=True)
    if all_posts:
        return posts
    return posts[: digest_config.max_items]


def send_digest(
    store: Store,
    client: object,
    digest_config: DigestConfig,
    *,
    now: datetime | None = None,
) -> SendResult:
    """Build the digest from new posts, send it, and record what was sent.

    If there are no new posts, nothing is sent.
    """
    now = now or utc_now()
    if not digest_config.target_chat.strip():
        raise ConfigError(
            "digest.target_chat is not set in config.toml. "
            "Set the target channel, for example @my_digest_channel."
        )
    posts = select_unsent_posts(store, digest_config, now=now)
    if not posts:
        logger.info("send: no new posts")
        return SendResult(items=0, messages=0)
    messages = build_digest(posts, now=now)
    for index, message in enumerate(messages, start=1):
        logger.info(
            "send: message %d/%d to %s (%d chars)",
            index,
            len(messages),
            digest_config.target_chat,
            len(message.text),
        )
        client.send_message(digest_config.target_chat, message.text)  # type: ignore[attr-defined]
    body = "\n\n".join(message.text for message in messages)
    digest_id = store.record_digest(
        body,
        [(post.channel, str(post.message_id)) for post in posts],
        sent_at=now,
    )
    logger.info(
        "send: sent %d items in %d message(s), digest id %d",
        len(posts),
        len(messages),
        digest_id,
    )
    return SendResult(items=len(posts), messages=len(messages), digest_id=digest_id)
