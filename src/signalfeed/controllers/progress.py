"""Rich progress bars for OCR jobs shown inside the dashboard."""

from __future__ import annotations

import threading

from rich.console import Group
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.text import Text

MAX_LABEL_CHARS = 60


def _short(label: str) -> str:
    if len(label) <= MAX_LABEL_CHARS:
        return label
    return label[: MAX_LABEL_CHARS - 3].rstrip() + "..."


class OcrProgress:
    """Track file and page progress for one OCR job.

    The dashboard embeds this object as a renderable. The same methods are
    passed to company OCR as its progress callback.
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._progress = Progress(
            SpinnerColumn(),
            TextColumn("{task.description}"),
            BarColumn(bar_width=None),
            MofNCompleteColumn(),
            TimeElapsedColumn(),
        )
        self._files_task: int | None = None
        self._pages_task: int | None = None
        self._file_lines: list[Text] = []
        self.failed_calls = 0
        self.current_label = ""

    def start(self, total_files: int, total_pages: int) -> None:
        with self._lock:
            self._progress.tasks.clear()
            self._file_lines.clear()
            self.failed_calls = 0
            self.current_label = ""
            self._pages_task = self._progress.add_task(
                "pages", total=total_pages
            )
            self._files_task = self._progress.add_task(
                "files", total=total_files
            )

    def file_started(self, label: str) -> None:
        with self._lock:
            self.current_label = label
            if self._pages_task is not None:
                self._progress.update(
                    self._pages_task,
                    description=f"pages  {_short(label)}",
                )

    def page_done(self) -> None:
        self.pages_done(1)

    def pages_done(self, count: int) -> None:
        with self._lock:
            if self._pages_task is not None and count > 0:
                self._progress.advance(self._pages_task, count)

    def file_finished(
        self,
        label: str,
        failed_pages: int = 0,
        total_pages: int = 0,
        failed_calls: int = 0,
    ) -> None:
        """Record one finished file, failed pages and failed API calls."""
        with self._lock:
            self.failed_calls += failed_calls
            if total_pages > 0:
                line = (
                    f"{_short(label)}: "
                    f"failed {failed_pages}/{total_pages} pages, "
                    f"error calls {failed_calls}"
                )
            else:
                line = f"{_short(label)}: file failed"
            style = (
                "red"
                if failed_pages or failed_calls or total_pages <= 0
                else "dim"
            )
            self._file_lines.append(Text(line, style=style))
            if self._files_task is not None:
                self._progress.advance(self._files_task)

    def stop(self) -> None:
        """Keep the last bars visible until the next job starts."""

    def table(self) -> object:
        with self._lock:
            if not self._progress.tasks:
                return Text("no OCR job running yet", style="dim")
            tasks_table = self._progress.make_tasks_table(
                self._progress.tasks
            )
            total = Text(
                f"error calls: {self.failed_calls}",
                style="red" if self.failed_calls else "dim",
            )
            return Group(tasks_table, total, *self._file_lines)
