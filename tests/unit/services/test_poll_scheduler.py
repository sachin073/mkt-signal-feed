import time
import unittest

from signalfeed.services.poll_scheduler import PollScheduler


class PollSchedulerTest(unittest.TestCase):
    def test_poll_runs_immediately_on_startup(self) -> None:
        calls: list[str] = []
        scheduler = PollScheduler(
            lambda: calls.append("poll"),
            interval_seconds=60,
            run_on_startup=True,
        )
        scheduler.start()
        deadline = time.monotonic() + 2.0
        while not calls and time.monotonic() < deadline:
            time.sleep(0.01)
        scheduler.stop(timeout=2)
        self.assertEqual(calls, ["poll"])


if __name__ == "__main__":
    unittest.main()
