"""Download PDF and image posts and extract their text with Docling + RapidOCR."""

from __future__ import annotations

import logging
import os
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.pdf_pages import (
    PAGE_EMPTY,
    PAGE_FAILED,
    PAGE_PARSED,
    PageResult,
    build_report,
    split_pdf_to_pages,
)

MAX_SAVED_OCR_CHARS = 4_000_000
MAX_PRINTED_CHARS = 160
DOCLING_METHOD = "docling_standard"
_CONVERTER_LOCAL = threading.local()
logger = logging.getLogger(__name__)
_QUIET_DONE = False


def _quiet_libraries() -> None:
    """Hide Docling, RapidOCR and Transformers log lines and progress bars."""
    global _QUIET_DONE
    if _QUIET_DONE:
        return
    _QUIET_DONE = True
    # Set before transformers/huggingface_hub import so bars stay off.
    os.environ.setdefault("HF_HUB_DISABLE_PROGRESS_BARS", "1")
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
    os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")
    warnings.filterwarnings("ignore")
    prefixes = (
        "RapidOCR",
        "rapidocr",
        "docling",
        "docling_core",
        "docling_ibm_models",
        "docling_parse",
        "transformers",
        "huggingface_hub",
        "onnxruntime",
        "easyocr",
        "PIL",
    )
    for name in prefixes:
        logging.getLogger(name).disabled = True
    logging.getLogger("docling.models.stages.ocr.rapid_ocr_model").disabled = True
    # A disabled parent logger does not disable child loggers. Find them all.
    for name, logger in list(logging.root.manager.loggerDict.items()):
        if isinstance(logger, logging.Logger) and name.startswith(prefixes):
            logger.disabled = True


@dataclass(frozen=True, slots=True)
class OcrResult:
    processed: int
    failed: int
    lines: tuple[str, ...] = ()


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = " ".join(line.split())
        if line:
            if len(line) > MAX_PRINTED_CHARS:
                return line[: MAX_PRINTED_CHARS - 3].rstrip() + "..."
            return line
    return ""


def _get_converter() -> object:
    """Create one Docling converter per worker thread, on first use.

    Docling uses CUDA when PyTorch sees a GPU, and falls back to CPU.
    """
    converter = getattr(_CONVERTER_LOCAL, "converter", None)
    if converter is None:
        _quiet_libraries()
        from docling.datamodel.accelerator_options import (
            AcceleratorDevice,
            AcceleratorOptions,
        )
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import (
            OcrAutoOptions,
            PdfPipelineOptions,
        )
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pipeline_options = PdfPipelineOptions()
        pipeline_options.accelerator_options = AcceleratorOptions(
            device=AcceleratorDevice.AUTO
        )
        # Force OCR on every page, including slides that are stored as images.
        pipeline_options.ocr_options = OcrAutoOptions(force_full_page_ocr=True)
        converter = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(
                    pipeline_options=pipeline_options
                )
            }
        )
        _CONVERTER_LOCAL.converter = converter
    return converter


def _clean_text(text: str) -> str:
    """Keep line breaks and paragraphs. Collapse spaces inside each line."""
    lines: list[str] = []
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if line:
            lines.append(line)
        elif lines and lines[-1] != "":
            lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines)


def extract_document_text(path: Path) -> tuple[str, str]:
    """Extract readable text from a PDF or image file with Docling.

    Returns (text, suffix). Docling Markdown is used first and saved as .md.
    If Markdown is empty or fails, plain text is collected from every text
    item (page headers included) and saved as .txt.
    """
    converter = _get_converter()
    result = converter.convert(str(path))  # type: ignore[attr-defined]
    document = result.document
    try:
        markdown = str(document.export_to_markdown()).strip()
    except Exception:
        markdown = ""
    if markdown:
        lowered = markdown.lower()
        missing = [
            str(item.text).strip()
            for item in document.texts
            if getattr(item, "text", "").strip()
            and str(item.text).strip().lower() not in lowered
        ]
        if missing:
            markdown = markdown + "\n\n" + "\n".join(missing)
        return markdown, ".md"
    parts = [
        str(item.text).strip()
        for item in document.texts
        if getattr(item, "text", "").strip()
    ]
    for table in getattr(document, "tables", []) or []:
        table_text = str(table.export_to_markdown(doc=document)).strip()
        if table_text:
            parts.append(table_text)
    return "\n".join(parts), ".txt"


def extract_text(path: Path) -> str:
    """Return only the extracted text (Markdown when available)."""
    return extract_document_text(path)[0]


def _safe_channel(channel: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in channel)


def _suffix(post: RawPost, file_path: str) -> str:
    for name in (post.file_name, file_path):
        suffix = Path(name).suffix
        if suffix:
            return suffix
    return ".jpg" if post.media_kind == "photo" else ".bin"


def _page_paths(dest: Path, media_dir: Path, post: RawPost) -> list[Path]:
    if dest.suffix.lower() != ".pdf":
        return [dest]
    pages_dir = (
        media_dir / "pages" / f"{_safe_channel(post.channel)}_{post.message_id}"
    )
    return split_pdf_to_pages(dest, pages_dir)


def _extract_page(page_number: int, page_path: Path) -> PageResult:
    try:
        raw_text, suffix = extract_document_text(page_path)
    except Exception as exc:
        return PageResult(
            page_number,
            page_path,
            PAGE_FAILED,
            DOCLING_METHOD,
            reason=str(exc) or type(exc).__name__,
        )
    text = _clean_text(raw_text)
    if not _first_line(text):
        return PageResult(
            page_number,
            page_path,
            PAGE_EMPTY,
            DOCLING_METHOD,
            reason="no text found",
        )
    return PageResult(
        page_number,
        page_path,
        PAGE_PARSED,
        DOCLING_METHOD,
        chars=len(text),
        text=text,
        suffix=suffix,
    )


def _process_pages(
    page_paths: list[Path], page_workers: int
) -> list[PageResult]:
    tasks = list(enumerate(page_paths, start=1))
    if not tasks:
        return []
    workers = max(1, min(page_workers, len(tasks)))
    if workers == 1:
        return [_extract_page(number, path) for number, path in tasks]
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(
            pool.map(lambda item: _extract_page(item[0], item[1]), tasks)
        )


def run_ocr(
    store: Store,
    client: object,
    media_dir: Path,
    *,
    limit: int | None = None,
    force: bool = False,
    page_workers: int = 2,
) -> OcrResult:
    """Download media posts and extract their text.

    PDFs are split into page PDFs. Pages run in parallel, and each post gets a
    report with the final state and reason for every page. By default, only
    posts with no OCR text are processed. With force=True, every media post is
    processed again.
    """
    media_dir.mkdir(parents=True, exist_ok=True)
    posts = store.posts_with_media() if force else store.posts_missing_ocr()
    if limit is not None:
        posts = posts[:limit]
    logger.info("ocr: %d media post(s) to process", len(posts))
    processed = 0
    failed = 0
    lines: list[str] = []
    for post in posts:
        label = f"{post.channel} {post.message_id}"
        try:
            file_path = client.get_file(post.file_id)  # type: ignore[attr-defined]
            dest = media_dir / (
                f"{_safe_channel(post.channel)}_{post.message_id}"
                f"{_suffix(post, file_path)}"
            )
            logger.info("ocr: (%s) downloading to %s", label, dest.name)
            client.download_file(file_path, dest)  # type: ignore[attr-defined]
            logger.info("ocr: (%s) extracting text", label)
            page_paths = _page_paths(dest, media_dir, post)
            results = _process_pages(page_paths, page_workers)
            report = build_report(
                label, post.file_name or dest.name, results
            )
            report_path = store.save_ocr_report(
                post.channel, post.message_id, report
            )
            parsed_pages = [
                page for page in results if page.state == PAGE_PARSED
            ]
            raw_text = "\n\n".join(page.text for page in parsed_pages)
            first = _first_line(raw_text)
            if not first:
                raise ValueError("no text found in file")
            suffix = (
                ".md"
                if any(page.suffix == ".md" for page in parsed_pages)
                else ".txt"
            )
            text = _clean_text(raw_text)
            saved_text = text[:MAX_SAVED_OCR_CHARS]
            note = ""
            if len(text) > MAX_SAVED_OCR_CHARS:
                note = (
                    f"OCR text cut off: saved {len(saved_text)} of {len(text)} chars"
                )
                logger.warning("ocr: (%s) %s", label, note)
            store.save_ocr_text(
                post.channel, post.message_id, saved_text, note, suffix=suffix
            )
            processed += 1
            logger.info(
                "ocr: (%s) done, %d chars, %d/%d page(s) parsed, report: %s",
                label,
                len(text),
                len(parsed_pages),
                len(results),
                report_path,
            )
            lines.append(f"{label}: {first}")
        except Exception as exc:  # Keep going when one file fails.
            failed += 1
            logger.error("ocr: (%s) failed: %s", label, exc)
            lines.append(f"{label}: OCR failed: {exc}")
    logger.info("ocr: processed %d, failed %d", processed, failed)
    return OcrResult(processed=processed, failed=failed, lines=tuple(lines))
