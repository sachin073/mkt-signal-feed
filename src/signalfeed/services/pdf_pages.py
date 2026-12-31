"""Split PDF files into page PDFs and build a per-page status report."""

from __future__ import annotations

import threading
from dataclasses import dataclass
from pathlib import Path

_RENDER_LOCK = threading.Lock()

PAGE_PENDING = "PENDING"
PAGE_RETRY = "RETRY"
PAGE_PARSED = "PARSED"
PAGE_EMPTY = "EMPTY"
PAGE_FAILED = "FAILED"
PAGE_MANUAL_REVIEW = "MANUAL_REVIEW"


@dataclass(frozen=True, slots=True)
class PageStep:
    """One extraction attempt and its quality gate reply."""

    state: str
    method: str = ""
    chars: int = 0
    reason: str = ""
    gate_status: str = ""
    gate_rules: tuple[str, ...] = ()

    def gate_reply(self) -> str:
        if not self.gate_status:
            return "gate: -"
        if self.gate_status == "RETRY" and self.gate_rules:
            return f"gate: RETRY [{', '.join(self.gate_rules)}]"
        if self.gate_status == "OFF":
            return "gate: off"
        if self.gate_status == "UNAVAILABLE":
            return "gate: unavailable"
        return f"gate: {self.gate_status}"

    def detail(self) -> str:
        if self.state == PAGE_PARSED:
            return f"{self.chars} chars"
        if self.reason:
            return f"reason: {self.reason}"
        return self.state.lower()

    def label(self) -> str:
        state = self.state
        if state == PAGE_PARSED and self.gate_status == "RETRY":
            state = PAGE_RETRY
        return (
            f"{state} ({self.method or 'none'}, {self.detail()}; "
            f"{self.gate_reply()})"
        )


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
    steps: tuple[PageStep, ...] = ()
    review_reason: str = ""

    @property
    def gate_status(self) -> str:
        """Gate result of the last step, empty when no step ran."""
        return self.steps[-1].gate_status if self.steps else ""

    def report_line(self) -> str:
        if self.steps:
            chain = " -> ".join(step.label() for step in self.steps)
            line = f"page {self.page_number:03d}: {PAGE_PENDING} -> {chain}"
            if self.state == PAGE_MANUAL_REVIEW:
                line += f" -> {PAGE_MANUAL_REVIEW}"
            return line
        method = self.method or "none"
        if self.state == PAGE_PARSED:
            detail = f"{self.chars} chars"
        else:
            detail = f"reason: {self.reason or self.state.lower()}"
        return (
            f"page {self.page_number:03d}: "
            f"{PAGE_PENDING} -> {self.state} ({method}, {detail})"
        )


def count_pdf_pages(pdf_path: Path) -> int:
    """Return the number of pages in a PDF file."""
    import pypdfium2 as pdfium

    with _RENDER_LOCK:
        source = pdfium.PdfDocument(str(pdf_path))
        try:
            return len(source)
        finally:
            source.close()


def split_pdf_to_pages(pdf_path: Path, pages_dir: Path) -> list[Path]:
    """Write each PDF page as its own PDF file. Return paths in page order."""
    import pypdfium2 as pdfium

    pages_dir.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []
    with _RENDER_LOCK:
        source = pdfium.PdfDocument(str(pdf_path))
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


def count_failed_calls(pages: list[PageResult]) -> int:
    """Count fallback calls that failed with an error status (for example HTTP 503)."""
    return sum(
        1
        for page in pages
        for step in page.steps
        if step.state == PAGE_FAILED and step.method != "docling_standard"
    )


def build_report(label: str, file_name: str, pages: list[PageResult]) -> str:
    """Return a short report with one status line per page."""
    parsed = sum(1 for page in pages if page.state == PAGE_PARSED)
    empty = sum(1 for page in pages if page.state == PAGE_EMPTY)
    failed = sum(1 for page in pages if page.state == PAGE_FAILED)
    review = sum(1 for page in pages if page.state == PAGE_MANUAL_REVIEW)
    lines = [
        f"# OCR report: {label} ({file_name})",
        (
            f"pages: {len(pages)} | parsed: {parsed} | empty: {empty} | "
            f"failed: {failed} | manual_review: {review}"
        ),
        "",
    ]
    lines.extend(page.report_line() for page in pages)
    return "\n".join(lines) + "\n"
