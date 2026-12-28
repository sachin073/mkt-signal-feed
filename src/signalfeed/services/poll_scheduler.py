"""Repeat Telegram/X polling on a timer with no overlapping runs."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from datetime import datetime, timedelta

logger = logging.getLogger(__name__)


class PollScheduler:
    """Run one poll at startup and then every N seconds."""

    def __init__(
        self,
        run_poll: Callable[[], object],
        *,
        interval_seconds: int = 60,
        run_on_startup: bool = True,
        on_next_run: Callable[[datetime | None], None] | None = None,
    ) -> None:
        self._run_poll = run_poll
        self._interval_seconds = max(1.0, float(interval_seconds))
        self._run_on_startup = run_on_startup
        self._on_next_run = on_next_run
        self._stop_event = threading.Event()
        self._poll_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def poll_once(self) -> bool:
        if not self._poll_lock.acquire(blocking=False):
            logger.info("poll scheduler: previous poll is still running, skip")
            return False
        try:
            logger.info("poll scheduler: poll start")
            self._run_poll()
            logger.info("poll scheduler: poll complete")
            return True
        except Exception:
            logger.exception("poll scheduler: poll failed")
            return False
        finally:
            self._poll_lock.release()

    def _notify_next_run(self) -> None:
        if self._on_next_run is not None:
            self._on_next_run(
                datetime.now() + timedelta(seconds=self._interval_seconds)
            )

    def _loop(self) -> None:
        if self._run_on_startup:
            self.poll_once()
            if self._stop_event.is_set():
                return
        while not self._stop_event.is_set():
            self._notify_next_run()
            if self._stop_event.wait(self._interval_seconds):
                return
            self.poll_once()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._loop,
            name="telegram-poll-scheduler",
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
