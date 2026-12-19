"""Telegram Bot API client: raw HTTP calls only."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_API_BASE = "https://api.telegram.org"


class TelegramApiError(RuntimeError):
    """Raised when the Telegram Bot API returns an error."""

    def __init__(
        self, method: str, description: str, error_code: int | None = None
    ) -> None:
        self.method = method
        self.description = description
        self.error_code = error_code
        super().__init__(
            f"Telegram Bot API error in {method}: {description} "
            f"(code {error_code})"
        )


class TelegramBotClient:
    """Small client for the official Telegram Bot API."""

    def __init__(
        self,
        token: str,
        api_base: str = DEFAULT_API_BASE,
        *,
        timeout: float = 35.0,
    ) -> None:
        self._token = token
        self._api_base = api_base.rstrip("/")
        self._timeout = timeout

    def call(self, method: str, params: dict[str, Any] | None = None) -> Any:
        url = f"{self._api_base}/bot{self._token}/{method}"
        data = json.dumps(params or {}).encode("utf-8")
        request = urllib.request.Request(
            url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", errors="replace")
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                payload = {}
            raise TelegramApiError(
                method,
                payload.get("description", body or str(exc.reason)),
                payload.get("error_code", exc.code),
            ) from exc
        except urllib.error.URLError as exc:
            raise TelegramApiError(method, str(exc.reason)) from exc
        if not payload.get("ok"):
            raise TelegramApiError(
                method,
                payload.get("description", "unknown error"),
                payload.get("error_code"),
            )
        return payload.get("result")

    def get_me(self) -> dict[str, Any]:
        return self.call("getMe")

    def get_updates(
        self,
        offset: int | None = None,
        *,
        timeout: int = 0,
        allowed_updates: list[str] | None = None,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"timeout": timeout}
        if offset is not None:
            params["offset"] = offset
        if allowed_updates is not None:
            params["allowed_updates"] = allowed_updates
        return self.call("getUpdates", params)

    def get_file(self, file_id: str) -> str:
        """Return the file_path for a file_id (official getFile method)."""
        result = self.call("getFile", {"file_id": file_id})
        return str(result["file_path"])

    def download_file(self, file_path: str, dest: Path) -> Path:
        """Download a file from the official Bot API file URL."""
        url = f"{self._api_base}/file/bot{self._token}/{file_path}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            with urllib.request.urlopen(url, timeout=self._timeout) as response:
                dest.write_bytes(response.read())
        except urllib.error.HTTPError as exc:
            raise TelegramApiError("downloadFile", str(exc.reason), exc.code) from exc
        except urllib.error.URLError as exc:
            raise TelegramApiError("downloadFile", str(exc.reason)) from exc
        return dest

    def send_message(self, chat_id: str, text: str) -> dict[str, Any]:
        return self.call(
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text,
                "disable_web_page_preview": True,
            },
        )
