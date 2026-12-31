"""Fallbacks for weak pages: local VLM, Google, LlamaParse, cloud VLM."""

from __future__ import annotations

import io
import json
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from signalfeed.clients.llamaparse import LlamaParseClient, LlamaParseError
from signalfeed.clients.vision import VisionApiError, VisionClient
from signalfeed.config import (
    ConfigError,
    FallbackConfig,
    LlamaParseConfig,
    VisionModelConfig,
)
from signalfeed.guardrail import SecretLeakError, prepare_llm_text

LOCAL_METHOD = "local_vlm"
LLAMA_PARSE_METHOD = "llama_parse"
GOOGLE_METHOD = "google_vlm"
CLOUD_METHOD = "cloud_vlm"
MAX_CONTEXT_CHARS = 6000
def _clean_google_text(content: str) -> str:
    """Remove thinking blocks and trailing meta from a Google VLM reply."""
    text = content or ""
    # Drop <think>...</think> blocks (Gemma 4 reasoning output).
    text = re.sub(r"<thought>.*?</thought>", "", text, flags=re.DOTALL | re.IGNORECASE)
    # Drop an unclosed thinking block at the start.
    text = re.sub(r"^\s*<thought>.*", "", text, flags=re.DOTALL | re.IGNORECASE)
    # Cut trailing meta sections the model sometimes adds.
    for marker in ("Constraint Checklist", "Confidence Score", "Constraint checklist"):
        index = text.find(marker)
        if index >= 0:
            text = text[:index]
    return text.strip()


class RateLimiter:
    """Allow at most max_calls in any period (seconds). Callers wait."""

    def __init__(
        self,
        max_calls: int,
        period: float = 60.0,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._max_calls = max(1, max_calls)
        self._period = period
        self._clock = clock
        self._sleep = sleep
        self._times: deque[float] = deque()
        self._lock = threading.Lock()

    def _prune(self, now: float) -> None:
        cutoff = now - self._period
        while self._times and self._times[0] <= cutoff:
            self._times.popleft()

    def try_acquire(self) -> bool:
        """Take a free call slot now. Return False when the limit is full."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            if len(self._times) < self._max_calls:
                self._times.append(now)
                return True
            return False

    def wait_seconds(self) -> float:
        """Seconds until the next free slot. Zero when a slot is free now."""
        with self._lock:
            now = self._clock()
            self._prune(now)
            if len(self._times) < self._max_calls:
                return 0.0
            return max(0.0, self._times[0] + self._period - now)

    def wait(self) -> None:
        """Reserve one call slot. Sleep until a slot is free."""
        while not self.try_acquire():
            delay = self.wait_seconds()
            if delay > 0:
                self._sleep(delay)


_MODEL_LIMITERS: dict[tuple[str, int], RateLimiter] = {}
_MODEL_LIMITERS_LOCK = threading.Lock()


def model_rate_limiter(model: str, requests_per_minute: int) -> RateLimiter:
    """Return one shared limiter per model and limit in this process."""
    key = (model, requests_per_minute)
    with _MODEL_LIMITERS_LOCK:
        limiter = _MODEL_LIMITERS.get(key)
        if limiter is None:
            limiter = RateLimiter(requests_per_minute, period=60.0)
            _MODEL_LIMITERS[key] = limiter
        return limiter


_SLOT_CONDITION = threading.Condition()
_MODEL_PARALLEL_LIMITERS: dict[tuple[str, int], "ParallelLimiter"] = {}
_MODEL_PARALLEL_LOCK = threading.Lock()


class ParallelLimiter:
    """Allow at most max_calls model calls at the same time."""

    def __init__(self, max_calls: int) -> None:
        self.max_calls = max(1, max_calls)
        self._in_use = 0

    def has_free(self) -> bool:
        with _SLOT_CONDITION:
            return self._in_use < self.max_calls

    def try_acquire(self) -> bool:
        with _SLOT_CONDITION:
            if self._in_use >= self.max_calls:
                return False
            self._in_use += 1
            return True

    def release(self) -> None:
        with _SLOT_CONDITION:
            if self._in_use > 0:
                self._in_use -= 1
            _SLOT_CONDITION.notify_all()


def model_parallel_limiter(model: str, parallel_requests: int) -> ParallelLimiter:
    """Return one shared parallel-call limiter per model and limit."""
    key = (model, parallel_requests)
    with _MODEL_PARALLEL_LOCK:
        limiter = _MODEL_PARALLEL_LIMITERS.get(key)
        if limiter is None:
            limiter = ParallelLimiter(parallel_requests)
            _MODEL_PARALLEL_LIMITERS[key] = limiter
        return limiter


@dataclass(frozen=True, slots=True)
class FallbackResult:
    method: str
    text: str = ""
    raw: str = ""
    parse_ok: bool = True
    error: str = ""


def _image_to_jpeg(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="JPEG", quality=90)
    return buffer.getvalue()


def _extract_json_text(content: str) -> str | None:
    fence = re.search(r"```(?:json)?\s*(.*?)```", content, re.S | re.I)
    candidate = fence.group(1).strip() if fence else content.strip()
    starts = [
        index
        for index in (candidate.find("{"), candidate.find("["))
        if index != -1
    ]
    if not starts:
        return None
    start = min(starts)
    end = max(candidate.rfind("}"), candidate.rfind("]"))
    if end <= start:
        return None
    return candidate[start : end + 1]


def _flatten(value: object, prefix: str = "") -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        lines: list[str] = []
        for key, item in value.items():
            lines.extend(_flatten(item, str(key)))
        return lines
    if isinstance(value, list):
        lines = []
        for item in value:
            lines.extend(_flatten(item, prefix))
        return lines
    return [f"{prefix}: {value}" if prefix else str(value)]


def parse_vision_content(content: str) -> tuple[str, bool]:
    """Turn model output into text. Keep raw text when JSON is malformed."""
    raw = content.strip()
    if not raw:
        return "", True
    json_text = _extract_json_text(raw)
    if json_text is not None:
        try:
            data = json.loads(json_text)
        except (ValueError, TypeError):
            data = None
        if data is not None:
            flat = "\n".join(_flatten(data))
            block = "```json\n" + json.dumps(
                data, ensure_ascii=False, indent=2
            ) + "\n```"
            return (f"{flat}\n\n{block}" if flat else block), True
    return raw, False


class VisionFallback:
    """One fallback level: asks vision models about the page image.

    If the config has a model rotation, models run in order. The next model
    is tried when a call fails or returns no text.
    """

    def __init__(self, method: str, config: FallbackConfig) -> None:
        self.method = method
        self._config = config
        self.max_attempts = max(1, config.max_attempts)
        self.error_wait_seconds = max(0, config.error_wait_seconds)
        models = config.models or ((config.model,) if config.model else ())
        self._clients: list[
            tuple[VisionClient, RateLimiter | None, ParallelLimiter | None]
        ] = []
        for item in models:
            parallel_requests = 0
            if isinstance(item, VisionModelConfig):
                name = item.name
                requests_per_minute = item.requests_per_minute
                parallel_requests = item.parallel_requests
            else:
                name = str(item)
                requests_per_minute = config.requests_per_minute
            limiter = (
                model_rate_limiter(name, requests_per_minute)
                if method == GOOGLE_METHOD and requests_per_minute > 0
                else None
            )
            parallel = (
                model_parallel_limiter(name, parallel_requests)
                if parallel_requests > 0
                else None
            )
            client = VisionClient(
                base_url=config.base_url,
                model=name,
                api_key=config.api_key,
                timeout_seconds=config.timeout_seconds,
                max_output_tokens=config.max_output_tokens,
                reasoning_effort="none" if method == GOOGLE_METHOD else None,
            )
            self._clients.append((client, limiter, parallel))

    @property
    def _limiters(self) -> list[RateLimiter]:
        return [limiter for _, limiter, _ in self._clients if limiter is not None]

    @property
    def parallel_capacity(self) -> int:
        """Total calls that can run at the same time across all models."""
        return sum(
            parallel.max_calls
            for _, _, parallel in self._clients
            if parallel is not None
        )

    def extract(
        self,
        image: Image.Image,
        existing_text: str = "",
        page_path: Path | None = None,
    ) -> FallbackResult:
        google = self.method == GOOGLE_METHOD
        prompt = self._config.prompt
        if not prompt:
            raise ConfigError(
                f"ocr.{self.method} prompt is empty. Set it in config.toml."
            )
        if existing_text.strip() and not google:
            try:
                safe_text = prepare_llm_text(
                    existing_text,
                    secret_values=(self._config.api_key,),
                )
            except SecretLeakError:
                return FallbackResult(
                    self.method, error="blocked: text contains a secret"
                )
            prompt += (
                "\n\nDocling extracted text for reference:\n"
                + safe_text[:MAX_CONTEXT_CHARS]
            )
        image_bytes = _image_to_jpeg(image)
        last_error = "no model configured"
        while True:
            attempted = False
            for client, limiter, parallel in self._clients:
                if parallel is not None and not parallel.try_acquire():
                    continue
                if limiter is not None and not limiter.try_acquire():
                    if parallel is not None:
                        parallel.release()
                    continue
                attempted = True
                try:
                    content = client.ask_with_image(
                        prompt, image_bytes, mime_type="image/jpeg"
                    )
                except VisionApiError as exc:
                    last_error = str(exc)
                    continue
                finally:
                    if parallel is not None:
                        parallel.release()
                if google:
                    text, parse_ok = _clean_google_text(content), True
                else:
                    text, parse_ok = parse_vision_content(content)
                if not text:
                    last_error = "model returned no text"
                    continue
                return FallbackResult(
                    self.method,
                    text=text,
                    raw=content,
                    parse_ok=parse_ok,
                    error="" if parse_ok else "model JSON could not be parsed",
                )
            if attempted or not self._clients:
                return FallbackResult(self.method, error=last_error)
            # Every model is at its per-minute limit or parallel limit.
            # Wait for the first free rate slot or a running call to end.
            with _SLOT_CONDITION:
                waits = [
                    limiter.wait_seconds()
                    for _, limiter, parallel in self._clients
                    if limiter is not None
                    and (parallel is None or parallel.has_free())
                ]
                timeout = min(waits) if waits else None
                if timeout is not None and timeout <= 0:
                    continue
                _SLOT_CONDITION.wait(timeout)


class LlamaParseFallback:
    """Fallback level: sends the page file to LlamaParse and returns Markdown."""

    def __init__(self, config: LlamaParseConfig) -> None:
        self.method = LLAMA_PARSE_METHOD
        self._client = LlamaParseClient(
            base_url=config.base_url,
            api_key=config.api_key,
            tier=config.tier,
            timeout_seconds=config.timeout_seconds,
            max_wait_seconds=config.max_wait_seconds,
        )

    def extract(
        self,
        image: Image.Image,
        existing_text: str = "",
        page_path: Path | None = None,
    ) -> FallbackResult:
        if page_path is None or not page_path.is_file():
            return FallbackResult(self.method, error="page file not found")
        try:
            text = self._client.parse_file(page_path)
        except LlamaParseError as exc:
            return FallbackResult(self.method, error=str(exc))
        return FallbackResult(self.method, text=text, raw=text)
