import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.config import DigestConfig, IgnoredConfig
from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.deliver import select_unsent_posts
from signalfeed.services.ignored_posts import (
    apply_ignore_rule,
    send_ignored_headers,
)


class FakeClient:
    def __init__(self) -> None:
        self.messages: list[tuple[str, str]] = []

    def send_message(self, chat: str, text: str) -> None:
        self.messages.append((chat, text))


def _post(message_id: int, ocr_text: str) -> RawPost:
    return RawPost(
        channel="-1001",
        message_id=message_id,
        posted_at=datetime(2026, 12, 25, 10, 0, tzinfo=timezone.utc),
        text="",
        media_kind="document",
        file_id=f"file-{message_id}",
        ocr_text=ocr_text,
    )


class IgnoredPostsTest(unittest.TestCase):
    def test_short_markdown_is_ignored_and_flagged_header_is_sent(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = Store(root / "store")
            store.save_raw_posts(
                [
                    _post(1, "BTST trade setup\nBuy above 120\nTarget 130"),
                    _post(2, "\n".join(f"Line {i} of a long report" for i in range(60))),
                ]
            )
            store.save_ocr_text(
                "-1001",
                1,
                "BTST trade setup\nBuy above 120\nTarget 130",
                suffix=".md",
            )
            store.save_ocr_text(
                "-1001",
                2,
                "\n".join(f"Line {i} of a long report" for i in range(60)),
                suffix=".md",
            )
            config = IgnoredConfig(
                min_lines=50,
                data_dir=root / "ignored",
                keywords=("recommend", "trade setup", "btst"),
                target_chat="@ignored_channel",
            )

            result = apply_ignore_rule(store, config)

            self.assertEqual(result.moved, 1)
            self.assertEqual(result.flagged, 1)
            posts = {post.message_id: post for post in store.list_raw_posts()}
            self.assertTrue(posts[1].ignored)
            self.assertFalse(posts[2].ignored)
            moved = Path(posts[1].ignored_file)
            self.assertTrue(moved.is_file())
            self.assertEqual(moved.parent, root / "ignored")
            self.assertIn("BTST trade setup", moved.read_text(encoding="utf-8"))
            self.assertEqual(posts[2].ocr_text.count("Line"), 60)
            self.assertEqual(posts[1].ocr_text, "")
            digest_posts = select_unsent_posts(
                store, DigestConfig(target_chat="@main"), all_posts=True
            )
            self.assertEqual([post.message_id for post in digest_posts], [2])

            client = FakeClient()
            send_result = send_ignored_headers(client, config)
            self.assertEqual(send_result.items, 1)
            self.assertEqual(client.messages[0][0], "@ignored_channel")
            self.assertIn("Ignored short post: BTST trade setup", client.messages[0][1])
            self.assertIn("Keyword: trade setup", client.messages[0][1])
            self.assertEqual(send_ignored_headers(client, config).items, 0)
            store.close()


if __name__ == "__main__":
    unittest.main()
