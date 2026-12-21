"""Split PDF files into page PDFs and build a per-page status report."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

PAGE_PENDING = "PENDING"
PAGE_PARSED = "PARSED"
PAGE_EMPTY = "EMPTY"
PAGE_FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class PageResult:
    page_number: int
    path: Path
    state: str = PAGE_PENDING
    method: str = ""
    chars: int = 0
    reason: str = ""
    text: str = ""
    suffix: str = ""

    def report_line(self) -> str:
        method = self.method or "none"
        if self.state == PAGE_PARSED:
            detail = f"{self.chars} chars"
        else:
            detail = f"reason: {self.reason or self.state.lower()}"
        return (
            f"page {self.page_number:03d}: "
            f"{PAGE_PENDING} -> {self.state} ({method}, {detail})"
        )


def split_pdf_to_pages(pdf_path: Path, pages_dir: Path) -> list[Path]:
    """Write each PDF page as its own PDF file. Return paths in page order."""
    import pypdfium2 as pdfium

    pages_dir.mkdir(parents=True, exist_ok=True)
    source = pdfium.PdfDocument(str(pdf_path))
    paths: list[Path] = []
    try:
        for index in range(len(source)):
            page_path = pages_dir / f"page_{index + 1:03d}.pdf"
            page_pdf = pdfium.PdfDocument.new()
            try:
                page_pdf.import_pages(source, pages=[index])
                page_pdf.save(str(page_path))
            finally:
                page_pdf.close()
            paths.append(page_path)
    finally:
        source.close()
    return paths


def build_report(label: str, file_name: str, pages: list[PageResult]) -> str:
    """Return a short report with one status line per page."""
    parsed = sum(1 for page in pages if page.state == PAGE_PARSED)
    empty = sum(1 for page in pages if page.state == PAGE_EMPTY)
    failed = sum(1 for page in pages if page.state == PAGE_FAILED)
    lines = [
        f"# OCR report: {label} ({file_name})",
        f"pages: {len(pages)} | parsed: {parsed} | empty: {empty} | failed: {failed}",
        "",
    ]
    lines.extend(page.report_line() for page in pages)
    return "\n".join(lines) + "\n"
