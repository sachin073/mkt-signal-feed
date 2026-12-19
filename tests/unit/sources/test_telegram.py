import unittest
from datetime import datetime, timezone
from typing import Any

from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.sources.telegram import (
    UPDATE_OFFSET_KEY,
    TelegramBotSource,
    channel_post_to_raw_post,
)


def make_update(update_id: int, message_id: int, text: str) -> dict[str, Any]:
    return {
        "update_id": update_id,
        "channel_post": {
            "message_id": message_id,
            "date": 1797670800,
            "chat": {"id": -1001234567890, "username": "market_news"},
            "text": text,
            "entities": [],
        },
    }


class FakeClient:
    """Returns channel post updates, like getUpdates with an offset."""

    def __init__(self, updates: list[dict[str, Any]]) -> None:
        self.updates = updates
        self.requested_offsets: list[int | None] = []

    def get_updates(
        self,
        offset: int | None = None,
        *,
        timeout: int = 0,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        self.requested_offsets.append(offset)
        return [u for u in self.updates if u["update_id"] >= (offset or 0)]


class ChannelPostParsingTest(unittest.TestCase):
    def test_channel_post_becomes_raw_post_with_links(self) -> None:
        url = "https://example.com/rel"
        text = f"RELIANCE update: {url}"
        update = make_update(100, 42, text)
        update["channel_post"]["entities"] = [
            {"type": "url", "offset": text.index(url), "length": len(url)}
        ]

        post = channel_post_to_raw_post(update)

        self.assertIsInstance(post, RawPost)
        self.assertEqual(post.channel, "@market_news")
        self.assertEqual(post.message_id, 42)
        self.assertEqual(
            post.posted_at, datetime.fromtimestamp(1797670800, tz=timezone.utc)
        )
        self.assertEqual(post.text, text)
        self.assertEqual(post.links, (url,))

    def test_source_confirms_updates_after_commit(self) -> None:
        with Store(":memory:") as store:
            client = FakeClient(
                [
                    make_update(100, 1, "RELIANCE results"),
                    make_update(101, 2, "NIFTY new high"),
                ]
            )
            source = TelegramBotSource(client, store)  # type: ignore[arg-type]

            posts = source.fetch_new_posts()
            self.assertEqual(len(posts), 2)
            self.assertIsNone(store.get_meta(UPDATE_OFFSET_KEY))

            source.commit()
            self.assertEqual(store.get_meta(UPDATE_OFFSET_KEY), "102")

            self.assertEqual(source.fetch_new_posts(), [])
            self.assertEqual(client.requested_offsets, [None, 102])


if __name__ == "__main__":
    unittest.main()
