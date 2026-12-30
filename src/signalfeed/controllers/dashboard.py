"""Rich live dashboard with one panel per pipeline stage."""

from __future__ import annotations

import threading
from datetime import datetime

from rich import box
from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.text import Text

from signalfeed.controllers.progress import OcrProgress

MAX_PREVIEW_CHARS = 240
MAX_NOTE_CHARS = 120


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def _preview(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return _short(" | ".join(lines[:3]), MAX_PREVIEW_CHARS)


class Dashboard:
    """State for the four pipeline panels.

    All update methods are thread-safe. They are called from the poll and
    download scheduler threads.
    """

    def __init__(
        self, pipeline: tuple[tuple[str, bool], ...] = ()
    ) -> None:
        self._console = Console()
        self._lock = threading.RLock()
        self._pipeline = pipeline
        self._live: Live | None = None
        self.progress = OcrProgress()
        self._telegram = {
            "status": "waiting",
            "time": "",
            "fetched": 0,
            "saved": 0,
        }
        self._download = {
            "status": "waiting",
            "time": "",
            "stocks": 0,
            "batches": 0,
            "downloaded": 0,
            "failed": 0,
        }
        self._ocr = {
            "status": "waiting",
            "time": "",
            "processed": 0,
            "failed": 0,
            "skipped": 0,
            "review": 0,
            "telegram": "",
            "ignored": "",
        }
        self._digest = {
            "status": "waiting",
            "time": "",
            "messages": 0,
            "chars": 0,
            "preview": "",
        }
        self._send = {
            "status": "waiting",
            "time": "",
            "items": 0,
            "messages": 0,
            "note": "",
        }

    # --- Telegram updates ---

    def telegram_status(self, status: str) -> None:
        with self._lock:
            self._telegram["status"] = status
            self._telegram["time"] = _now()

    def telegram_polled(self, fetched: int, saved: int) -> None:
        with self._lock:
            self._telegram.update(
                status="polled",
                time=_now(),
                fetched=fetched,
                saved=saved,
            )

    # --- Download updates ---

    def download_started(self) -> None:
        with self._lock:
            self._download.update(
                status="running",
                time=_now(),
                downloaded=0,
                failed=0,
            )

    def download_increment(self) -> None:
        with self._lock:
            self._download["downloaded"] += 1
            self._download["time"] = _now()

    def download_done(self, result: object) -> None:
        downloaded = 0
        for company in getattr(result, "results", ()):
            for category in company.categories:
                downloaded += category.downloaded
        with self._lock:
            self._download.update(
                status="done",
                time=_now(),
                stocks=getattr(result, "stocks", 0),
                batches=getattr(result, "batches", 0),
                downloaded=downloaded,
                failed=getattr(result, "failed_categories", 0),
            )

    def download_failed(self, message: str) -> None:
        with self._lock:
            self._download.update(
                status=f"error: {_short(message, MAX_NOTE_CHARS)}",
                time=_now(),
            )

    # --- OCR updates ---

    def ocr_status(self, status: str) -> None:
        with self._lock:
            self._ocr["status"] = status
            self._ocr["time"] = _now()

    def ocr_disabled(self) -> None:
        with self._lock:
            self._ocr.update(status="disabled in config", time=_now())

    def company_ocr_finished(self, result: object) -> None:
        with self._lock:
            self._ocr.update(
                status="done",
                time=_now(),
                processed=getattr(result, "processed", 0),
                failed=getattr(result, "failed", 0),
                skipped=getattr(result, "skipped", 0),
                review=getattr(result, "review", 0),
            )

    def telegram_ocr_finished(self, result: object) -> None:
        line = (
            f"telegram OCR: processed {getattr(result, 'processed', 0)}, "
            f"failed {getattr(result, 'failed', 0)}, "
            f"review pages {getattr(result, 'review', 0)}"
        )
        with self._lock:
            self._ocr["telegram"] = line

    def ignored_updated(
        self,
        moved: int,
        flagged: int,
        total: int,
        sent: int = 0,
    ) -> None:
        with self._lock:
            self._ocr["ignored"] = (
                f"ignored: moved {moved}, flagged {flagged}, "
                f"total {total}, headers sent {sent}"
            )

    # --- Digest and send updates ---

    def digest_status(self, status: str) -> None:
        with self._lock:
            self._digest["status"] = status
            self._digest["time"] = _now()

    def digest_built(self, messages: int, text: str) -> None:
        with self._lock:
            self._digest.update(
                status="built" if messages else "no new posts",
                time=_now(),
                messages=messages,
                chars=len(text),
                preview=_preview(text),
            )

    def digest_failed(self, message: str) -> None:
        with self._lock:
            self._digest.update(
                status="error", time=_now(), preview=_short(message, MAX_PREVIEW_CHARS)
            )

    def send_status(self, status: str) -> None:
        with self._lock:
            self._send["status"] = status
            self._send["time"] = _now()

    def send_finished(self, items: int, messages: int) -> None:
        with self._lock:
            self._send.update(
                status="sent" if items else "nothing new",
                time=_now(),
                items=items,
                messages=messages,
                note="",
            )

    def send_failed(self, message: str) -> None:
        with self._lock:
            self._send.update(
                status="error",
                time=_now(),
                note=_short(message, MAX_NOTE_CHARS),
            )

    # --- Rendering ---

    def _telegram_panel(self) -> Panel:
        state = self._telegram
        body = Group(
            Text(f"status: {state['status']}", style="bold cyan"),
            Text(f"time:   {state['time'] or '-'}"),
            Text(f"fetched: {state['fetched']}   saved new: {state['saved']}"),
        )
        return Panel(body, title="Telegram", box=box.ROUNDED, border_style="cyan")

    def _download_panel(self) -> Panel:
        state = self._download
        body = Group(
            Text(f"status: {state['status']}", style="bold green"),
            Text(f"time:   {state['time'] or '-'}"),
            Text(
                f"stocks: {state['stocks']}   batches: {state['batches']}\n"
                f"downloaded: {state['downloaded']}   failed: {state['failed']}"
            ),
        )
        return Panel(
            body, title="Screener download", box=box.ROUNDED, border_style="green"
        )

    def _pipeline_text(self) -> Text:
        text = Text("pipeline: ")
        for index, (name, enabled) in enumerate(self._pipeline):
            if index:
                text.append(" -> ", style="dim")
            if enabled:
                text.append(name, style="bold magenta")
            else:
                text.append(f"{name} (off)", style="dim")
        if not self._pipeline:
            text.append("-", style="dim")
        return text

    def _ocr_panel(self) -> Panel:
        state = self._ocr
        parts: list[object] = [
            Text(f"status: {state['status']}   time: {state['time'] or '-'}"),
            self._pipeline_text(),
            Text(
                f"company: processed {state['processed']}   "
                f"failed {state['failed']}   skipped {state['skipped']}   "
                f"review pages {state['review']}"
            ),
            self.progress.table(),
        ]
        if state["telegram"]:
            parts.append(Text(state["telegram"]))
        if state["ignored"]:
            parts.append(Text(state["ignored"], style="yellow"))
        return Panel(
            Group(*parts),
            title="OCR pipeline",
            box=box.ROUNDED,
            border_style="magenta",
        )

    def _digest_panel(self) -> Panel:
        state = self._digest
        parts: list[object] = [
            Text(f"status: {state['status']}", style="bold yellow"),
            Text(
                f"time: {state['time'] or '-'}   messages: {state['messages']}   "
                f"chars: {state['chars']}"
            ),
        ]
        if state["preview"]:
            parts.append(Text(state["preview"], style="dim"))
        return Panel(
            Group(*parts),
            title="Digest report",
            box=box.ROUNDED,
            border_style="yellow",
        )

    def _send_panel(self) -> Panel:
        state = self._send
        parts: list[object] = [
            Text(f"status: {state['status']}", style="bold blue"),
            Text(
                f"time: {state['time'] or '-'}   items: {state['items']}   "
                f"messages: {state['messages']}"
            ),
        ]
        if state["note"]:
            parts.append(Text(state["note"], style="red"))
        return Panel(
            Group(*parts),
            title="Send digest",
            box=box.ROUNDED,
            border_style="blue",
        )

    def render(self) -> Layout:
        with self._lock:
            layout = Layout()
            layout.split_column(
                Layout(name="header", size=1),
                Layout(name="top", size=6),
                Layout(name="ocr", ratio=1),
                Layout(name="bottom", size=7),
            )
            layout["header"].update(
                Text(
                    " mkt-signal-feed   press Ctrl+C to stop",
                    style="bold white on grey11",
                )
            )
            layout["top"].split_row(
                Layout(self._telegram_panel(), name="telegram"),
                Layout(self._download_panel(), name="download"),
            )
            layout["ocr"].update(self._ocr_panel())
            layout["bottom"].split_row(
                Layout(self._digest_panel(), name="digest"),
                Layout(self._send_panel(), name="send"),
            )
            return layout

    def start(self) -> None:
        if not self._console.is_terminal:
            return
        self._live = Live(
            "",
            get_renderable=self.render,
            console=self._console,
            refresh_per_second=4,
        )
        self._live.start()

    def stop(self) -> None:
        if self._live is not None:
            self._live.stop()
            self._live = None

    def print_once(self) -> None:
        self._console.print(self.render())
