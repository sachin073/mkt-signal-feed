"""Telegram source: turn Bot API channel posts into RawPost objects."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from signalfeed.clients.telegram import TelegramBotClient
from signalfeed.models import RawPost, utc_now
from signalfeed.persistence.store import Store
from signalfeed.sources.base import PostSource

UPDATE_OFFSET_KEY = "telegram_update_offset"


def _utf16_slice(text: str, offset: int, length: int) -> str:
    """Cut text by Telegram entity offsets, which count UTF-16 code units."""
    encoded = text.encode("utf-16-le")
    chunk = encoded[offset * 2 : (offset + length) * 2]
    return chunk.decode("utf-16-le", errors="ignore")


def extract_links(message: dict[str, Any]) -> tuple[str, ...]:
    """Return URLs from text, caption and their entities, in order."""
    text = message.get("text") or message.get("caption") or ""
    entities = list(message.get("entities") or []) + list(
        message.get("caption_entities") or []
    )
    links: list[str] = []
    for entity in entities:
        kind = entity.get("type")
        url: str | None = None
        if kind == "url":
            url = _utf16_slice(text, int(entity["offset"]), int(entity["length"]))
        elif kind == "text_link":
            url = entity.get("url")
        if url and url not in links:
            links.append(url)
    return tuple(links)


def channel_post_to_raw_post(update: dict[str, Any]) -> RawPost | None:
    """Convert one Bot API update with a channel_post into a RawPost."""
    message = update.get("channel_post")
    if not message:
        return None
    chat = message["chat"]
    username = chat.get("username")
    channel = f"@{username}" if username else str(chat["id"])
    text = message.get("text") or message.get("caption") or ""
    media_kind = ""
    file_name = ""
    file_id = ""
    if message.get("photo"):
        media_kind = "photo"
        file_id = str(message["photo"][-1].get("file_id", ""))
    elif message.get("document"):
        document = message["document"]
        media_kind = "document"
        file_name = str(document.get("file_name", ""))
        file_id = str(document.get("file_id", ""))
    return RawPost(
        channel=channel,
        message_id=int(message["message_id"]),
        posted_at=datetime.fromtimestamp(int(message["date"]), tz=timezone.utc),
        text=text,
        links=extract_links(message),
        fetched_at=utc_now(),
        media_kind=media_kind,
        file_name=file_name,
        file_id=file_id,
        source="telegram",
    )


class TelegramBotSource(PostSource):
    """Read channel posts with the official Bot API (Option A).

    Updates are fetched with getUpdates. The next update offset is saved in
    the store on commit(), after the posts are saved. If saving fails, the
    updates are fetched again on the next poll.
    """

    def __init__(self, client: TelegramBotClient, store: Store) -> None:
        self._client = client
        self._store = store
        self._pending_offset: int | None = None

    def fetch_new_posts(self) -> list[RawPost]:
        offset = self._stored_offset()
        updates = self._client.get_updates(
            offset=offset or None, allowed_updates=["channel_post"]
        )
        posts: list[RawPost] = []
        for update in updates:
            post = channel_post_to_raw_post(update)
            if post is not None:
                posts.append(post)
        if updates:
            latest = max(int(update["update_id"]) for update in updates) + 1
            self._pending_offset = max(latest, offset)
        return posts

    def commit(self) -> None:
        if self._pending_offset is not None:
            self._store.set_meta(UPDATE_OFFSET_KEY, str(self._pending_offset))
            self._pending_offset = None

    def _stored_offset(self) -> int:
        value = self._store.get_meta(UPDATE_OFFSET_KEY)
        return int(value) if value is not None else 0
