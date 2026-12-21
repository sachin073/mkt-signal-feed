"""Data models shared by the ingestion code."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


@dataclass(frozen=True, slots=True)
class RawPost:
    """One post from Telegram or X (Twitter), before parsing."""

    channel: str
    message_id: int
    posted_at: datetime
    text: str
    links: tuple[str, ...] = ()
    fetched_at: datetime = field(default_factory=utc_now)
    media_kind: str = ""  # "", "photo" or "document"
    file_name: str = ""
    file_id: str = ""
    ocr_text: str = ""
    ocr_note: str = ""  # Warning when OCR text was cut off.
    source: str = "telegram"  # "telegram" or "twitter"
