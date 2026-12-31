import tempfile
import unittest
from pathlib import Path
from unittest import mock

from signalfeed.config import QualityGateConfig
from signalfeed.services.company_ocr import run_company_ocr
from signalfeed.services.pdf_pages import PAGE_PARSED, PageResult, PageStep


class CompanyOcrTest(unittest.TestCase):
    def test_company_pdf_is_parsed_once_and_text_is_saved(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            company_dir = root / "company"
            stock_dir = company_dir / "VINCOFE"
            stock_dir.mkdir(parents=True)
            pdf = stock_dir / "VINCOFE_concall_transcript_abc.pdf"
            pdf.write_bytes(b"%PDF-fake")
            report_dir = root / "store" / "reports"
            review_path = root / "store" / "company_review_queue.jsonl"
            page = PageResult(
                1,
                pdf,
                PAGE_PARSED,
                "docling_standard",
                chars=40,
                text=(
                    "# VINCOFE\n\nQ2 revenue up 10 percent and margins "
                    "improved by 120 basis points this quarter."
                ),
                suffix=".md",
                steps=(
                    PageStep(
                        PAGE_PARSED,
                        "docling_standard",
                        40,
                        gate_status="PASS",
                    ),
                ),
            )
            with mock.patch(
                "signalfeed.services.company_ocr.split_pdf_to_pages",
                side_effect=lambda path, pages_dir: [path],
            ), mock.patch(
                "signalfeed.services.company_ocr.process_page",
                return_value=page,
            ) as process:
                first = run_company_ocr(
                    company_dir,
                    report_dir=report_dir,
                    review_path=review_path,
                    quality=QualityGateConfig(enabled=False),
                )
                second = run_company_ocr(
                    company_dir,
                    report_dir=report_dir,
                    review_path=review_path,
                    quality=QualityGateConfig(enabled=False),
                )
            self.assertEqual(first.processed, 1)
            self.assertEqual(first.failed, 0)
            self.assertEqual(second.processed, 0)
            self.assertEqual(second.skipped, 1)
            self.assertEqual(process.call_count, 1)
            ocr_file = stock_dir / "ocr" / "VINCOFE_concall_transcript_abc.md"
            self.assertTrue(ocr_file.is_file())
            text = ocr_file.read_text(encoding="utf-8")
            self.assertIn('stock: "VINCOFE"', text)
            self.assertIn("Q2 revenue up 10 percent", text)
            report = report_dir / "company_VINCOFE_VINCOFE_concall_transcript_abc.md"
            self.assertTrue(report.is_file())
            self.assertIn("pages: 1 | parsed: 1", report.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
