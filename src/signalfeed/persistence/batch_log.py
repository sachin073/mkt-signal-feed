"""Append-only JSON Lines batch status log for stock downloads."""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_timestamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


class BatchStatusLog:
    """Append one JSON object per line. Never overwrites old lines."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self._lock = threading.Lock()

    def _append(self, record: dict[str, Any]) -> None:
        line = json.dumps(record, ensure_ascii=False) + "\n"
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(line)

    def log_batch(
        self,
        batch: int,
        event: str,
        stocks: list[str],
        *,
        status: str,
        downloaded: int = 0,
        failed: int = 0,
        reason: str = "",
    ) -> None:
        record: dict[str, Any] = {
            "timestamp": utc_timestamp(),
            "batch": batch,
            "stock": "",
            "type": "BATCH",
            "event": event,
            "status": status,
            "stocks": stocks,
            "downloaded": downloaded,
            "failed": failed,
        }
        if reason:
            record["reason"] = reason
        self._append(record)

    def log_stock(
        self,
        batch: int,
        stock: str,
        doc_type: str,
        status: str,
        *,
        downloaded: int = 0,
        skipped: int = 0,
        existing: int = 0,
        reason: str = "",
        rules: dict[str, int] | None = None,
        published_at: str = "",
        reporting_period: str = "",
    ) -> None:
        record: dict[str, Any] = {
            "timestamp": utc_timestamp(),
            "batch": batch,
            "stock": stock,
            "type": doc_type,
            "status": status,
            "downloaded": downloaded,
            "skipped": skipped,
        }
        if existing:
            record["existing"] = existing
        if reason:
            record["reason"] = reason
        if rules:
            record["rules"] = rules
        if published_at:
            record["published_at"] = published_at
        if reporting_period:
            record["reporting_period"] = reporting_period
        self._append(record)

    def log_event(
        self,
        batch: int,
        stock: str,
        event: str,
        status: str,
        *,
        doc_type: str = "STOCK",
        reason: str = "",
    ) -> None:
        record: dict[str, Any] = {
            "timestamp": utc_timestamp(),
            "batch": batch,
            "stock": stock,
            "type": doc_type,
            "event": event,
            "status": status,
        }
        if reason:
            record["reason"] = reason
        self._append(record)
