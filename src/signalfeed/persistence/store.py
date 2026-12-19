"""SQLite storage for raw posts, digests, sent items and metadata."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.models import RawPost

SCHEMA = """
CREATE TABLE IF NOT EXISTS raw_posts (
    channel TEXT NOT NULL,
    message_id INTEGER NOT NULL,
    posted_at TEXT NOT NULL,
    text TEXT NOT NULL,
    links TEXT NOT NULL,
    fetched_at TEXT NOT NULL,
    media_kind TEXT NOT NULL DEFAULT '',
    file_name TEXT NOT NULL DEFAULT '',
    file_id TEXT NOT NULL DEFAULT '',
    ocr_text TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'telegram',
    PRIMARY KEY (channel, message_id)
);

CREATE INDEX IF NOT EXISTS idx_raw_posts_posted_at ON raw_posts (posted_at);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS digests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    body TEXT NOT NULL,
    item_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sent_items (
    dedupe_key TEXT PRIMARY KEY,
    digest_id INTEGER NOT NULL,
    sent_at TEXT NOT NULL
);
"""

_RAW_POST_MEDIA_COLUMNS = {
    "media_kind": "",
    "file_name": "",
    "file_id": "",
    "ocr_text": "",
    "source": "telegram",
}


def _to_utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


class Store:
    """SQLite store for ingestion, digest and send state."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._add_missing_columns()
        self._conn.commit()

    def _add_missing_columns(self) -> None:
        # Older databases have raw_posts without the media columns.
        existing = {
            row["name"] for row in self._conn.execute("PRAGMA table_info(raw_posts)")
        }
        for name, default in _RAW_POST_MEDIA_COLUMNS.items():
            if name not in existing:
                self._conn.execute(
                    f"ALTER TABLE raw_posts ADD COLUMN {name} TEXT NOT NULL DEFAULT '{default}'"
                )

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def save_raw_posts(self, posts: Iterable[RawPost]) -> int:
        """Insert posts and skip duplicates by channel + message id.

        Returns the number of new rows.
        """
        rows = [
            (
                post.channel,
                post.message_id,
                _to_utc_iso(post.posted_at),
                post.text,
                json.dumps(list(post.links)),
                _to_utc_iso(post.fetched_at),
                post.media_kind,
                post.file_name,
                post.file_id,
                post.ocr_text,
                post.source,
            )
            for post in posts
        ]
        if not rows:
            return 0
        before = self._conn.total_changes
        with self._conn:
            self._conn.executemany(
                "INSERT OR IGNORE INTO raw_posts "
                "(channel, message_id, posted_at, text, links, fetched_at, "
                "media_kind, file_name, file_id, ocr_text, source) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
        return self._conn.total_changes - before

    def list_raw_posts(self) -> list[RawPost]:
        rows = self._conn.execute(
            "SELECT channel, message_id, posted_at, text, links, fetched_at, "
            "media_kind, file_name, file_id, ocr_text, source "
            "FROM raw_posts ORDER BY posted_at, channel, message_id"
        ).fetchall()
        return [
            RawPost(
                channel=row["channel"],
                message_id=row["message_id"],
                posted_at=datetime.fromisoformat(row["posted_at"]),
                text=row["text"],
                links=tuple(json.loads(row["links"])),
                fetched_at=datetime.fromisoformat(row["fetched_at"]),
                media_kind=row["media_kind"],
                file_name=row["file_name"],
                file_id=row["file_id"],
                ocr_text=row["ocr_text"],
                source=row["source"],
            )
            for row in rows
        ]

    def posts_missing_ocr(self) -> list[RawPost]:
        """Return media posts that have not been through OCR yet."""
        return [
            post
            for post in self.list_raw_posts()
            if post.media_kind in ("photo", "document")
            and post.file_id
            and not post.ocr_text
        ]

    def save_ocr_text(self, channel: str, message_id: int, text: str) -> None:
        with self._conn:
            self._conn.execute(
                "UPDATE raw_posts SET ocr_text = ? "
                "WHERE channel = ? AND message_id = ?",
                (text, channel, message_id),
            )

    def count_raw_posts(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM raw_posts").fetchone()
        return int(row[0])

    def list_sent_keys(self) -> set[str]:
        rows = self._conn.execute("SELECT dedupe_key FROM sent_items").fetchall()
        return {str(row["dedupe_key"]) for row in rows}

    def record_digest(
        self,
        body: str,
        items: Iterable[tuple[str, str]],
        *,
        sent_at: datetime,
    ) -> int:
        """Save one sent digest and its sent item keys.

        `items` is a list of (channel, message_id) pairs.
        Returns the digest id.
        """
        items = list(items)
        stamp = _to_utc_iso(sent_at)
        with self._conn:
            cursor = self._conn.execute(
                "INSERT INTO digests (created_at, body, item_count) VALUES (?, ?, ?)",
                (stamp, body, len(items)),
            )
            digest_id = int(cursor.lastrowid)
            self._conn.executemany(
                "INSERT OR IGNORE INTO sent_items (dedupe_key, digest_id, sent_at) "
                "VALUES (?, ?, ?)",
                [
                    (f"{channel}:{message_id}", digest_id, stamp)
                    for channel, message_id in items
                ],
            )
        return digest_id

    def count_digests(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM digests").fetchone()
        return int(row[0])

    def get_meta(self, key: str) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = ?", (key,)
        ).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        with self._conn:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
