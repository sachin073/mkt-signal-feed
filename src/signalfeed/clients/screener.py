"""Screener.in HTTP client: company search, page fetch and file download."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from typing import Any

DEFAULT_SCREENER_API_BASE = "https://www.screener.in"
TRANSIENT_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_WAIT_SECONDS = 60.0


class ScreenerError(RuntimeError):
    """Raised when a Screener or document request fails."""

    def __init__(self, message: str, status: int | None = None) -> None:
        self.status = status
        super().__init__(message)


class ScreenerClient:
    """Small HTTP client for Screener pages and document links."""

    def __init__(
        self,
        api_base: str = DEFAULT_SCREENER_API_BASE,
        *,
        timeout: float = 30.0,
        max_retries: int = 3,
        retry_backoff_seconds: float = 1.0,
        requests_per_minute: int = 120,
        urlopen: Callable[..., Any] = urllib.request.urlopen,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout
        self._max_retries = max(0, max_retries)
        self._retry_backoff = max(0.0, retry_backoff_seconds)
        self._sleep = sleep
        self._open = urlopen
        self._min_interval = (
            60.0 / requests_per_minute if requests_per_minute > 0 else 0.0
        )
        self._throttle_lock = threading.Lock()
        self._last_request = 0.0

    def _throttle(self) -> None:
        if self._min_interval <= 0:
            return
        with self._throttle_lock:
            now = time.monotonic()
            wait = self._last_request + self._min_interval - now
            if wait > 0:
                self._sleep(wait)
                now = time.monotonic()
            self._last_request = now

    def _wait_after(self, attempt: int, retry_after: str | None) -> float:
        if retry_after:
            try:
                return min(float(retry_after), MAX_RETRY_WAIT_SECONDS)
            except ValueError:
                pass
        return min(self._retry_backoff * (2**attempt), MAX_RETRY_WAIT_SECONDS)

    def _get_bytes(self, url: str) -> bytes:
        attempts = self._max_retries + 1
        last_error: ScreenerError | None = None
        for attempt in range(attempts):
            self._throttle()
            request = urllib.request.Request(
                url,
                headers={
                    "User-Agent": "mkt-signal-feed",
                    "Accept": "*/*",
                },
                method="GET",
            )
            try:
                with self._open(request, timeout=self._timeout) as response:
                    status = getattr(response, "status", 200)
                    if status and status >= 400:
                        raise ScreenerError(
                            f"HTTP {status} on {url}", status
                        )
                    return response.read()
            except urllib.error.HTTPError as exc:
                last_error = ScreenerError(
                    f"HTTP {exc.code} on {url}", exc.code
                )
                if exc.code not in TRANSIENT_STATUS or attempt == attempts - 1:
                    raise last_error from exc
                retry_after = None
                if exc.headers is not None:
                    retry_after = exc.headers.get("Retry-After")
                wait = self._wait_after(attempt, retry_after)
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                last_error = ScreenerError(f"request failed on {url}: {reason}")
                if attempt == attempts - 1:
                    raise last_error from exc
                wait = self._wait_after(attempt, None)
            self._sleep(wait)
        raise last_error or ScreenerError(f"request failed on {url}")

    def fetch_text(self, url: str) -> str:
        return self._get_bytes(url).decode("utf-8", errors="replace")

    def fetch_json(self, url: str) -> Any:
        try:
            return json.loads(self.fetch_text(url))
        except json.JSONDecodeError as exc:
            raise ScreenerError(f"invalid JSON from {url}") from exc

    def download(self, url: str) -> bytes:
        return self._get_bytes(url)

    def search_company(self, name: str) -> str | None:
        """Return the Screener company page URL for a company name."""
        query = urllib.parse.quote_plus(name.strip())
        url = f"{self._api_base}/api/company/search/?q={query}"
        payload = self.fetch_json(url)
        items: list[Any]
        if isinstance(payload, dict):
            items = list(payload.get("results") or payload.get("companies") or [])
        elif isinstance(payload, list):
            items = payload
        else:
            items = []
        for item in items:
            if not isinstance(item, dict):
                continue
            company_url = str(item.get("url") or "").strip()
            if company_url:
                return urllib.parse.urljoin(self._api_base + "/", company_url)
        return None
