"""Real Docling OCR test on the AU Small Finance Bank PPT (as PDF).

Checks that the OCR step keeps document structure: Markdown headings, table
rows, key financial values, and the saved file with source front matter.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import pypdfium2 as pdfium

from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.digest import build_digest
from signalfeed.services.ocr import run_ocr

ASSET_PDF = Path(__file__).resolve().parents[1] / "assets" / "au-ppt.pdf"


class AuPptMarkdownOcrTest(unittest.TestCase):
    def test_ocr_on_au_ppt_keeps_markdown_structure_and_front_matter(self) -> None:
        payload = ASSET_PDF.read_bytes()
        document = pdfium.PdfDocument(str(ASSET_PDF))
        expected_pages = len(document)
        document.close()

        class FakeClient:
            def get_file(self, file_id: str) -> str:
                return "documents/au-ppt.pdf"

            def download_file(self, file_path: str, dest: Path) -> Path:
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)
                return dest

        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "store") as store:
                store.save_raw_posts(
                    [
                        RawPost(
                            channel="@alpha_stocks",
                            message_id=1,
                            posted_at=datetime(
                                2026, 12, 19, 8, 0, tzinfo=timezone.utc
                            ),
                            text="",
                            media_kind="document",
                            file_name="au-ppt.pdf",
                            file_id="doc-au-ppt",
                        )
                    ]
                )
                result = run_ocr(store, FakeClient(), Path(tmp) / "media")
                self.assertEqual(result.processed, 1)
                self.assertEqual(result.failed, 0)
                self.assertEqual(store.posts_missing_ocr(), [])

                pages_dir = Path(tmp) / "media" / "pages" / "_alpha_stocks_1"
                page_files = sorted(pages_dir.glob("page_*.pdf"))
                self.assertEqual(len(page_files), expected_pages)
                self.assertEqual(page_files[0].name, "page_001.pdf")

                report_path = (
                    Path(tmp) / "store" / "reports" / "alpha_stocks_1.md"
                )
                self.assertTrue(report_path.is_file())
                report_lines = report_path.read_text(
                    encoding="utf-8"
                ).splitlines()
                page_lines = [
                    line for line in report_lines if line.startswith("page ")
                ]
                self.assertEqual(len(page_lines), expected_pages)
                self.assertIn(f"pages: {expected_pages} |", report_lines[1])
                for page_line in page_lines:
                    self.assertIn("docling_standard", page_line)
                    self.assertIn("gate:", page_line)
                self.assertIn(
                    "page 001: PENDING -> ", page_lines[0]
                )

                post = store.list_raw_posts()[0]
                text = post.ocr_text
                self.assertIn("## Q2'FY27 Earnings presentation", text)
                self.assertIn("AU SMALL FINANCE BANK", text.upper())
                self.assertIn("| Interest Earned", text)
                self.assertIn("10,915", text)
                self.assertIn("1,70,460", text)
                self.assertIn("## Balance sheet", text)

                ocr_dir = Path(tmp) / "store" / "ocr"
                markdown_files = sorted(ocr_dir.glob("*.md"))
                self.assertEqual(len(markdown_files), 1)
                self.assertEqual(list(ocr_dir.glob("*.txt")), [])
                saved = markdown_files[0].read_text(encoding="utf-8")
                self.assertIn('channel: "@alpha_stocks"', saved)
                self.assertIn('source_url: "https://t.me/alpha_stocks/1"', saved)
                self.assertIn('file_name: "au-ppt.pdf"', saved)
                self.assertIn("## Q2'FY27 Earnings presentation", saved)

                digest_text = build_digest([post])[0].text
                self.assertIn("[PDF] au-ppt.pdf", digest_text)
                self.assertIn("Source: https://t.me/alpha_stocks/1", digest_text)


if __name__ == "__main__":
    unittest.main()
