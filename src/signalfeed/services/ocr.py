"""Download PDF and image posts and extract their text with Docling + RapidOCR.

Each page goes through a quality gate (OpenCV + rules, no LLM). Pages that
fail the gate go to the local VLM, then Google, then LlamaParse, then the
cloud VLM when configured. Unresolved pages go to the manual review queue.
"""

from __future__ import annotations

import logging
import os
import threading
import time
import warnings
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, replace
from pathlib import Path

from signalfeed.config import FallbackConfig, LlamaParseConfig, QualityGateConfig
from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.fallback import (
    CLOUD_METHOD,
    GOOGLE_METHOD,
    LOCAL_METHOD,
    LlamaParseFallback,
    VisionFallback,
)
from signalfeed.services.pdf_pages import (
    PAGE_EMPTY,
    PAGE_FAILED,
    PAGE_MANUAL_REVIEW,
    PAGE_PARSED,
    PageResult,
    PageStep,
    build_report,
    count_failed_calls,
    split_pdf_to_pages,
)
from signalfeed.services.markdown_clean import (
    clean_markdown,
    detect_presentation,
    front_matter_fields,
    is_short_passed_page,
)
from signalfeed.services.transcript import separate_speaker_turns
from signalfeed.services.quality_gate import (
    GATE_BLANK,
    GATE_OFF,
    GATE_PASS,
    GATE_RETRY,
    GATE_UNAVAILABLE,
    GateResult,
    ImageMetrics,
    evaluate_gate,
    gate_config_for_file,
    load_page_image,
    measure_image,
)

MAX_SAVED_OCR_CHARS = 4_000_000
MAX_PRINTED_CHARS = 160
DOCLING_METHOD = "docling_standard"
_CONVERTER_LOCAL = threading.local()
_EXECUTOR_LOCK = threading.Lock()
_EXECUTORS: dict[tuple[str, int], ThreadPoolExecutor] = {}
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
    review: int = 0
    failed_calls: int = 0


@dataclass(frozen=True, slots=True)
class PageContext:
    quality: QualityGateConfig
    local: VisionFallback | None
    llamaparse: LlamaParseFallback | None = None
    google: VisionFallback | None = None
    cloud: VisionFallback | None = None
    presentation: bool = False


_PageContext = PageContext


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = " ".join(line.split())
        if line:
            if len(line) > MAX_PRINTED_CHARS:
                return line[: MAX_PRINTED_CHARS - 3].rstrip() + "..."
            return line
    return ""


def get_ocr_executor(workers: int, name: str = "telegram") -> ThreadPoolExecutor:
    """Return one worker pool per source name and worker count.

    Telegram and Screener use separate pools, so heavy Screener OCR does not
    block Telegram OCR. Reusing the same threads keeps one Docling model copy
    per worker and stops model reloads (and RAM growth) on every OCR cycle.
    """
    count = max(1, workers)
    key = (name, count)
    with _EXECUTOR_LOCK:
        executor = _EXECUTORS.get(key)
        if executor is None:
            executor = ThreadPoolExecutor(
                max_workers=count, thread_name_prefix=f"ocr-{name}"
            )
            _EXECUTORS[key] = executor
        return executor


def _get_converter() -> object:
    """Create one Docling converter per worker thread, on first use.

    Docling uses CUDA when PyTorch sees a GPU, and falls back to CPU.
    Worker threads are kept alive in their pool, so each thread loads
    its model once for the life of the process.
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


def prepare_page_text(raw_text: str) -> str:
    """Clean page text and split inline transcript speaker turns."""
    return separate_speaker_turns(_clean_text(raw_text))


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


def process_page(
    page_number: int,
    page_path: Path,
    context: _PageContext,
    total_pages: int = 1,
) -> PageResult:
    quality = context.quality
    steps: list[PageStep] = []
    image = None
    image_metrics: ImageMetrics | None = None
    image_loaded = False
    image_error = ""

    def gate_for(text: str) -> GateResult:
        nonlocal image, image_metrics, image_loaded, image_error
        if not quality.enabled:
            return GateResult(GATE_OFF)
        if not image_loaded:
            image_loaded = True
            try:
                image = load_page_image(page_path)
                image_metrics = measure_image(image)
            except Exception as exc:
                image_error = str(exc) or type(exc).__name__
        if image_metrics is None:
            return GateResult(GATE_UNAVAILABLE)
        return evaluate_gate(
            text, image_metrics, quality, page_number, total_pages
        )

    # Presentation files skip Docling and use only Google. A gate failure is
    # retried at once. An API error waits before the next try.
    if context.presentation and context.google is not None:
        google = context.google
        chosen_text = ""
        review_reasons: list[str] = []
        resolved = False
        for attempt in range(1, google.max_attempts + 1):
            if image is None and not image_loaded:
                image_loaded = True
                try:
                    image = load_page_image(page_path)
                    image_metrics = measure_image(image)
                except Exception as exc:
                    image_error = str(exc) or type(exc).__name__
            if image is None:
                review_reasons.append(
                    f"page image unreadable: {image_error or 'unknown error'}"
                )
                break
            result = google.extract(image, "", page_path)
            if result.error:
                steps.append(
                    PageStep(PAGE_FAILED, google.method, 0, result.error)
                )
                review_reasons.append(f"{google.method}: {result.error}")
                if attempt < google.max_attempts and google.error_wait_seconds:
                    time.sleep(google.error_wait_seconds)
                continue
            fallback_text = prepare_page_text(result.text)
            fallback_gate = gate_for(fallback_text)
            if not _first_line(fallback_text):
                steps.append(
                    PageStep(
                        PAGE_EMPTY,
                        google.method,
                        0,
                        "no text found",
                        fallback_gate.status,
                        fallback_gate.triggered_rules,
                    )
                )
                review_reasons.append(f"{google.method}: no text found")
                continue
            steps.append(
                PageStep(
                    PAGE_PARSED,
                    google.method,
                    len(fallback_text),
                    "",
                    fallback_gate.status,
                    fallback_gate.triggered_rules,
                )
            )
            chosen_text = fallback_text
            if fallback_gate.status in (GATE_PASS, GATE_OFF, GATE_UNAVAILABLE):
                review_reasons.clear()
                resolved = True
                break
            review_reasons.extend(
                f"{google.method}: {rule}"
                for rule in fallback_gate.triggered_rules
            )
        final_state = PAGE_PARSED if resolved else PAGE_MANUAL_REVIEW
        review_reason = (
            "; ".join(review_reasons)
            if final_state == PAGE_MANUAL_REVIEW
            else ""
        )
        return PageResult(
            page_number,
            page_path,
            final_state,
            google.method,
            chars=len(chosen_text),
            text=chosen_text,
            suffix=".md" if chosen_text else "",
            steps=tuple(steps),
            review_reason=review_reason,
        )

    # Step 1: Docling standard extraction.
    docling_text = ""
    docling_suffix = ""
    docling_state = PAGE_PARSED
    docling_reason = ""
    try:
        raw_text, docling_suffix = extract_document_text(page_path)
        docling_text = prepare_page_text(raw_text)
        if not _first_line(docling_text):
            docling_state = PAGE_EMPTY
            docling_reason = "no text found"
            docling_text = ""
    except Exception as exc:
        docling_state = PAGE_FAILED
        docling_reason = str(exc) or type(exc).__name__
    docling_gate = gate_for(docling_text)
    steps.append(
        PageStep(
            docling_state,
            DOCLING_METHOD,
            len(docling_text),
            docling_reason,
            docling_gate.status,
            docling_gate.triggered_rules,
        )
    )

    chosen_text = docling_text
    chosen_suffix = docling_suffix
    chosen_method = DOCLING_METHOD
    review_reasons: list[str] = []
    final_state = docling_state

    gate_blocks = docling_gate.status in (GATE_RETRY, GATE_BLANK)
    if not quality.enabled or docling_gate.status in (
        GATE_PASS,
        GATE_UNAVAILABLE,
    ):
        final_state = docling_state
    elif docling_gate.status == GATE_BLANK:
        final_state = PAGE_EMPTY
    elif gate_blocks:
        review_reasons.extend(docling_gate.triggered_rules)
        resolved = False
        for fallback in (
            context.local,
            context.google,
            context.llamaparse,
            context.cloud,
        ):
            if fallback is None:
                continue
            if image is None:
                review_reasons.append(
                    f"page image unreadable: {image_error or 'unknown error'}"
                )
                break
            result = fallback.extract(image, docling_text, page_path)
            if result.error:
                steps.append(
                    PageStep(PAGE_FAILED, fallback.method, 0, result.error)
                )
                review_reasons.append(f"{fallback.method}: {result.error}")
                continue
            fallback_text = prepare_page_text(result.text)
            fallback_gate = gate_for(fallback_text)
            if not _first_line(fallback_text):
                steps.append(
                    PageStep(
                        PAGE_EMPTY,
                        fallback.method,
                        0,
                        "no text found",
                        fallback_gate.status,
                        fallback_gate.triggered_rules,
                    )
                )
                review_reasons.append(f"{fallback.method}: no text found")
                continue
            steps.append(
                PageStep(
                    PAGE_PARSED,
                    fallback.method,
                    len(fallback_text),
                    "",
                    fallback_gate.status,
                    fallback_gate.triggered_rules,
                )
            )
            if fallback_gate.status == GATE_PASS:
                chosen_text = fallback_text
                chosen_suffix = ".md"
                chosen_method = fallback.method
                final_state = PAGE_PARSED
                review_reasons.clear()
                resolved = True
                break
            if not chosen_text:
                chosen_text = fallback_text
                chosen_suffix = ".md"
                chosen_method = fallback.method
            review_reasons.extend(
                f"{fallback.method}: {rule}"
                for rule in fallback_gate.triggered_rules
            )
        if not resolved:
            final_state = PAGE_MANUAL_REVIEW
    review_reason = ""
    if final_state == PAGE_MANUAL_REVIEW:
        review_reason = "; ".join(review_reasons) or "quality gate retry"
    return PageResult(
        page_number,
        page_path,
        final_state,
        chosen_method if chosen_text else DOCLING_METHOD,
        chars=len(chosen_text),
        reason=docling_reason if final_state == PAGE_EMPTY else "",
        text=chosen_text,
        suffix=chosen_suffix,
        steps=tuple(steps),
        review_reason=review_reason,
    )


def process_pages(
    page_paths: list[Path],
    page_workers: int,
    context: PageContext,
    on_page_done: Callable[[], None] | None = None,
) -> list[PageResult]:
    tasks = list(enumerate(page_paths, start=1))
    if not tasks:
        return []
    workers = max(1, page_workers)
    total_pages = len(page_paths)
    if workers == 1:
        results: list[PageResult] = []
        for number, path in tasks:
            results.append(process_page(number, path, context, total_pages))
            if on_page_done is not None:
                on_page_done()
        return results
    pool_name = "telegram"
    if context.presentation and context.google is not None:
        capacity = context.google.parallel_capacity
        if capacity > workers:
            workers = capacity
            pool_name = "telegram-google"
    pool = get_ocr_executor(workers, name=pool_name)
    futures = {
        pool.submit(process_page, number, path, context, total_pages): index
        for index, (number, path) in enumerate(tasks)
    }
    ordered: list[PageResult | None] = [None] * len(tasks)
    for future in as_completed(futures):
        ordered[futures[future]] = future.result()
        if on_page_done is not None:
            on_page_done()
    return [page for page in ordered if page is not None]


_process_page = process_page


def run_ocr(
    store: Store,
    client: object,
    media_dir: Path,
    *,
    limit: int | None = None,
    force: bool = False,
    page_workers: int = 4,
    quality: QualityGateConfig | None = None,
    fallback_local: FallbackConfig | None = None,
    fallback_llamaparse: LlamaParseConfig | None = None,
    fallback_google: FallbackConfig | None = None,
    fallback_cloud: FallbackConfig | None = None,
) -> OcrResult:
    """Download media posts and extract their text.

    PDFs are split into page PDFs. Pages run in parallel. Every page goes
    through the quality gate. Pages flagged by the gate try the local VLM,
    then Google, then LlamaParse, then the cloud VLM, when enabled. Pages that stay
    unresolved go to the manual review queue. By default, only posts with no
    OCR text are processed. With force=True, every media post is processed.
    """
    quality = quality or QualityGateConfig()
    local = (
        VisionFallback(LOCAL_METHOD, fallback_local)
        if fallback_local and fallback_local.enabled
        else None
    )
    llamaparse = (
        LlamaParseFallback(fallback_llamaparse)
        if fallback_llamaparse and fallback_llamaparse.enabled
        else None
    )
    google = (
        VisionFallback(GOOGLE_METHOD, fallback_google)
        if fallback_google and fallback_google.enabled
        else None
    )
    cloud = (
        VisionFallback(CLOUD_METHOD, fallback_cloud)
        if fallback_cloud and fallback_cloud.enabled
        else None
    )
    context = PageContext(
        quality=quality,
        local=local,
        llamaparse=llamaparse,
        google=google,
        cloud=cloud,
    )
    media_dir.mkdir(parents=True, exist_ok=True)
    posts = store.posts_with_media() if force else store.posts_missing_ocr()
    if limit is not None:
        posts = posts[:limit]
    logger.info("ocr: %d media post(s) to process", len(posts))
    processed = 0
    failed = 0
    review_total = 0
    failed_calls = 0
    lines: list[str] = []
    for post in posts:
        label = f"{post.channel} {post.message_id}"
        try:
            file_path = client.get_file(post.file_id)  # type: ignore[attr-defined]
            media_type = _safe_channel(post.media_kind or "other")
            dest = media_dir / media_type / (
                f"{_safe_channel(post.channel)}_{post.message_id}"
                f"{_suffix(post, file_path)}"
            )
            logger.info("ocr: (%s) downloading to %s", label, dest.name)
            client.download_file(file_path, dest)  # type: ignore[attr-defined]
            logger.info("ocr: (%s) extracting text", label)
            page_paths = _page_paths(dest, media_dir, post)
            file_name = post.file_name or dest.name
            file_context = replace(
                context,
                quality=gate_config_for_file(quality, file_name, post.text),
                presentation=detect_presentation(file_name, post.text),
            )
            results = process_pages(page_paths, page_workers, file_context)
            failed_calls += count_failed_calls(results)
            report = build_report(
                label, post.file_name or dest.name, results
            )
            report_path = store.save_ocr_report(
                post.channel, post.message_id, report
            )
            review_items = [
                {
                    "page": page.page_number,
                    "file": page.path.name,
                    "method": page.method,
                    "reasons": page.review_reason,
                }
                for page in results
                if page.state == PAGE_MANUAL_REVIEW
            ]
            store.save_review_items(
                post.channel, post.message_id, review_items
            )
            review_total += len(review_items)
            parsed_pages = [
                page for page in results if page.state == PAGE_PARSED
            ]
            text_pages = [
                page
                for page in results
                if page.text
                and not is_short_passed_page(page.text, page.gate_status)
            ]
            text = clean_markdown(
                [page.text for page in text_pages],
                file_name=file_name,
                caption=post.text,
            )
            first = _first_line(text)
            if not first:
                raise ValueError("no text found in file")
            suffix = (
                ".md"
                if any(page.suffix == ".md" for page in text_pages)
                else ".txt"
            )
            saved_text = text[:MAX_SAVED_OCR_CHARS]
            note = ""
            if len(text) > MAX_SAVED_OCR_CHARS:
                note = (
                    f"OCR text cut off: saved {len(saved_text)} of {len(text)} chars"
                )
                logger.warning("ocr: (%s) %s", label, note)
            store.save_ocr_text(
                post.channel,
                post.message_id,
                saved_text,
                note,
                suffix=suffix,
                extra_fields=front_matter_fields(file_name, saved_text),
            )
            processed += 1
            logger.info(
                "ocr: (%s) done, %d chars, %d/%d page(s) parsed, "
                "%d in manual review, report: %s",
                label,
                len(text),
                len(parsed_pages),
                len(results),
                len(review_items),
                report_path,
            )
            lines.append(f"{label}: {first}")
        except Exception as exc:  # Keep going when one file fails.
            failed += 1
            logger.error("ocr: (%s) failed: %s", label, exc)
            lines.append(f"{label}: OCR failed: {exc}")
    logger.info(
        "ocr: processed %d, failed %d, manual review pages %d, "
        "failed calls %d",
        processed,
        failed,
        review_total,
        failed_calls,
    )
    return OcrResult(
        processed=processed,
        failed=failed,
        lines=tuple(lines),
        review=review_total,
        failed_calls=failed_calls,
    )
