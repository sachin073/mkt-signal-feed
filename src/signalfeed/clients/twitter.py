"""X (Twitter) API v2 client: raw HTTP calls only."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

DEFAULT_API_BASE = "https://api.x.com/2"


class TwitterApiError(RuntimeError):
    """Raised when the X (Twitter) API returns an error."""


class TwitterApiClient:
    """Small client for the official X (Twitter) API v2."""

    def __init__(
        self,
        bearer_token: str,
        api_base: str = DEFAULT_API_BASE,
        *,
        timeout: float = 30.0,
    ) -> None:
        self._token = bearer_token
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout

    def get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._api_base}/{path.lstrip('/')}"
        if params:
            query = urllib.parse.urlencode(
                {key: value for key, value in params.items() if value is not None},
                doseq=True,
            )
            url = f"{url}?{query}"
        request = urllib.request.Request(
            url,
            headers={
                "Authorization": f"Bearer {self._token}",
                "User-Agent": "mkt-signal-feed",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(body)
                errors = parsed.get("errors") or parsed.get("detail")
            except json.JSONDecodeError:
                errors = body or str(exc.reason)
            raise TwitterApiError(f"X API error on {path}: {errors}") from exc
        except urllib.error.URLError as exc:
            raise TwitterApiError(f"X API error on {path}: {exc.reason}") from exc
        return payload

    def get_user_id(self, username: str) -> str:
        payload = self.get(f"users/by/username/{username}")
        data = payload.get("data")
        if not data or not data.get("id"):
            raise TwitterApiError(f"X user not found: @{username}")
        return str(data["id"])

    def get_user_tweets(
        self,
        user_id: str,
        *,
        since_id: str | None = None,
        max_results: int = 10,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {
            "max_results": max(5, min(100, max_results)),
            "tweet.fields": "created_at,entities,attachments",
            "expansions": "attachments.media_keys",
            "media.fields": "type,url",
        }
        if since_id:
            params["since_id"] = since_id
        return self.get(f"users/{user_id}/tweets", params)
