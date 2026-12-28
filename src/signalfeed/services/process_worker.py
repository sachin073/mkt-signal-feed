"""Run the OCR, digest and send step off the poll thread, one run at a time."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable

logger = logging.getLogger(__name__)


class ProcessWorker:
    """Run one process cycle when new work arrives, without blocking polls.

    The poll loop calls trigger() after it saves new posts. The worker runs
    the cycle in its own thread, so a slow OCR step does not delay the next
    poll. If a cycle is still running, the request stays pending and one
    more cycle runs after it ends.
    """

    def __init__(self, run_cycle: Callable[[bool], None]) -> None:
        self._run_cycle = run_cycle
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._fresh = False
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def trigger(self, fresh: bool = False) -> None:
        with self._lock:
            if fresh:
                self._fresh = True
        self._wake.set()

    def start(self) -> None:
        if self.is_running:
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="signalfeed-process", daemon=True
        )
        self._thread.start()

    def _loop(self) -> None:
        while not self._stop.is_set():
            if not self._wake.wait(0.5):
                continue
            self._wake.clear()
            with self._lock:
                fresh = self._fresh
                self._fresh = False
            if self._stop.is_set():
                return
            try:
                self._run_cycle(fresh)
            except Exception:
                logger.exception("process worker: cycle failed")

    def request_stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def stop(self, timeout: float | None = None) -> None:
        self.request_stop()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=timeout)
        self._thread = None
