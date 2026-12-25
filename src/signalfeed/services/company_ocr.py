"""OCR company documents downloaded from Screener under data/screener/company."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.config import FallbackConfig, QualityGateConfig
from signalfeed.persistence.company_store import sanitize_file_part, sanitize_stock_name
from signalfeed.services.fallback import (
    CLOUD_METHOD,
    GOOGLE_METHOD,
    LOCAL_METHOD,
    VisionFallback,
)
from signalfeed.services.ocr import (
    MAX_PRINTED_CHARS,
    PageContext,
    process_pages,
)
from signalfeed.services.pdf_pages import (
    PAGE_MANUAL_REVIEW,
    build_report,
    count_pdf_pages,
    split_pdf_to_pages,
)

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
    fallback_google: FallbackConfig | None,
    fallback_cloud: FallbackConfig | None,
) -> PageContext:
    quality = quality or QualityGateConfig()
    local = (
        VisionFallback(LOCAL_METHOD, fallback_local)
        if fallback_local and fallback_local.enabled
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
    return PageContext(quality=quality, local=local, google=google, cloud=cloud)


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


def _document_page_count(path: Path) -> int:
    if path.suffix.lower() != ".pdf":
        return 1
    return count_pdf_pages(path)


def _ocr_document(
    stock: str,
    path: Path,
    context: PageContext,
    page_workers: int,
    report_dir: Path,
    review_path: Path,
    on_page_done: Callable[[], None] | None = None,
) -> tuple[str, list[dict[str, object]]]:
    stock_dir = path.parent
    ocr_dir = stock_dir / "ocr"
    stem = sanitize_file_part(path.stem)
    safe_stock = sanitize_stock_name(stock)
    if path.suffix.lower() == ".pdf":
        pages_dir = ocr_dir / "pages" / stem
        page_paths = split_pdf_to_pages(path, pages_dir)
    else:
        page_paths = [path]
    results = process_pages(
        page_paths, page_workers, context, on_page_done=on_page_done
    )
    report = build_report(f"{stock} {path.name}", path.name, results)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / f"company_{safe_stock}_{stem}.md").write_text(
        report, encoding="utf-8"
    )
    text_pages = [page for page in results if page.text]
    raw_text = "\n\n".join(page.text for page in text_pages)
    first = _first_line(raw_text)
    if not first:
        return "", []
    suffix = ".md" if any(page.suffix == ".md" for page in text_pages) else ".txt"
    ocr_dir.mkdir(parents=True, exist_ok=True)
    header = (
        "---\n"
        f'stock: "{stock}"\n'
        f'file: "{path.name}"\n'
        "---\n"
    )
    body = raw_text if suffix == ".txt" else header + raw_text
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
    page_workers: int = 2,
    quality: QualityGateConfig | None = None,
    fallback_local: FallbackConfig | None = None,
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
        quality, fallback_local, fallback_google, fallback_cloud
    )
    processed = failed = skipped = review_total = 0
    lines: list[str] = []
    pending: list[tuple[str, Path]] = []
    for stock, path in _iter_documents(company_dir):
        stem = sanitize_file_part(path.stem)
        ocr_dir = path.parent / "ocr"
        if not force and _existing_text(ocr_dir, stem) is not None:
            skipped += 1
            continue
        pending.append((stock, path))
    page_counts: list[int] = []
    for stock, path in pending:
        try:
            page_counts.append(max(1, _document_page_count(path)))
        except Exception:
            page_counts.append(1)
    total_pages = sum(page_counts)
    if progress is not None:
        progress.start(len(pending), total_pages)  # type: ignore[attr-defined]
    try:
        for (stock, path), total_file_pages in zip(pending, page_counts):
            label = f"{stock} {path.name}"
            if progress is not None:
                progress.file_started(label)  # type: ignore[attr-defined]
            done_pages = 0

            def on_page_done() -> None:
                nonlocal done_pages
                done_pages += 1
                if progress is not None:
                    progress.page_done()  # type: ignore[attr-defined]

            try:
                first, review_items = _ocr_document(
                    stock,
                    path,
                    context,
                    page_workers,
                    report_dir,
                    review_path,
                    on_page_done=on_page_done,
                )
            except Exception as exc:  # Keep going when one file fails.
                failed += 1
                logger.error("company ocr: (%s) failed: %s", label, exc)
                lines.append(f"{label}: OCR failed: {exc}")
                continue
            finally:
                if progress is not None:
                    progress.pages_done(  # type: ignore[attr-defined]
                        total_file_pages - done_pages
                    )
                    progress.file_done()  # type: ignore[attr-defined]
            _write_review_items(review_path, stock, path.name, review_items)
            review_total += len(review_items)
            if not first:
                failed += 1
                logger.warning("company ocr: (%s) no text found", label)
                lines.append(f"{label}: OCR failed: no text found")
                continue
            processed += 1
            logger.info(
                "company ocr: (%s) done, %d manual review page(s)",
                label,
                len(review_items),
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
    )
