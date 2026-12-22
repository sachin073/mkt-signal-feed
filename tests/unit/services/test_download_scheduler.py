import threading
import time
import unittest

from signalfeed.services.download_scheduler import DownloadScheduler


class DownloadSchedulerTest(unittest.TestCase):
    def test_cycle_runs_immediately_on_startup(self) -> None:
        calls: list[str] = []
        scheduler = DownloadScheduler(
            lambda: calls.append("run"),
            interval_minutes=60,
            run_on_startup=True,
        )
        scheduler.start()
        deadline = time.monotonic() + 2.0
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)
        scheduler.stop(timeout=2)
        self.assertEqual(calls, ["run"])
        self.assertEqual(scheduler._interval_seconds, 3600.0)

    def test_second_cycle_is_skipped_while_first_is_running(self) -> None:
        started = threading.Event()
        release = threading.Event()
        calls: list[str] = []

        def slow_cycle() -> None:
            calls.append("run")
            started.set()
            release.wait(timeout=2)

        scheduler = DownloadScheduler(slow_cycle, run_on_startup=False)
        thread = threading.Thread(target=scheduler.run_cycle_once)
        thread.start()
        self.assertTrue(started.wait(timeout=2))
        ran_second = scheduler.run_cycle_once()
        release.set()
        thread.join(timeout=2)
        self.assertFalse(ran_second)
        self.assertEqual(calls, ["run"])


if __name__ == "__main__":
    unittest.main()
