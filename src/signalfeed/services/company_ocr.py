"""OCR company documents downloaded from Screener under data/screener/company."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.config import FallbackConfig, LlamaParseConfig, QualityGateConfig
from signalfeed.persistence.company_store import sanitize_file_part, sanitize_stock_name
from signalfeed.services.markdown_clean import (
    clean_markdown,
    detect_presentation,
    format_front_matter,
    front_matter_fields,
    is_short_passed_page,
)
from signalfeed.services.fallback import (
    CLOUD_METHOD,
    GOOGLE_METHOD,
    LOCAL_METHOD,
    LlamaParseFallback,
    VisionFallback,
)
from signalfeed.services.ocr import (
    MAX_PRINTED_CHARS,
    PageContext,
    get_ocr_executor,
    process_page,
)
from signalfeed.services.pdf_pages import (
    PAGE_MANUAL_REVIEW,
    PAGE_PARSED,
    PageResult,
    build_report,
    count_failed_calls,
    split_pdf_to_pages,
)
from signalfeed.services.quality_gate import gate_config_for_file

logger = logging.getLogger(__name__)

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
OCR_SUFFIXES = {".pdf"} | IMAGE_SUFFIXES


@dataclass(frozen=True, slots=True)
class CompanyOcrResult:
    processed: int
    failed: int
    skipped: int
    review: int
    lines: tuple[str, ...] = ()
    failed_calls: int = 0


def _first_line(text: str) -> str:
    for line in text.splitlines():
        line = " ".join(line.split())
        if line:
            if len(line) > MAX_PRINTED_CHARS:
                return line[: MAX_PRINTED_CHARS - 3].rstrip() + "..."
            return line
    return ""


def _build_context(
    quality: QualityGateConfig | None,
    fallback_local: FallbackConfig | None,
    fallback_llamaparse: LlamaParseConfig | None,
    fallback_google: FallbackConfig | None,
    fallback_cloud: FallbackConfig | None,
) -> PageContext:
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
    return PageContext(
        quality=quality,
        local=local,
        llamaparse=llamaparse,
        google=google,
        cloud=cloud,
    )


def _iter_documents(company_dir: Path) -> list[tuple[str, Path]]:
    documents: list[tuple[str, Path]] = []
    if not company_dir.is_dir():
        return documents
    for stock_dir in sorted(company_dir.iterdir()):
        if not stock_dir.is_dir():
            continue
        for path in sorted(stock_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in OCR_SUFFIXES:
                documents.append((stock_dir.name, path))
    return documents


def _existing_text(ocr_dir: Path, stem: str) -> Path | None:
    for suffix in (".md", ".txt"):
        candidate = ocr_dir / f"{stem}{suffix}"
        if candidate.is_file():
            return candidate
    return None


def _write_review_items(
    review_path: Path, stock: str, file_name: str, items: list[dict[str, object]]
) -> None:
    records: list[dict[str, object]] = []
    if review_path.is_file():
        for line in review_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if (
                str(record.get("stock", "")) == stock
                and str(record.get("file", "")) == file_name
            ):
                continue
            records.append(record)
    stamp = datetime.now(timezone.utc).isoformat()
    for item in items:
        record: dict[str, object] = {
            "stock": stock,
            "file": file_name,
            "added_at": stamp,
        }
        record.update(item)
        records.append(record)
    review_path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(
        json.dumps(record, ensure_ascii=False) + "\n" for record in records
    )
    review_path.write_text(body, encoding="utf-8")


def _finish_document(
    stock: str,
    path: Path,
    results: list[PageResult],
    report_dir: Path,
) -> tuple[str, list[dict[str, object]]]:
    stock_dir = path.parent
    ocr_dir = stock_dir / "ocr"
    stem = sanitize_file_part(path.stem)
    safe_stock = sanitize_stock_name(stock)
    report = build_report(f"{stock} {path.name}", path.name, results)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / f"company_{safe_stock}_{stem}.md").write_text(
        report, encoding="utf-8"
    )
    text_pages = [
        page
        for page in results
        if page.text and not is_short_passed_page(page.text, page.gate_status)
    ]
    text = clean_markdown(
        [page.text for page in text_pages], file_name=path.name
    )
    first = _first_line(text)
    if not first:
        return "", []
    suffix = ".md" if any(page.suffix == ".md" for page in text_pages) else ".txt"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    fields = {"stock": stock, "file": path.name}
    fields.update(front_matter_fields(path.name, text))
    body = (
        text
        if suffix == ".txt"
        else format_front_matter(fields, text)
    )
    (ocr_dir / f"{stem}{suffix}").write_text(body, encoding="utf-8")
    review_items = [
        {
            "page": page.page_number,
            "method": page.method,
            "reasons": page.review_reason,
        }
        for page in results
        if page.state == PAGE_MANUAL_REVIEW
    ]
    return first, review_items


def run_company_ocr(
    company_dir: Path,
    *,
    report_dir: Path,
    review_path: Path,
    page_workers: int = 4,
    quality: QualityGateConfig | None = None,
    fallback_local: FallbackConfig | None = None,
    fallback_llamaparse: LlamaParseConfig | None = None,
    fallback_google: FallbackConfig | None = None,
    fallback_cloud: FallbackConfig | None = None,
    force: bool = False,
    progress: object | None = None,
) -> CompanyOcrResult:
    """Extract text from company PDFs and images that have no OCR text yet.

    Text goes to data/screener/company/<Stock>/ocr/<name>.md (or .txt). Per-page
    reports go to report_dir. Unresolved pages go to review_path.
    When progress is given, it shows file and page progress.
    """
    context = _build_context(
        quality,
        fallback_local,
        fallback_llamaparse,
        fallback_google,
        fallback_cloud,
    )
    processed = failed = skipped = review_total = failed_calls = 0
    lines: list[str] = []
    pending: list[tuple[str, Path]] = []
    for stock, path in _iter_documents(company_dir):
        stem = sanitize_file_part(path.stem)
        ocr_dir = path.parent / "ocr"
        if not force and _existing_text(ocr_dir, stem) is not None:
            skipped += 1
            continue
        pending.append((stock, path))
    # Split every pending file first, so all company pages share one worker
    # pool. This pool is separate from the Telegram OCR pool.
    plans: list[tuple[str, Path, list[Path]]] = []
    split_failures: list[tuple[str, Path, str]] = []
    for stock, path in pending:
        try:
            if path.suffix.lower() == ".pdf":
                pages_dir = (
                    path.parent
                    / "ocr"
                    / "pages"
                    / sanitize_file_part(path.stem)
                )
                page_paths = split_pdf_to_pages(path, pages_dir)
            else:
                page_paths = [path]
        except Exception as exc:
            split_failures.append((stock, path, str(exc)))
            continue
        plans.append((stock, path, page_paths))
    total_pages = sum(len(page_paths) for _, _, page_paths in plans)
    if progress is not None:
        progress.start(len(pending), total_pages)  # type: ignore[attr-defined]
    workers = max(1, page_workers)
    pool = get_ocr_executor(workers, name="screener")
    # Presentation files skip Docling and use Google only. Give them enough
    # workers for all parallel Google calls, in a separate pool.
    google_pool = pool
    if context.google is not None:
        capacity = context.google.parallel_capacity
        if capacity > workers:
            google_pool = get_ocr_executor(capacity, name="screener-google")
    try:
        submitted: list[
            tuple[str, Path, list[Path], list[object]]
        ] = []
        for stock, path, page_paths in plans:
            file_context = replace(
                context,
                quality=gate_config_for_file(context.quality, path.name),
                presentation=detect_presentation(path.name),
            )
            file_pool = (
                google_pool
                if file_context.presentation and context.google is not None
                else pool
            )
            futures = [
                file_pool.submit(
                    process_page,
                    number,
                    page_path,
                    file_context,
                    len(page_paths),
                )
                for number, page_path in enumerate(page_paths, start=1)
            ]
            submitted.append((stock, path, page_paths, futures))
        for stock, path, reason in split_failures:
            label = f"{stock} {path.name}"
            failed += 1
            logger.error("company ocr: (%s) failed: %s", label, reason)
            lines.append(f"{label}: OCR failed: {reason}")
            if progress is not None:
                progress.file_finished(label)  # type: ignore[attr-defined]
        for stock, path, page_paths, futures in submitted:
            label = f"{stock} {path.name}"
            if progress is not None:
                progress.file_started(label)  # type: ignore[attr-defined]
            done_pages = 0
            results: list[PageResult] = []
            file_failed_calls = 0
            try:
                for future in futures:
                    results.append(future.result())  # type: ignore[arg-type]
                    done_pages += 1
                    if progress is not None:
                        progress.page_done()  # type: ignore[attr-defined]
                file_failed_calls = count_failed_calls(results)
                first, review_items = _finish_document(
                    stock, path, results, report_dir
                )
            except Exception as exc:  # Keep going when one file fails.
                failed += 1
                logger.error("company ocr: (%s) failed: %s", label, exc)
                lines.append(f"{label}: OCR failed: {exc}")
                continue
            finally:
                failed_calls += file_failed_calls
                if progress is not None:
                    progress.pages_done(  # type: ignore[attr-defined]
                        len(page_paths) - done_pages
                    )
                    failed_pages = sum(
                        1 for page in results if page.state != PAGE_PARSED
                    ) + (len(page_paths) - len(results))
                    progress.file_finished(  # type: ignore[attr-defined]
                        label,
                        failed_pages,
                        len(page_paths),
                        file_failed_calls,
                    )
            _write_review_items(
                review_path, stock, path.name, review_items
            )
            review_total += len(review_items)
            if not first:
                failed += 1
                logger.warning("company ocr: (%s) no text found", label)
                lines.append(f"{label}: OCR failed: no text found")
                continue
            processed += 1
            logger.info(
                "company ocr: (%s) done, %d manual review page(s), "
                "%d failed call(s)",
                label,
                len(review_items),
                file_failed_calls,
            )
            lines.append(f"{label}: {first}")
    finally:
        if progress is not None:
            progress.stop()  # type: ignore[attr-defined]
    return CompanyOcrResult(
        processed=processed,
        failed=failed,
        skipped=skipped,
        review=review_total,
        lines=tuple(lines),
        failed_calls=failed_calls,
    )
