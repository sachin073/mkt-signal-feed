import unittest
from unittest import mock

from PIL import Image

from signalfeed.clients.vision import VisionClient
from signalfeed.config import FallbackConfig, VisionModelConfig
from signalfeed.services.fallback import (
    GOOGLE_METHOD,
    LOCAL_METHOD,
    ParallelLimiter,
    RateLimiter,
    VisionFallback,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds


class RateLimiterTest(unittest.TestCase):
    def test_eleventh_call_waits_one_minute(self) -> None:
        clock = FakeClock()
        limiter = RateLimiter(
            10, period=60.0, clock=clock.clock, sleep=clock.sleep
        )
        for _ in range(10):
            limiter.wait()
        self.assertEqual(clock.sleeps, [])
        limiter.wait()
        self.assertEqual(len(clock.sleeps), 1)
        self.assertAlmostEqual(clock.sleeps[0], 60.0)

    def test_google_uses_rate_limiter_and_local_does_not(self) -> None:
        google = VisionFallback(
            GOOGLE_METHOD,
            FallbackConfig(
                enabled=True,
                base_url="https://example.test/v1",
                model="gemini-3.5-flash-lite",
                requests_per_minute=10,
                prompt="slide text",
            ),
        )
        local = VisionFallback(
            LOCAL_METHOD,
            FallbackConfig(
                enabled=True,
                base_url="http://127.0.0.1:11434/v1",
                model="local",
            ),
        )
        self.assertEqual(len(google._limiters), 1)
        self.assertEqual(local._limiters, [])

    def test_next_model_runs_when_first_model_limit_is_full(self) -> None:
        fallback = VisionFallback(
            GOOGLE_METHOD,
            FallbackConfig(
                enabled=True,
                base_url="https://example.test/v1",
                models=(
                    VisionModelConfig("test-gemma", 1),
                    VisionModelConfig("test-lite", 1),
                ),
                prompt="slide text",
            ),
        )
        calls: list[str] = []

        def fake_ask(
            client: VisionClient,
            prompt: str,
            image_bytes: bytes,
            mime_type: str = "image/jpeg",
        ) -> str:
            calls.append(client.model)
            return "slide text"

        image = Image.new("RGB", (4, 4))
        with mock.patch.object(VisionClient, "ask_with_image", new=fake_ask):
            first = fallback.extract(image)
            second = fallback.extract(image)
        self.assertEqual(first.text, "slide text")
        self.assertEqual(second.text, "slide text")
        self.assertEqual(calls, ["test-gemma", "test-lite"])

    def test_parallel_limiter_caps_calls_at_limit(self) -> None:
        limiter = ParallelLimiter(2)
        self.assertTrue(limiter.try_acquire())
        self.assertTrue(limiter.try_acquire())
        self.assertFalse(limiter.try_acquire())
        limiter.release()
        self.assertTrue(limiter.try_acquire())
        limiter.release()
        limiter.release()

    def test_google_parallel_capacity_sums_model_limits(self) -> None:
        fallback = VisionFallback(
            GOOGLE_METHOD,
            FallbackConfig(
                enabled=True,
                base_url="https://example.test/v1",
                models=(
                    VisionModelConfig("test-cap-gemma", 25, 10),
                    VisionModelConfig("test-cap-lite", 25, 10),
                ),
                prompt="slide text",
            ),
        )
        self.assertEqual(fallback.parallel_capacity, 20)


if __name__ == "__main__":
    unittest.main()
