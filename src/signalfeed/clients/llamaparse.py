"""Small LlamaParse REST client (stdlib HTTP only).

Uploads one page file, waits for the parse job, and returns Markdown.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

PARSE_VERSION = "latest"
DEFAULT_TIER = "cost_effective"
ALLOWED_TIERS = {"cost_effective", "agentic", "agentic_plus"}
MIME_TYPES = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".bmp": "image/bmp",
    ".tif": "image/tiff",
    ".tiff": "image/tiff",
}
TERMINAL_FAILED = {"FAILED", "CANCELLED"}


class LlamaParseError(RuntimeError):
    """Raised when a LlamaParse call fails."""


def _safe_tier(tier: str) -> str:
    """Use cost_effective unless the caller asks for an allowed tier."""
    chosen = tier.strip().lower()
    return chosen if chosen in ALLOWED_TIERS else DEFAULT_TIER


def _configuration(tier: str) -> dict[str, object]:
    """Build the v2 parse configuration. "fast" is never sent."""
    return {"tier": _safe_tier(tier), "version": PARSE_VERSION}


def _multipart_body(
    file_path: Path, configuration: dict[str, object]
) -> tuple[bytes, str]:
    boundary = f"----signalfeed{uuid.uuid4().hex}"
    mime_type = MIME_TYPES.get(file_path.suffix.lower(), "application/octet-stream")
    parts: list[bytes] = []
    config_json = json.dumps(configuration)
    parts.append(
        (
            f"--{boundary}\r\n"
            'Content-Disposition: form-data; name="configuration"\r\n'
            "\r\n"
            f"{config_json}\r\n"
        ).encode("utf-8")
    )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
            f"Content-Type: {mime_type}\r\n"
            "\r\n"
        ).encode("utf-8")
    )
    parts.append(file_path.read_bytes())
    parts.append(f"\r\n--{boundary}--\r\n".encode("utf-8"))
    return b"".join(parts), boundary


class LlamaParseClient:
    """Upload one page file to LlamaParse and read its Markdown result."""

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        tier: str = DEFAULT_TIER,
        timeout_seconds: int = 120,
        max_wait_seconds: int = 300,
        poll_interval_seconds: float = 2.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.tier = _safe_tier(tier)
        self.timeout_seconds = timeout_seconds
        self.max_wait_seconds = max_wait_seconds
        self.poll_interval_seconds = poll_interval_seconds

    def parse_file(self, file_path: Path) -> str:
        job_id = self._upload(file_path)
        return self._wait_markdown(job_id)

    def _request(
        self,
        method: str,
        path: str,
        *,
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> dict[str, object]:
        all_headers = {"Authorization": f"Bearer {self._api_key}"}
        if headers:
            all_headers.update(headers)
        request = urllib.request.Request(
            f"{self.base_url}{path}",
            data=data,
            headers=all_headers,
            method=method,
        )
        try:
            with urllib.request.urlopen(
                request, timeout=self.timeout_seconds
            ) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raise LlamaParseError(
                f"LlamaParse returned HTTP {exc.code}"
            ) from exc
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as exc:
            raise LlamaParseError(
                f"LlamaParse request failed: {type(exc).__name__}"
            ) from exc
        if not isinstance(body, dict):
            raise LlamaParseError("LlamaParse returned an unexpected reply")
        return body

    def _upload(self, file_path: Path) -> str:
        body_bytes, boundary = _multipart_body(
            file_path, _configuration(self.tier)
        )
        body = self._request(
            "POST",
            "/api/v2/parse/upload",
            data=body_bytes,
            headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        )
        job_id = body.get("id")
        if not job_id and isinstance(body.get("job"), dict):
            job_id = body["job"].get("id")
        if not job_id:
            raise LlamaParseError("LlamaParse returned no job id")
        return str(job_id)

    def _wait_markdown(self, job_id: str) -> str:
        deadline = time.monotonic() + self.max_wait_seconds
        while True:
            body = self._request(
                "GET",
                f"/api/v2/parse/{job_id}?expand=markdown,markdown_full",
            )
            job = body.get("job") if isinstance(body.get("job"), dict) else body
            status = str(job.get("status", "")).upper()
            if status == "COMPLETED":
                return _markdown_from(body)
            if status in TERMINAL_FAILED:
                raise LlamaParseError(f"LlamaParse job {status.lower()}")
            if time.monotonic() >= deadline:
                raise LlamaParseError("LlamaParse job timed out")
            time.sleep(self.poll_interval_seconds)


def _markdown_from(body: dict[str, object]) -> str:
    full = body.get("markdown_full")
    if isinstance(full, str) and full.strip():
        return full.strip()
    markdown = body.get("markdown")
    pages = markdown.get("pages") if isinstance(markdown, dict) else None
    parts: list[str] = []
    if isinstance(pages, list):
        for page in pages:
            if isinstance(page, dict) and page.get("success", True):
                page_text = str(page.get("markdown", "")).strip()
                if page_text:
                    parts.append(page_text)
    return "\n\n".join(parts).strip()
