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
from signalfeed.persistence.company_store import STATUS_DOWNLOADED
from signalfeed.services.digest import media_label, title_and_description

MAX_PREVIEW_CHARS = 240
MAX_NOTE_CHARS = 120
MAX_PREVIEW_ITEMS = 3
MAX_PREVIEW_ITEM_CHARS = 70


def _now() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _clock(when: datetime | None) -> str:
    if when is None:
        return ""
    return when.strftime("%H:%M:%S")


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


class Dashboard:
    """State for the four pipeline panels.

    All update methods are thread-safe. They are called from the poll and
    download scheduler threads. The dashboard also listens to Screener
    download progress events.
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
            "next": "",
            "latest": "",
        }
        self._download = {
            "status": "waiting",
            "time": "",
            "stocks": 0,
            "batches": 0,
            "found": 0,
            "downloaded": 0,
            "existing": 0,
            "failed": 0,
            "failed_categories": 0,
            "unresolved": 0,
            "current": "",
            "next": "",
            "tracked": False,
        }
        self._ocr = {
            "status": "waiting",
            "time": "",
            "processed": 0,
            "failed": 0,
            "skipped": 0,
            "review": 0,
            "failed_calls": 0,
            "telegram": "",
            "ignored": "",
            "ignored_titles": (),
        }
        self._digest = {
            "status": "waiting",
            "time": "",
            "posts": 0,
            "messages": 0,
            "chars": 0,
            "sources": "",
            "preview": (),
            "more": 0,
            "next": "",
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

    def telegram_next_run(self, when: datetime | None) -> None:
        with self._lock:
            self._telegram["next"] = _clock(when)

    def telegram_polled(
        self, fetched: int, saved: int, labels: tuple[str, ...] = ()
    ) -> None:
        status = "polled: new posts" if fetched else "polled: no new posts"
        with self._lock:
            self._telegram.update(
                status=status,
                time=_now(),
                fetched=fetched,
                saved=saved,
            )
            # Keep the last new post titles visible after later empty polls.
            if labels:
                self._telegram["latest"] = " | ".join(labels)

    # --- Download updates ---

    def download_next_run(self, when: datetime | None) -> None:
        with self._lock:
            self._download["next"] = _clock(when)

    def download_started(self) -> None:
        with self._lock:
            self._download.update(
                status="loading stock list",
                time=_now(),
                stocks=0,
                batches=0,
                found=0,
                downloaded=0,
                existing=0,
                failed=0,
                failed_categories=0,
                unresolved=0,
                current="",
                tracked=False,
            )

    def cycle_started(
        self, stocks: int, batches: int, unresolved: int
    ) -> None:
        with self._lock:
            self._download.update(
                status="running",
                time=_now(),
                stocks=stocks,
                batches=batches,
                unresolved=unresolved,
                found=0,
                downloaded=0,
                existing=0,
                failed=0,
                failed_categories=0,
                current="",
                tracked=True,
            )

    def company_started(self, stock: str) -> None:
        with self._lock:
            self._download.update(
                status=f"running: {_short(stock, MAX_NOTE_CHARS)}",
                time=_now(),
            )

    def files_found(self, stock: str, count: int) -> None:
        with self._lock:
            self._download["found"] += count
            self._download["time"] = _now()

    def file_started(self, stock: str, label: str) -> None:
        with self._lock:
            self._download["current"] = _short(
                f"{stock}: {label}", MAX_NOTE_CHARS
            )
            self._download["time"] = _now()

    def file_saved(self, stock: str, status: str) -> None:
        with self._lock:
            if status == STATUS_DOWNLOADED:
                self._download["downloaded"] += 1
            else:
                self._download["existing"] += 1
            self._download["time"] = _now()

    def file_failed(self, stock: str) -> None:
        with self._lock:
            self._download["failed"] += 1
            self._download["time"] = _now()

    def company_finished(self, stock: str) -> None:
        with self._lock:
            self._download["current"] = ""

    def download_done(self, result: object) -> None:
        downloaded = 0
        for company in getattr(result, "results", ()):
            for category in company.categories:
                downloaded += category.downloaded
        with self._lock:
            state = self._download
            stocks = getattr(result, "stocks", 0)
            found = state["found"] if state["tracked"] else 0
            if stocks == 0:
                status = "done: no stocks found"
            elif state["tracked"] and found == 0:
                status = "done: no files found"
            elif downloaded == 0:
                status = "done: no new files"
            else:
                status = "done"
            state.update(
                status=status,
                time=_now(),
                stocks=stocks,
                batches=getattr(result, "batches", 0),
                downloaded=downloaded,
                failed_categories=getattr(result, "failed_categories", 0),
                current="",
            )

    def download_failed(self, message: str) -> None:
        with self._lock:
            self._download.update(
                status=f"error: {_short(message, MAX_NOTE_CHARS)}",
                time=_now(),
                current="",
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
                failed_calls=getattr(result, "failed_calls", 0),
            )

    def telegram_ocr_finished(self, result: object) -> None:
        lines = [
            f"telegram OCR: processed {getattr(result, 'processed', 0)}, "
            f"failed {getattr(result, 'failed', 0)}, "
            f"review pages {getattr(result, 'review', 0)}, "
            f"error calls {getattr(result, 'failed_calls', 0)}"
        ]
        for line in getattr(result, "lines", ())[:MAX_PREVIEW_ITEMS]:
            lines.append(_short(str(line), MAX_PREVIEW_CHARS))
        with self._lock:
            self._ocr["telegram"] = "\n".join(lines)

    def ignored_updated(
        self,
        moved: int,
        flagged: int,
        total: int,
        sent: int = 0,
        details: tuple[str, ...] = (),
    ) -> None:
        with self._lock:
            self._ocr["ignored"] = (
                f"ignored: moved {moved}, flagged {flagged}, "
                f"total {total}, headers sent {sent}"
            )
            # Keep the last ignored post names visible after later polls.
            if details:
                self._ocr["ignored_titles"] = tuple(
                    _short(detail, MAX_PREVIEW_CHARS)
                    for detail in details[:MAX_PREVIEW_ITEMS]
                )

    # --- Digest and send updates ---

    def digest_status(self, status: str) -> None:
        with self._lock:
            self._digest["status"] = status
            self._digest["time"] = _now()

    def digest_next_run(self, when: datetime | None) -> None:
        with self._lock:
            self._digest["next"] = _clock(when)

    def digest_built(self, digest_messages: object) -> None:
        messages = list(digest_messages)  # type: ignore[arg-type]
        posts = [post for message in messages for post in message.posts]
        chars = sum(len(message.text) for message in messages)
        source_counts: dict[str, int] = {}
        for post in posts:
            source_counts[post.source] = source_counts.get(post.source, 0) + 1
        sources = ", ".join(
            f"{name} {count}" for name, count in source_counts.items()
        )
        preview: list[str] = []
        for index, post in enumerate(posts[:MAX_PREVIEW_ITEMS], start=1):
            title, _ = title_and_description(post)
            label = title or media_label(post) or post.channel
            preview.append(
                f"{index}. {_short(label, MAX_PREVIEW_ITEM_CHARS)}"
            )
        more = max(0, len(posts) - MAX_PREVIEW_ITEMS)
        with self._lock:
            self._digest.update(
                status="ready to send" if messages else "no new posts",
                time=_now(),
                posts=len(posts),
                messages=len(messages),
                chars=chars,
                sources=sources or "-",
                preview=tuple(preview),
                more=more,
            )

    def digest_failed(self, message: str) -> None:
        with self._lock:
            self._digest.update(
                status="error",
                time=_now(),
                posts=0,
                messages=0,
                chars=0,
                sources="-",
                preview=(f"error: {_short(message, MAX_PREVIEW_CHARS)}",),
                more=0,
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
            Text(
                f"time:   {state['time'] or '-'}   "
                f"next run: {state['next'] or '-'}"
            ),
            Text(
                f"found: {state['fetched']} posts   "
                f"saved new: {state['saved']}"
            ),
            Text(
                f"new: {_short(state['latest'], MAX_PREVIEW_CHARS) or '-'}",
                style="dim",
            ),
        )
        return Panel(body, title="Telegram", box=box.ROUNDED, border_style="cyan")

    def _download_panel(self) -> Panel:
        state = self._download
        body = Group(
            Text(f"status: {state['status']}", style="bold green"),
            Text(
                f"time:   {state['time'] or '-'}   "
                f"next run: {state['next'] or '-'}"
            ),
            Text(
                f"stocks: {state['stocks']}  batches: {state['batches']}  "
                f"unresolved: {state['unresolved']}"
            ),
            Text(
                f"found files: {state['found']}  "
                f"downloaded new: {state['downloaded']}"
            ),
            Text(
                f"already saved: {state['existing']}  "
                f"failed files: {state['failed']}"
            ),
            Text(f"failed categories: {state['failed_categories']}"),
            Text(f"now: {state['current'] or '-'}"),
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
                f"review pages {state['review']}   "
                f"error calls {state['failed_calls']}"
            ),
            self.progress.table(),
        ]
        for line in state["telegram"].splitlines():
            parts.append(Text(line))
        if state["ignored"]:
            parts.append(Text(state["ignored"], style="yellow"))
            for line in state["ignored_titles"]:
                parts.append(Text(f"  {line}", style="yellow"))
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
                f"time: {state['time'] or '-'}   "
                f"next run: {state['next'] or '-'}"
            ),
            Text(
                f"posts: {state['posts']}   messages: {state['messages']}   "
                f"chars: {state['chars']}"
            ),
            Text(f"sources: {state['sources']}"),
        ]
        for line in state["preview"]:
            style = "red" if line.startswith("error:") else "dim"
            parts.append(Text(line, style=style))
        if state["more"]:
            parts.append(Text(f"+{state['more']} more", style="dim"))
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
                Layout(name="top", size=9),
                Layout(name="ocr", ratio=1),
                Layout(name="bottom", size=11),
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
