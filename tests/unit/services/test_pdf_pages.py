import unittest
from pathlib import Path

from signalfeed.services.pdf_pages import (
    PAGE_EMPTY,
    PAGE_FAILED,
    PAGE_MANUAL_REVIEW,
    PAGE_PARSED,
    PageResult,
    PageStep,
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
                steps=(
                    PageStep(
                        PAGE_PARSED,
                        "docling_standard",
                        120,
                        gate_status="PASS",
                    ),
                ),
            ),
            PageResult(
                2,
                Path("page_002.pdf"),
                PAGE_EMPTY,
                "docling_standard",
                reason="no text found",
                steps=(
                    PageStep(
                        PAGE_EMPTY,
                        "docling_standard",
                        reason="no text found",
                        gate_status="BLANK",
                    ),
                ),
            ),
            PageResult(
                3,
                Path("page_003.pdf"),
                PAGE_FAILED,
                "docling_standard",
                reason="boom",
                steps=(
                    PageStep(
                        PAGE_FAILED,
                        "docling_standard",
                        reason="boom",
                        gate_status="UNAVAILABLE",
                    ),
                ),
            ),
            PageResult(
                4,
                Path("page_004.pdf"),
                PAGE_MANUAL_REVIEW,
                "docling_standard",
                steps=(
                    PageStep(
                        PAGE_PARSED,
                        "docling_standard",
                        30,
                        gate_status="RETRY",
                        gate_rules=("low_text_lines",),
                    ),
                    PageStep(
                        PAGE_FAILED,
                        "cloud_vlm",
                        reason="vision API returned HTTP 500",
                    ),
                ),
                review_reason="low_text_lines; cloud_vlm: vision API returned HTTP 500",
            ),
        ]
        report = build_report("@alpha_stocks 1", "deck.pdf", pages)
        lines = report.strip().splitlines()
        self.assertIn(
            "pages: 4 | parsed: 1 | empty: 1 | failed: 1 | manual_review: 1",
            lines[1],
        )
        self.assertIn(
            "page 001: PENDING -> PARSED (docling_standard, 120 chars; gate: PASS)",
            lines,
        )
        self.assertIn(
            "page 002: PENDING -> EMPTY (docling_standard, reason: no text found; gate: BLANK)",
            lines,
        )
        self.assertIn(
            "page 003: PENDING -> FAILED (docling_standard, reason: boom; gate: unavailable)",
            lines,
        )
        self.assertIn(
            "page 004: PENDING -> RETRY (docling_standard, 30 chars; "
            "gate: RETRY [low_text_lines]) -> FAILED (cloud_vlm, "
            "reason: vision API returned HTTP 500; gate: -) -> MANUAL_REVIEW",
            lines,
        )


if __name__ == "__main__":
    unittest.main()
