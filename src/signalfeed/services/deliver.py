"""Select new posts and send the digest to the target Telegram channel."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from signalfeed.config import ConfigError, DigestConfig
from signalfeed.models import RawPost, utc_now
from signalfeed.persistence.store import Store
from signalfeed.services.digest import (
    build_digest,
    build_processing_reply,
    post_key,
)

logger = logging.getLogger(__name__)
SOURCE_CHAT = "source"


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

    There is no time window, so old unsent posts are included too.
    With all_posts=True, skip the max_items limit, so every unsent post
    in the store is returned.
    """
    sent = store.list_sent_keys()
    posts = [
        post
        for post in store.list_raw_posts()
        if not post.ignored and post_key(post) not in sent
    ]
    posts.sort(key=lambda post: (post.posted_at, post.message_id), reverse=True)
    if all_posts:
        return posts
    return posts[: digest_config.max_items]


def resolve_target_chat(target: str, posts: Sequence[RawPost]) -> str:
    """Turn target_chat="source" into the channel id of the posts.

    Telegram accepts only @username or a numeric id. A private channel has
    no username, so "source" takes the channel id from the first post.
    Any other value is returned as it is.
    """
    if target.strip().lower() != SOURCE_CHAT:
        return target
    for post in posts:
        channel = post.channel.strip()
        if channel:
            return channel
    return ""


def send_processing_reply(
    client: object,
    chat: str,
    posts: list[RawPost],
    reports: dict[str, str],
) -> int:
    """Send the processing reply for the sent posts back to the channel."""
    messages = build_processing_reply(posts, reports)
    for message in messages:
        client.send_message(chat, message)  # type: ignore[attr-defined]
    logger.info(
        "send: processing reply in %d message(s) to %s",
        len(messages),
        chat,
    )
    return len(messages)


def send_digest(
    store: Store,
    client: object,
    digest_config: DigestConfig,
    *,
    now: datetime | None = None,
    max_messages: int | None = None,
) -> SendResult:
    """Build the digest from new posts, send it, and record what was sent.

    The digest is cut into at most `max_messages` messages
    (`digest.max_messages` when not given). Posts that do not fit stay
    unsent, so the next send picks them up. After the digest, one
    processing reply goes back to the channel. If there are no new posts,
    nothing is sent.
    """
    now = now or utc_now()
    if not digest_config.target_chat.strip():
        raise ConfigError(
            "digest.target_chat is not set in config.toml. Set the target "
            "channel to @my_digest_channel, a numeric id like -100..., "
            'or "source" for the source channel.'
        )
    posts = select_unsent_posts(store, digest_config, now=now)
    if not posts:
        logger.info("send: no new posts")
        return SendResult(items=0, messages=0)
    limit = max_messages if max_messages else digest_config.max_messages
    reports = store.list_ocr_reports()
    messages = build_digest(
        posts, now=now, max_messages=limit, reports=reports
    )
    sent_posts = [post for message in messages for post in message.posts]
    target_chat = resolve_target_chat(digest_config.target_chat, sent_posts)
    if not target_chat:
        raise ConfigError(
            'digest.target_chat is "source", but the posts have no '
            "channel id. Use @my_digest_channel or a numeric id instead."
        )
    for index, message in enumerate(messages, start=1):
        logger.info(
            "send: message %d/%d to %s (%d chars)",
            index,
            len(messages),
            target_chat,
            len(message.text),
        )
        client.send_message(target_chat, message.text)  # type: ignore[attr-defined]
    body = "\n\n".join(message.text for message in messages)
    digest_id = store.record_digest(
        body,
        [(post.channel, str(post.message_id)) for post in sent_posts],
        sent_at=now,
    )
    send_processing_reply(client, target_chat, sent_posts, reports)
    skipped = len(posts) - len(sent_posts)
    if skipped > 0:
        logger.info(
            "send: %d item(s) left for the next send (max_messages=%d)",
            skipped,
            limit,
        )
    logger.info(
        "send: sent %d items in %d message(s), digest id %d",
        len(sent_posts),
        len(messages),
        digest_id,
    )
    return SendResult(
        items=len(sent_posts), messages=len(messages), digest_id=digest_id
    )
