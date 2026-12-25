import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.models import RawPost
from signalfeed.persistence.store import Store


def make_post(channel: str = "@test_channel", message_id: int = 1) -> RawPost:
    return RawPost(
        channel=channel,
        message_id=message_id,
        posted_at=datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc),
        text="RELIANCE Q4 results beat estimates",
        links=("https://example.com/results",),
    )


class StoreTest(unittest.TestCase):
    def test_saves_new_posts_and_skips_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "store") as store:
                posts = [make_post(message_id=1), make_post(message_id=2)]
                self.assertEqual(store.save_raw_posts(posts), 2)
                self.assertEqual(store.save_raw_posts(posts), 0)
                self.assertEqual(store.count_raw_posts(), 2)
                saved = store.list_raw_posts()
                self.assertEqual(saved[0].channel, "@test_channel")
                self.assertEqual(saved[0].text, "RELIANCE Q4 results beat estimates")
                self.assertEqual(saved[0].links, ("https://example.com/results",))

    def test_meta_round_trip(self) -> None:
        with Store(":memory:") as store:
            store.set_meta("key", "1")
            store.set_meta("key", "2")
            self.assertEqual(store.get_meta("key"), "2")

    def test_ocr_report_is_saved_and_listed(self) -> None:
        with Store(":memory:") as store:
            store.save_raw_posts([make_post(message_id=3)])
            report = (
                "pages: 1 | parsed: 1 | empty: 0 | failed: 0 | "
                "manual_review: 0\n"
                "page 001: PENDING -> PARSED (docling_standard, 90 chars; "
                "gate: PASS)\n"
            )
            self.assertEqual(
                store.save_ocr_report("@test_channel", 3, report),
                "reports/test_channel_3.md",
            )
            reports = store.list_ocr_reports()
            self.assertEqual(reports["@test_channel:3"], report)


if __name__ == "__main__":
    unittest.main()
