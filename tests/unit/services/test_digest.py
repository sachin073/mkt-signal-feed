import unittest
from datetime import datetime, timezone

from signalfeed.models import RawPost
from signalfeed.services.digest import (
    MAX_MESSAGE_CHARS,
    build_digest,
    build_processing_reply,
)

NOW = datetime(2026, 12, 19, 9, 0, tzinfo=timezone.utc)


def make_post(
    message_id: int,
    *,
    channel: str = "@alpha_stocks",
    text: str = "",
    media_kind: str = "",
    file_name: str = "",
) -> RawPost:
    return RawPost(
        channel=channel,
        message_id=message_id,
        posted_at=datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc),
        text=text,
        media_kind=media_kind,
        file_name=file_name,
    )


class DigestTest(unittest.TestCase):
    def test_digest_lists_pdf_and_image_posts_with_source_links(self) -> None:
        posts = [
            make_post(
                10,
                text="Q4 results beat estimates",
                media_kind="document",
                file_name="results.pdf",
            ),
            make_post(
                12,
                channel="@beta_markets",
                text="NIFTY hits new high",
                media_kind="photo",
            ),
        ]
        messages = build_digest(posts, now=NOW)
        self.assertEqual(len(messages), 1)
        text = messages[0].text
        self.assertIn("mkt-signal-feed — 19 Dec, 09:00", text)
        self.assertIn("[PDF] results.pdf", text)
        self.assertIn("Q4 results beat estimates", text)
        self.assertIn("https://t.me/alpha_stocks/10", text)
        self.assertIn("[image]", text)
        self.assertIn("NIFTY hits new high", text)
        self.assertIn("https://t.me/beta_markets/12", text)
        self.assertIn("2 items from 2 channels", text)

    def test_private_channel_post_has_private_source_link(self) -> None:
        posts = [make_post(7, channel="-1001234567890", media_kind="photo")]
        text = build_digest(posts, now=NOW)[0].text
        self.assertIn("https://t.me/c/1001234567890/7", text)

    def test_big_digest_splits_under_message_limit(self) -> None:
        posts = [
            make_post(
                message_id,
                text="caption " * 40,
                media_kind="document",
                file_name="report.pdf",
            )
            for message_id in range(1, 41)
        ]
        messages = build_digest(posts, now=NOW)
        self.assertGreater(len(messages), 1)
        for message in messages:
            self.assertLessEqual(len(message.text), MAX_MESSAGE_CHARS)
        self.assertEqual(sum(len(message.posts) for message in messages), 40)

    def test_digest_shows_short_report_and_batches_messages(self) -> None:
        posts = [
            make_post(
                message_id,
                text="Q4 results beat estimates\n"
                + "Margin expands on cost cuts " * 40,
                media_kind="document",
                file_name="results.pdf",
            )
            for message_id in range(1, 4)
        ]
        reports = {
            "@alpha_stocks:1": (
                "pages: 2 | parsed: 2 | empty: 0 | failed: 0 | manual_review: 0\n"
                "page 001: PENDING -> PARSED (docling_standard, 90 chars; "
                "gate: PASS)\n"
                "page 002: PENDING -> PARSED (docling_standard, 80 chars; "
                "gate: PASS)\n"
            ),
            "@alpha_stocks:2": (
                "pages: 2 | parsed: 1 | empty: 0 | failed: 0 | manual_review: 1\n"
                "page 001: PENDING -> PARSED (docling_standard, 90 chars; "
                "gate: PASS)\n"
                "page 002: PENDING -> RETRY (docling_standard, 4 chars; "
                "gate: RETRY [low_words]) -> MANUAL_REVIEW\n"
            ),
        }
        messages = build_digest(
            posts, now=NOW, max_chars=800, max_messages=2, reports=reports
        )
        self.assertEqual(len(messages), 2)
        self.assertEqual(sum(len(message.posts) for message in messages), 2)
        first = messages[0].text
        self.assertIn("desc: Margin expands on cost cuts", first)
        self.assertIn("OCR: passed (2 pages)", first)
        second = messages[1].text
        self.assertIn("OCR: 2 pages, 1 with issues", second)
        self.assertIn(
            "page 2: MANUAL_REVIEW (gate: RETRY [low_words])", second
        )
        reply = build_processing_reply(posts, reports)
        self.assertIn("processed 3 item(s)", reply[0])
        self.assertIn("1. Margin expands on cost cuts", reply[0])
        self.assertIn("OCR: passed (2 pages)", reply[0])
        self.assertIn("OCR: not processed", reply[0])


if __name__ == "__main__":
    unittest.main()
