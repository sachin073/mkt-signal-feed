"""Fallbacks for weak pages: local VLM, LlamaParse, cloud VLM."""

from __future__ import annotations

import io
import json
import re
from dataclasses import dataclass
from pathlib import Path

from PIL import Image

from signalfeed.clients.llamaparse import LlamaParseClient, LlamaParseError
from signalfeed.clients.vision import VisionApiError, VisionClient
from signalfeed.config import FallbackConfig, LlamaParseConfig
from signalfeed.guardrail import SecretLeakError, prepare_llm_text

LOCAL_METHOD = "local_vlm"
LLAMA_PARSE_METHOD = "llama_parse"
CLOUD_METHOD = "cloud_vlm"
MAX_CONTEXT_CHARS = 6000
FALLBACK_PROMPT = """You are extracting financial information from a presentation slide.

Identify all financial values, labels, categories, geographical regions, charts and relationships.

Return valid structured JSON with these keys:
- "text_and_labels": text and labels on the page
- "chart_values": values read from charts
- "geographical_regions": region names and their displayed values
- "region_to_value": associations between each region and its value
- "units_and_periods": units, currencies, percentages and reporting periods
- "uncertainties": values that are uncertain or unreadable

Do not invent missing financial values.
If a value cannot be read, return null.
Preserve units, currencies, percentages and reporting periods.
For maps, explicitly associate each geographical region with its displayed value.
Distinguish directly visible information from inferred information."""


@dataclass(frozen=True, slots=True)
class FallbackResult:
    method: str
    text: str = ""
    raw: str = ""
    parse_ok: bool = True
    error: str = ""


def _image_to_png(image: Image.Image) -> bytes:
    buffer = io.BytesIO()
    image.convert("RGB").save(buffer, format="PNG")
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
    """One fallback level: asks a vision model about the page image."""

    def __init__(self, method: str, config: FallbackConfig) -> None:
        self.method = method
        self._config = config
        self._client = VisionClient(
            base_url=config.base_url,
            model=config.model,
            api_key=config.api_key,
            timeout_seconds=config.timeout_seconds,
            max_output_tokens=config.max_output_tokens,
        )

    def extract(
        self,
        image: Image.Image,
        existing_text: str = "",
        page_path: Path | None = None,
    ) -> FallbackResult:
        prompt = FALLBACK_PROMPT
        if existing_text.strip():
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
        try:
            content = self._client.ask_with_image(
                prompt, _image_to_png(image)
            )
        except VisionApiError as exc:
            return FallbackResult(self.method, error=str(exc))
        text, parse_ok = parse_vision_content(content)
        return FallbackResult(
            self.method,
            text=text,
            raw=content,
            parse_ok=parse_ok,
            error="" if parse_ok else "model JSON could not be parsed",
        )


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
