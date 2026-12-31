import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from signalfeed.config import QualityGateConfig
from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.digest import build_digest
from signalfeed.services.fallback import (
    CLOUD_METHOD,
    GOOGLE_METHOD,
    LLAMA_PARSE_METHOD,
    LOCAL_METHOD,
    FallbackResult,
)
from signalfeed.services.ocr import _PageContext, _process_page, run_ocr
from signalfeed.services.pdf_pages import PAGE_PARSED
from signalfeed.services.quality_gate import ImageMetrics


class FakeClient:
    def __init__(self) -> None:
        self.files = {"doc-1": "documents/results.pdf", "pic-1": "photos/chart.jpg"}
        self.downloaded: list[tuple[str, Path]] = []

    def get_file(self, file_id: str) -> str:
        return self.files[file_id]

    def download_file(self, file_path: str, dest: Path) -> Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"%PDF-fake")
        self.downloaded.append((file_path, dest))
        return dest


def make_media_post(
    message_id: int, *, media_kind: str, file_id: str, file_name: str = ""
) -> RawPost:
    return RawPost(
        channel="@alpha_stocks",
        message_id=message_id,
        posted_at=datetime(2026, 12, 19, 8, 0, tzinfo=timezone.utc),
        text="",
        media_kind=media_kind,
        file_id=file_id,
        file_name=file_name,
    )


class OcrTest(unittest.TestCase):
    def test_ocr_extracts_pdf_and_image_text_and_digest_uses_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "store") as store:
                store.save_raw_posts(
                    [
                        make_media_post(
                            1,
                            media_kind="document",
                            file_id="doc-1",
                            file_name="results.pdf",
                        ),
                        make_media_post(2, media_kind="photo", file_id="pic-1"),
                    ]
                )
                client = FakeClient()
                with mock.patch(
                    "signalfeed.services.ocr.extract_document_text",
                    side_effect=[
                        ("# RELIANCE\n\nQ4 profit up 12 percent", ".md"),
                        ("# TCS\n\nBuyback approved", ".md"),
                    ],
                ), mock.patch(
                    "signalfeed.services.ocr.split_pdf_to_pages",
                    side_effect=lambda pdf, pages_dir: [pdf],
                ):
                    result = run_ocr(
                        store,
                        client,
                        Path(tmp) / "media",
                        quality=QualityGateConfig(enabled=False),
                    )
                self.assertEqual(result.processed, 2)
                self.assertEqual(result.failed, 0)
                self.assertEqual(store.posts_missing_ocr(), [])
                posts = store.list_raw_posts()
                self.assertEqual(
                    posts[0].ocr_text,
                    "# RELIANCE\n\nQ4 profit up 12 percent",
                )
                ocr_files = sorted(
                    p.name for p in (Path(tmp) / "store" / "ocr").iterdir()
                )
                self.assertIn("RELIANCE.md", ocr_files)
                markdown = (
                    Path(tmp) / "store" / "ocr" / "RELIANCE.md"
                ).read_text(encoding="utf-8")
                self.assertIn('channel: "@alpha_stocks"', markdown)
                self.assertIn(
                    'source_url: "https://t.me/alpha_stocks/1"', markdown
                )
                self.assertTrue(markdown.endswith("# RELIANCE\n\nQ4 profit up 12 percent"))
                self.assertEqual(
                    client.downloaded[0][0], "documents/results.pdf"
                )
                digest_text = build_digest(posts)[0].text
                self.assertIn("[PDF] results.pdf", digest_text)
                self.assertIn("RELIANCE", digest_text)
                self.assertIn("Q4 profit up 12 percent", digest_text)
                report = (
                    Path(tmp) / "store" / "reports" / "alpha_stocks_1.md"
                ).read_text(encoding="utf-8")
                self.assertIn("pages: 1 | parsed: 1 | empty: 0 | failed: 0", report)
                self.assertIn(
                    "page 001: PENDING -> PARSED (docling_standard,", report
                )

    def test_force_reprocesses_posts_with_ocr_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with Store(Path(tmp) / "store") as store:
                store.save_raw_posts(
                    [
                        make_media_post(
                            1,
                            media_kind="document",
                            file_id="doc-1",
                            file_name="results.pdf",
                        )
                    ]
                )
                client = FakeClient()
                with mock.patch(
                    "signalfeed.services.ocr.extract_document_text",
                    side_effect=[
                        ("# FIRST\n\nOld text", ".md"),
                        ("# SECOND\n\nNew text", ".md"),
                    ],
                ), mock.patch(
                    "signalfeed.services.ocr.split_pdf_to_pages",
                    side_effect=lambda pdf, pages_dir: [pdf],
                ):
                    quality = QualityGateConfig(enabled=False)
                    first = run_ocr(
                        store, client, Path(tmp) / "media", quality=quality
                    )
                    skipped = run_ocr(
                        store, client, Path(tmp) / "media", quality=quality
                    )
                    forced = run_ocr(
                        store,
                        client,
                        Path(tmp) / "media",
                        force=True,
                        quality=quality,
                    )
                self.assertEqual(first.processed, 1)
                self.assertEqual(skipped.processed, 0)
                self.assertEqual(forced.processed, 1)
                self.assertEqual(
                    store.list_raw_posts()[0].ocr_text,
                    "# SECOND\n\nNew text",
                )


class PresentationOcrTest(unittest.TestCase):
    def test_presentation_skips_docling_and_uses_google(self) -> None:
        calls: list[str] = []

        class FakeGoogle:
            method = GOOGLE_METHOD
            max_attempts = 3
            error_wait_seconds = 30

            def extract(
                self,
                image: object,
                existing_text: str = "",
                page_path: Path | None = None,
            ) -> FallbackResult:
                calls.append(GOOGLE_METHOD)
                return FallbackResult(
                    GOOGLE_METHOD, text="Q2 FY27 highlights\nProfit up 12%"
                )

        context = _PageContext(
            quality=QualityGateConfig(
                enabled=True,
                min_words=3,
                high_dark_pixel_ratio=1.0,
                large_graphic_area_ratio=1.0,
                presentation=True,
            ),
            local=None,
            google=FakeGoogle(),
            presentation=True,
        )
        metrics = ImageMetrics(0.0, 1.0, 0, 0, 0, 0.0)
        with mock.patch(
            "signalfeed.services.ocr.extract_document_text",
        ) as docling, mock.patch(
            "signalfeed.services.ocr.load_page_image",
            return_value=object(),
        ), mock.patch(
            "signalfeed.services.ocr.measure_image",
            return_value=metrics,
        ):
            result = _process_page(2, Path("slide.pdf"), context, 3)
        docling.assert_not_called()
        self.assertEqual(calls, [GOOGLE_METHOD])
        self.assertEqual(result.state, PAGE_PARSED)
        self.assertEqual(result.method, GOOGLE_METHOD)
        self.assertEqual(result.text, "Q2 FY27 highlights\nProfit up 12%")


class ChainOcrTest(unittest.TestCase):
    def test_llama_parse_runs_between_local_and_cloud(self) -> None:
        calls: list[str] = []

        class FakeFallback:
            def __init__(self, method: str, text: str) -> None:
                self.method = method
                self._text = text

            def extract(
                self,
                image: object,
                existing_text: str = "",
                page_path: Path | None = None,
            ) -> FallbackResult:
                calls.append(self.method)
                return FallbackResult(self.method, text=self._text)

        good_text = "line one\nline two\nline three"
        context = _PageContext(
            quality=QualityGateConfig(
                enabled=True,
                min_words=3,
                high_dark_pixel_ratio=1.0,
                large_graphic_area_ratio=1.0,
            ),
            local=FakeFallback(LOCAL_METHOD, "tiny"),
            llamaparse=FakeFallback(LLAMA_PARSE_METHOD, good_text),
            cloud=FakeFallback(CLOUD_METHOD, good_text),
        )
        metrics = ImageMetrics(0.0, 1.0, 0, 0, 0, 0.0)
        with mock.patch(
            "signalfeed.services.ocr.extract_document_text",
            return_value=("tiny", ".md"),
        ), mock.patch(
            "signalfeed.services.ocr.load_page_image",
            return_value=object(),
        ), mock.patch(
            "signalfeed.services.ocr.measure_image",
            return_value=metrics,
        ):
            result = _process_page(2, Path("page_002.pdf"), context, 3)
        self.assertEqual(calls, [LOCAL_METHOD, LLAMA_PARSE_METHOD])
        self.assertEqual(result.state, PAGE_PARSED)
        self.assertEqual(result.method, LLAMA_PARSE_METHOD)
        self.assertEqual(result.text, good_text)

    def test_google_runs_before_llama_parse(self) -> None:
        calls: list[str] = []

        class FakeFallback:
            def __init__(self, method: str, text: str) -> None:
                self.method = method
                self._text = text

            def extract(
                self,
                image: object,
                existing_text: str = "",
                page_path: Path | None = None,
            ) -> FallbackResult:
                calls.append(self.method)
                return FallbackResult(self.method, text=self._text)

        good_text = "line one\nline two\nline three"
        context = _PageContext(
            quality=QualityGateConfig(
                enabled=True,
                min_words=3,
                high_dark_pixel_ratio=1.0,
                large_graphic_area_ratio=1.0,
            ),
            local=None,
            llamaparse=FakeFallback(LLAMA_PARSE_METHOD, good_text),
            google=FakeFallback(GOOGLE_METHOD, good_text),
            cloud=FakeFallback(CLOUD_METHOD, good_text),
        )
        metrics = ImageMetrics(0.0, 1.0, 0, 0, 0, 0.0)
        with mock.patch(
            "signalfeed.services.ocr.extract_document_text",
            return_value=("tiny", ".md"),
        ), mock.patch(
            "signalfeed.services.ocr.load_page_image",
            return_value=object(),
        ), mock.patch(
            "signalfeed.services.ocr.measure_image",
            return_value=metrics,
        ):
            result = _process_page(2, Path("page_002.pdf"), context, 3)
        self.assertEqual(calls, [GOOGLE_METHOD])
        self.assertEqual(result.state, PAGE_PARSED)
        self.assertEqual(result.method, GOOGLE_METHOD)
        self.assertEqual(result.text, good_text)


if __name__ == "__main__":
    unittest.main()
