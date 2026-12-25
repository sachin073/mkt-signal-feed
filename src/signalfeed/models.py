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
    ignored: bool = False  # True when the post is kept out of the digest.
    ignored_file: str = ""  # Path of the moved Markdown file.


@dataclass(frozen=True, slots=True)
class StockCompany:
    """One resolved company in the stock universe."""

    name: str
    url: str


@dataclass(frozen=True, slots=True)
class AnnouncementAttachment:
    """One downloadable attachment of an announcement."""

    url: str
    file_name: str = ""


@dataclass(frozen=True, slots=True)
class Announcement:
    """Announcement metadata discovered from a company page."""

    stock: str
    title: str
    category: str
    source_url: str
    attachments: tuple[AnnouncementAttachment, ...] = ()
    published_at: str = ""
    filing_date: str = ""


@dataclass(frozen=True, slots=True)
class DiscoveredDocument:
    """One presentation, concall transcript or shareholding file."""

    stock: str
    category: str
    title: str
    url: str
    file_name: str = ""
    published_at: str = ""
    reporting_period: str = ""
    identifier: str = ""
