import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.config import load_config
from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.digest import build_digest, source_url
from signalfeed.sources.twitter import TwitterUserSource


class FakeTwitterClient:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def get_user_id(self, username: str) -> str:
        return {"alice": "111", "bob": "222"}[username]

    def get_user_tweets(self, user_id: str, *, since_id=None, max_results=10):
        self.calls.append((user_id, since_id))
        if user_id == "111" and since_id is None:
            return {
                "data": [
                    {
                        "id": "900",
                        "text": "RELIANCE Q4 profit up 12 percent https://t.co/x",
                        "created_at": "2026-12-19T08:00:00.000Z",
                        "entities": {
                            "urls": [
                                {
                                    "url": "https://t.co/x",
                                    "expanded_url": "https://example.com/reliance",
                                }
                            ]
                        },
                        "attachments": {"media_keys": ["m1"]},
                    }
                ],
                "includes": {
                    "media": [
                        {
                            "media_key": "m1",
                            "type": "photo",
                            "url": "https://pbs.twimg.com/a.jpg",
                        }
                    ]
                },
            }
        return {"data": []}


class TwitterSourceTest(unittest.TestCase):
    def test_config_reads_twitter_users_and_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(
                "[twitter]\nenabled = true\n"
                'users = ["@alice", "bob"]\nmax_results = 20\n',
                encoding="utf-8",
            )
            config = load_config(
                config_path,
                env_path=Path(tmp) / ".env",
                environ={
                    "TELEGRAM_BOT_TOKEN": "t",
                    "TWITTER_BEARER_TOKEN": "tb",
                },
            )
        self.assertTrue(config.twitter.enabled)
        self.assertEqual(config.twitter.users, ("alice", "bob"))
        self.assertEqual(config.twitter.max_results, 20)
        self.assertEqual(config.twitter.bearer_token, "tb")

    def test_fetches_configured_user_posts_with_source_and_since_id(self) -> None:
        client = FakeTwitterClient()
        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "test.db") as store:
                source = TwitterUserSource(client, store, ["alice", "bob"])
                posts = source.fetch_new_posts()
                source.commit()
                self.assertEqual(len(posts), 1)
                post = posts[0]
                self.assertEqual(post.source, "twitter")
                self.assertEqual(post.channel, "@alice")
                self.assertEqual(post.message_id, 900)
                self.assertEqual(
                    post.links, ("https://example.com/reliance",)
                )
                self.assertEqual(post.media_kind, "photo")
                self.assertEqual(
                    post.posted_at,
                    datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc),
                )
                self.assertTrue(
                    source_url(post).startswith("https://x.com/alice/status/900")
                )
                digest_text = build_digest(posts)[0].text
                self.assertIn("Source: https://x.com/alice/status/900", digest_text)
                self.assertIn("RELIANCE Q4 profit up 12 percent", digest_text)

                client.calls.clear()
                source.fetch_new_posts()
                self.assertIn(("111", "900"), client.calls)
                self.assertIn(("222", None), client.calls)

    def test_telegram_post_keeps_telegram_source_link(self) -> None:
        post = RawPost(
            channel="@alpha_stocks",
            message_id=10,
            posted_at=datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc),
            text="Q4 results",
        )
        self.assertEqual(
            source_url(post), "https://t.me/alpha_stocks/10"
        )


if __name__ == "__main__":
    unittest.main()
