"""Repeat stock downloads on a timer with no overlapping cycles."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)

_SINGLETON_LOCK = threading.Lock()
_ACTIVE_SCHEDULER: DownloadScheduler | None = None


class DownloadScheduler:
    """Run one download cycle at startup and then every N minutes."""

    def __init__(
        self,
        run_cycle: Callable[[], object],
        *,
        interval_minutes: int = 60,
        run_on_startup: bool = True,
        on_next_run: Callable[[datetime | None], None] | None = None,
    ) -> None:
        self._run_cycle = run_cycle
        self._interval_seconds = max(1.0, float(interval_minutes) * 60.0)
        self._run_on_startup = run_on_startup
        self._on_next_run = on_next_run
        self._stop_event = threading.Event()
        self._cycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def run_cycle_once(self) -> bool:
        """Run one cycle unless the previous cycle is still running."""
        if not self._cycle_lock.acquire(blocking=False):
            logger.info(
                "download scheduler: previous cycle is still running, skip"
            )
            return False
        try:
            logger.info("download scheduler: cycle start")
            self._run_cycle()
            logger.info("download scheduler: cycle complete")
            return True
        except Exception:
            logger.exception("download scheduler: cycle failed")
            return False
        finally:
            self._cycle_lock.release()

    def _notify_next_run(self) -> None:
        if self._on_next_run is not None:
            self._on_next_run(
                datetime.now() + timedelta(seconds=self._interval_seconds)
            )

    def _loop(self) -> None:
        if self._run_on_startup:
            self.run_cycle_once()
            if self._stop_event.is_set():
                return
        while not self._stop_event.is_set():
            self._notify_next_run()
            if self._stop_event.wait(self._interval_seconds):
                return
            self.run_cycle_once()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="stock-download-scheduler",
            daemon=True,
        )
        self._thread.start()

    def request_stop(self) -> None:
        self._stop_event.set()

    def stop(self, timeout: float | None = None) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None


def start_download_scheduler(
    run_cycle: Callable[[], object],
    *,
    interval_minutes: int = 60,
    run_on_startup: bool = True,
    on_next_run: Callable[[datetime | None], None] | None = None,
) -> DownloadScheduler:
    """Start one shared scheduler. A second call reuses the running one."""
    global _ACTIVE_SCHEDULER
    with _SINGLETON_LOCK:
        if _ACTIVE_SCHEDULER is not None and _ACTIVE_SCHEDULER.is_running:
            return _ACTIVE_SCHEDULER
        scheduler = DownloadScheduler(
            run_cycle,
            interval_minutes=interval_minutes,
            run_on_startup=run_on_startup,
            on_next_run=on_next_run,
        )
        scheduler.start()
        _ACTIVE_SCHEDULER = scheduler
        return scheduler
