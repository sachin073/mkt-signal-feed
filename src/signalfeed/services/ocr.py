"""Download PDF and image posts and extract their text with Docling + RapidOCR."""

from __future__ import annotations

import logging
import os
import warnings
from dataclasses import dataclass
from pathlib import Path

from signalfeed.models import RawPost
from signalfeed.persistence.store import Store

MAX_SAVED_OCR_CHARS = 4000
MAX_PRINTED_CHARS = 160
_CONVERTER: object | None = None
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
    """Create the Docling converter once. It loads the models on first use.

    Docling uses CUDA when PyTorch sees a GPU, and falls back to CPU.
    """
    global _CONVERTER
    if _CONVERTER is None:
        _quiet_libraries()
        from docling.datamodel.accelerator_options import (
            AcceleratorDevice,
            AcceleratorOptions,
        )
        from docling.datamodel.base_models import InputFormat
        from docling.datamodel.pipeline_options import PdfPipelineOptions
        from docling.document_converter import DocumentConverter, PdfFormatOption

        pipeline_options = PdfPipelineOptions()
        pipeline_options.accelerator_options = AcceleratorOptions(
            device=AcceleratorDevice.AUTO
        )
        _CONVERTER = DocumentConverter(
            format_options={
                InputFormat.PDF: PdfFormatOption(
                    pipeline_options=pipeline_options
                )
            }
        )
    return _CONVERTER


def extract_text(path: Path) -> str:
    """Extract text from a PDF or image file with Docling (OCR when needed).

    Collect every text item, including page headers (slide titles), because
    export_to_text() drops them. Tables are added as markdown text.
    """
    converter = _get_converter()
    result = converter.convert(str(path))  # type: ignore[attr-defined]
    document = result.document
    parts = [
        str(item.text).strip()
        for item in document.texts
        if getattr(item, "text", "").strip()
    ]
    for table in getattr(document, "tables", []) or []:
        markdown = str(table.export_to_markdown(doc=document)).strip()
        if markdown:
            parts.append(markdown)
    return "\n".join(parts)


def _safe_channel(channel: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "_-" else "_" for ch in channel)


def _suffix(post: RawPost, file_path: str) -> str:
    for name in (post.file_name, file_path):
        suffix = Path(name).suffix
        if suffix:
            return suffix
    return ".jpg" if post.media_kind == "photo" else ".bin"


def run_ocr(
    store: Store,
    client: object,
    media_dir: Path,
    *,
    limit: int | None = None,
) -> OcrResult:
    """Download every media post that has no OCR text and extract its text."""
    media_dir.mkdir(parents=True, exist_ok=True)
    posts = store.posts_missing_ocr()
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
            raw_text = extract_text(dest)
            first = _first_line(raw_text)
            if not first:
                raise ValueError("no text found in file")
            text = " ".join(raw_text.split())
            store.save_ocr_text(
                post.channel, post.message_id, text[:MAX_SAVED_OCR_CHARS]
            )
            processed += 1
            logger.info("ocr: (%s) done, %d chars, first line: %s", label, len(text), first)
            lines.append(f"{label}: {first}")
        except Exception as exc:  # Keep going when one file fails.
            failed += 1
            logger.error("ocr: (%s) failed: %s", label, exc)
            lines.append(f"{label}: OCR failed: {exc}")
    logger.info("ocr: processed %d, failed %d", processed, failed)
    return OcrResult(processed=processed, failed=failed, lines=tuple(lines))
