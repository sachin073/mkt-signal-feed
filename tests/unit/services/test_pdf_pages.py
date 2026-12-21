import unittest
from pathlib import Path

from signalfeed.services.pdf_pages import (
    PAGE_EMPTY,
    PAGE_FAILED,
    PAGE_PARSED,
    PageResult,
    build_report,
)


class PageReportTest(unittest.TestCase):
    def test_report_has_one_state_line_per_page(self) -> None:
        pages = [
            PageResult(
                1,
                Path("page_001.pdf"),
                PAGE_PARSED,
                "docling_standard",
                chars=120,
            ),
            PageResult(
                2,
                Path("page_002.pdf"),
                PAGE_EMPTY,
                "docling_standard",
                reason="no text found",
            ),
            PageResult(
                3,
                Path("page_003.pdf"),
                PAGE_FAILED,
                "docling_standard",
                reason="boom",
            ),
        ]
        report = build_report("@alpha_stocks 1", "deck.pdf", pages)
        lines = report.strip().splitlines()
        self.assertIn("pages: 3 | parsed: 1 | empty: 1 | failed: 1", lines[1])
        self.assertIn(
            "page 001: PENDING -> PARSED (docling_standard, 120 chars)", lines
        )
        self.assertIn(
            "page 002: PENDING -> EMPTY (docling_standard, reason: no text found)",
            lines,
        )
        self.assertIn(
            "page 003: PENDING -> FAILED (docling_standard, reason: boom)", lines
        )


if __name__ == "__main__":
    unittest.main()
