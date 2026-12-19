"""X (Twitter) source: turn API tweets from configured users into RawPost objects."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from signalfeed.clients.twitter import TwitterApiClient
from signalfeed.models import RawPost, utc_now
from signalfeed.persistence.store import Store
from signalfeed.sources.base import PostSource

SINCE_ID_PREFIX = "twitter_since_id:"


def _tweet_links(tweet: dict[str, Any]) -> tuple[str, ...]:
    links: list[str] = []
    urls = (tweet.get("entities") or {}).get("urls") or []
    for item in urls:
        url = item.get("expanded_url") or item.get("url")
        if url and url not in links:
            links.append(url)
    return tuple(links)


def tweet_to_raw_post(
    tweet: dict[str, Any],
    username: str,
    media_by_key: dict[str, dict[str, Any]] | None = None,
) -> RawPost:
    """Convert one Twitter API v2 tweet into a RawPost with source 'twitter'."""
    media_by_key = media_by_key or {}
    media_kind = ""
    file_name = ""
    media_keys = (tweet.get("attachments") or {}).get("media_keys") or []
    for key in media_keys:
        media = media_by_key.get(key) or {}
        kind = media.get("type")
        if kind == "photo":
            media_kind = "photo"
            file_name = str(media.get("url") or "")
            break
    created_at = tweet.get("created_at")
    if created_at:
        posted_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    else:
        posted_at = utc_now()
    return RawPost(
        channel=f"@{username}",
        message_id=int(tweet["id"]),
        posted_at=posted_at.astimezone(timezone.utc),
        text=str(tweet.get("text") or ""),
        links=_tweet_links(tweet),
        fetched_at=utc_now(),
        media_kind=media_kind,
        file_name=file_name,
        source="twitter",
    )


class TwitterUserSource(PostSource):
    """Read new posts from the X (Twitter) users listed in config."""

    def __init__(
        self,
        client: TwitterApiClient,
        store: Store,
        users: tuple[str, ...] | list[str],
        *,
        max_results: int = 10,
    ) -> None:
        self._client = client
        self._store = store
        self._users = tuple(user.lstrip("@") for user in users)
        self._max_results = max_results
        self._pending: dict[str, str] = {}

    def fetch_new_posts(self) -> list[RawPost]:
        posts: list[RawPost] = []
        for username in self._users:
            user_id = self._client.get_user_id(username)
            meta_key = f"{SINCE_ID_PREFIX}{user_id}"
            since_id = self._store.get_meta(meta_key)
            payload = self._client.get_user_tweets(
                user_id, since_id=since_id, max_results=self._max_results
            )
            tweets = payload.get("data") or []
            media_by_key = {
                str(item.get("media_key")): item
                for item in (payload.get("includes") or {}).get("media") or []
            }
            highest = int(since_id) if since_id and since_id.isdigit() else 0
            for tweet in tweets:
                posts.append(tweet_to_raw_post(tweet, username, media_by_key))
                highest = max(highest, int(tweet["id"]))
            if highest:
                self._pending[meta_key] = str(highest)
        return posts

    def commit(self) -> None:
        for key, value in self._pending.items():
            self._store.set_meta(key, value)
        self._pending.clear()
