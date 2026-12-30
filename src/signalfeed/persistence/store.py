"""File storage for raw posts, digests, sent items and metadata.

Layout inside the data directory:
- raw_posts.jsonl: one post per line, without OCR text.
- ocr/<channel>_<message_id>.md: the OCR text of one post (Markdown, else .txt).
- reports/<channel>_<message_id>.md: one per-page status report per post.
- review_queue.jsonl: unresolved pages that need manual review.
- meta.json: key/value settings (for example the Telegram update offset).
- digests.jsonl: one sent digest per line.
- sent_items.jsonl: one sent item key per line.
"""

from __future__ import annotations

import json
import os
import tempfile
from collections.abc import Iterable
from datetime import datetime, timezone
from pathlib import Path

from signalfeed.models import RawPost

def _to_utc_iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _title_stem(text: str) -> str:
    """Return up to five words from the first non-empty line of text.

    The words are joined with an underscore and used as a file stem.
    """
    for raw_line in text.splitlines():
        line = " ".join(raw_line.split())
        if not line:
            continue
        line = line.lstrip("#").strip()
        if not line:
            continue
        words: list[str] = []
        for word in line.split()[:5]:
            safe = "".join(
                ch for ch in word if ch.isalnum() or ch in "_-"
            )
            if safe:
                words.append(safe)
        if words:
            return "_".join(words)
    return ""


def _ocr_file_name(
    channel: str,
    message_id: int,
    suffix: str = ".txt",
    text: str = "",
) -> str:
    stem = _title_stem(text)
    if not stem:
        safe = "".join(
            ch if ch.isalnum() or ch in "_-" else "_" for ch in channel
        )
        stem = f"{safe}_{message_id}"
    return f"{stem}{suffix}"


def _report_file_name(channel: str, message_id: int) -> str:
    safe = "".join(
        ch if ch.isalnum() or ch in "_-" else "_" for ch in channel
    ).strip("_")
    return f"{safe or 'channel'}_{message_id}.md"


def _source_url(record: dict[str, object]) -> str:
    """Return the public link to the source post of a record."""
    channel = str(record.get("channel", ""))
    message_id = int(str(record.get("message_id", 0)))
    if str(record.get("source", "telegram")) == "twitter":
        return f"https://x.com/{channel.lstrip('@')}/status/{message_id}"
    if channel.startswith("@"):
        return f"https://t.me/{channel[1:]}/{message_id}"
    digits = channel.lstrip("-")
    if digits.isdigit():
        return f"https://t.me/c/{digits}/{message_id}"
    return ""


def _ocr_header(
    record: dict[str, object],
    extra_fields: dict[str, str] | None = None,
) -> str:
    """Return the front matter block at the top of an OCR Markdown file."""
    fields: dict[str, object] = {
        "channel": record.get("channel", ""),
        "message_id": record.get("message_id", ""),
        "posted_at": record.get("posted_at", ""),
        "source": record.get("source", "telegram"),
        "source_url": _source_url(record),
        "media_kind": record.get("media_kind", ""),
        "file": record.get("file_name", ""),
        "file_name": record.get("file_name", ""),
        "file_id": record.get("file_id", ""),
        "ocr_note": record.get("ocr_note", ""),
    }
    for key, value in (extra_fields or {}).items():
        fields.setdefault(key, value)
    lines = [
        f"{key}: {json.dumps(str(value), ensure_ascii=False)}"
        for key, value in fields.items()
    ]
    return "---\n" + "\n".join(lines) + "\n---\n\n"


def _strip_front_matter(text: str) -> str:
    """Remove a YAML front matter block from the start of a text file."""
    if not text.startswith("---\n"):
        return text
    end = text.find("\n---\n", 4)
    if end == -1:
        return text
    return text[end + len("\n---\n") :].lstrip("\n")


class Store:
    """File store for ingestion, digest and send state."""

    def __init__(self, data_dir: Path | str) -> None:
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        if str(data_dir) == ":memory:":
            self._temp_dir = tempfile.TemporaryDirectory()
            self.data_dir = Path(self._temp_dir.name)
        else:
            self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self._ocr_dir = self.data_dir / "ocr"
        self._ocr_dir.mkdir(parents=True, exist_ok=True)
        self._reports_dir = self.data_dir / "reports"
        self._reports_dir.mkdir(parents=True, exist_ok=True)
        self._posts_path = self.data_dir / "raw_posts.jsonl"
        self._review_path = self.data_dir / "review_queue.jsonl"
        self._meta_path = self.data_dir / "meta.json"
        self._digests_path = self.data_dir / "digests.jsonl"
        self._sent_path = self.data_dir / "sent_items.jsonl"

    def close(self) -> None:
        if self._temp_dir is not None:
            self._temp_dir.cleanup()
            self._temp_dir = None

    def __enter__(self) -> Store:
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def _read_jsonl(self, path: Path) -> list[dict[str, object]]:
        if not path.is_file():
            return []
        records: list[dict[str, object]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                records.append(json.loads(line))
        return records

    def _append_jsonl(self, path: Path, records: list[dict[str, object]]) -> None:
        if not records:
            return
        lines = "".join(
            json.dumps(record, ensure_ascii=False) + "\n" for record in records
        )
        with path.open("a", encoding="utf-8") as fh:
            fh.write(lines)

    def _write_ocr_file(
        self,
        channel: str,
        message_id: int,
        text: str,
        suffix: str = ".txt",
        title_text: str | None = None,
    ) -> str:
        name = _ocr_file_name(
            channel, message_id, suffix, title_text if title_text is not None else text
        )
        _write_atomic(self._ocr_dir / name, text)
        return f"ocr/{name}"

    def _read_ocr_file(self, ocr_file: object) -> str:
        if not ocr_file:
            return ""
        path = self.data_dir / str(ocr_file)
        if not path.is_file():
            return ""
        return _strip_front_matter(path.read_text(encoding="utf-8"))

    def _to_record(self, post: RawPost) -> dict[str, object]:
        ocr_file = ""
        if post.ocr_text:
            ocr_file = self._write_ocr_file(
                post.channel,
                post.message_id,
                post.ocr_text,
                title_text=post.ocr_text,
            )
        return {
            "channel": post.channel,
            "message_id": post.message_id,
            "posted_at": _to_utc_iso(post.posted_at),
            "text": post.text,
            "links": list(post.links),
            "fetched_at": _to_utc_iso(post.fetched_at),
            "media_kind": post.media_kind,
            "file_name": post.file_name,
            "file_id": post.file_id,
            "ocr_file": ocr_file,
            "ocr_note": post.ocr_note,
            "ocr_report": "",
            "source": post.source,
            "ignored": post.ignored,
            "ignored_file": post.ignored_file,
        }

    def _to_post(self, record: dict[str, object]) -> RawPost:
        return RawPost(
            channel=str(record.get("channel", "")),
            message_id=int(str(record.get("message_id", 0))),
            posted_at=datetime.fromisoformat(str(record["posted_at"])),
            text=str(record.get("text", "")),
            links=tuple(str(link) for link in record.get("links") or []),
            fetched_at=datetime.fromisoformat(str(record["fetched_at"])),
            media_kind=str(record.get("media_kind", "")),
            file_name=str(record.get("file_name", "")),
            file_id=str(record.get("file_id", "")),
            ocr_text=self._read_ocr_file(record.get("ocr_file")),
            ocr_note=str(record.get("ocr_note", "")),
            source=str(record.get("source", "telegram")),
            ignored=bool(record.get("ignored", False)),
            ignored_file=str(record.get("ignored_file", "")),
        )

    def save_raw_posts(self, posts: Iterable[RawPost]) -> int:
        """Insert posts and skip duplicates by channel + message id.

        Returns the number of new rows.
        """
        existing = self._read_jsonl(self._posts_path)
        seen = {
            (str(record.get("channel", "")), int(str(record.get("message_id", 0))))
            for record in existing
        }
        new_records: list[dict[str, object]] = []
        for post in posts:
            key = (post.channel, post.message_id)
            if key in seen:
                continue
            seen.add(key)
            new_records.append(self._to_record(post))
        self._append_jsonl(self._posts_path, new_records)
        return len(new_records)

    def list_raw_posts(self) -> list[RawPost]:
        posts = [self._to_post(record) for record in self._read_jsonl(self._posts_path)]
        posts.sort(key=lambda post: (post.posted_at, post.channel, post.message_id))
        return posts

    def posts_with_media(self) -> list[RawPost]:
        """Return every post that has a downloadable media file."""
        return [
            post
            for post in self.list_raw_posts()
            if post.media_kind in ("photo", "document") and post.file_id
        ]

    def posts_missing_ocr(self) -> list[RawPost]:
        """Return media posts that have not been through OCR yet.

        Ignored posts are skipped. Their OCR file moved to the ignored
        folder, so they must not be downloaded and extracted again.
        """
        return [
            post
            for post in self.posts_with_media()
            if not post.ignored and not post.ocr_text
        ]

    def _update_record_fields(
        self,
        channel: str,
        message_id: int,
        fields: dict[str, object],
    ) -> bool:
        records = self._read_jsonl(self._posts_path)
        changed = False
        for record in records:
            if (
                str(record.get("channel", "")) == channel
                and int(str(record.get("message_id", 0))) == message_id
            ):
                record.update(fields)
                changed = True
        if changed:
            body = "".join(
                json.dumps(record, ensure_ascii=False) + "\n" for record in records
            )
            _write_atomic(self._posts_path, body)
        return changed

    def save_ocr_report(
        self, channel: str, message_id: int, report_text: str
    ) -> str:
        """Save the per-page status report and link it in raw_posts.jsonl."""
        name = _report_file_name(channel, message_id)
        _write_atomic(self._reports_dir / name, report_text)
        relative = f"reports/{name}"
        self._update_record_fields(
            channel, message_id, {"ocr_report": relative}
        )
        return relative

    def list_ocr_reports(self) -> dict[str, str]:
        """Return saved OCR reports, keyed by '<channel>:<message_id>'."""
        reports: dict[str, str] = {}
        for record in self._read_jsonl(self._posts_path):
            report_file = str(record.get("ocr_report", ""))
            if not report_file:
                continue
            path = self.data_dir / report_file
            if not path.is_file():
                continue
            key = f"{record.get('channel', '')}:{record.get('message_id', '')}"
            reports[key] = path.read_text(encoding="utf-8")
        return reports

    def save_review_items(
        self,
        channel: str,
        message_id: int,
        items: list[dict[str, object]],
    ) -> int:
        """Save unresolved pages for manual review. Empty list clears the post."""
        records = [
            record
            for record in self._read_jsonl(self._review_path)
            if not (
                str(record.get("channel", "")) == channel
                and int(str(record.get("message_id", 0))) == message_id
            )
        ]
        stamp = _to_utc_iso(datetime.now(timezone.utc))
        for item in items:
            record: dict[str, object] = {
                "channel": channel,
                "message_id": message_id,
                "added_at": stamp,
            }
            record.update(item)
            records.append(record)
        body = "".join(
            json.dumps(record, ensure_ascii=False) + "\n"
            for record in records
        )
        _write_atomic(self._review_path, body)
        return len(items)

    def save_ocr_text(
        self,
        channel: str,
        message_id: int,
        text: str,
        note: str = "",
        suffix: str = ".txt",
        extra_fields: dict[str, str] | None = None,
    ) -> None:
        records = self._read_jsonl(self._posts_path)
        changed = False
        for record in records:
            if (
                str(record.get("channel", "")) == channel
                and int(str(record.get("message_id", 0))) == message_id
            ):
                record["ocr_note"] = note
                body = (
                    text
                    if suffix == ".txt"
                    else _ocr_header(record, extra_fields) + text
                )
                ocr_file = self._write_ocr_file(
                    channel, message_id, body, suffix, title_text=text
                )
                old_file = str(record.get("ocr_file", ""))
                if old_file and old_file != ocr_file:
                    old_path = self.data_dir / old_file
                    if old_path.is_file():
                        old_path.unlink()
                record["ocr_file"] = ocr_file
                changed = True
        if changed:
            body = "".join(
                json.dumps(record, ensure_ascii=False) + "\n" for record in records
            )
            _write_atomic(self._posts_path, body)

    def ignore_post(
        self, channel: str, message_id: int, target_dir: Path
    ) -> Path | None:
        """Move the OCR Markdown of a post to target_dir and mark it ignored.

        Returns the new path of the file, or None when there was no file.
        """
        records = self._read_jsonl(self._posts_path)
        changed = False
        moved: Path | None = None
        target_dir.mkdir(parents=True, exist_ok=True)
        safe_channel = "".join(
            ch if ch.isalnum() or ch in "_-" else "_" for ch in channel
        ).strip("_") or "channel"
        for record in records:
            if (
                str(record.get("channel", "")) != channel
                or int(str(record.get("message_id", 0))) != message_id
            ):
                continue
            ocr_file = str(record.get("ocr_file", ""))
            if ocr_file:
                source = self.data_dir / ocr_file
                if source.is_file():
                    target = target_dir / source.name
                    if target.exists():
                        target = target_dir / (
                            f"{source.stem}__{safe_channel}_{message_id}"
                            f"{source.suffix}"
                        )
                    os.replace(source, target)
                    moved = target
                    record["ignored_file"] = str(target)
            record["ignored"] = True
            record["ocr_file"] = ""
            changed = True
        if changed:
            body = "".join(
                json.dumps(record, ensure_ascii=False) + "\n" for record in records
            )
            _write_atomic(self._posts_path, body)
        return moved

    def count_raw_posts(self) -> int:
        return len(self._read_jsonl(self._posts_path))

    def list_sent_keys(self) -> set[str]:
        return {
            str(record.get("dedupe_key", ""))
            for record in self._read_jsonl(self._sent_path)
        }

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
        existing_digests = self._read_jsonl(self._digests_path)
        digest_id = 1 + max(
            (int(str(record.get("id", 0))) for record in existing_digests),
            default=0,
        )
        self._append_jsonl(
            self._digests_path,
            [
                {
                    "id": digest_id,
                    "created_at": stamp,
                    "body": body,
                    "item_count": len(items),
                }
            ],
        )
        seen = self.list_sent_keys()
        new_items: list[dict[str, object]] = []
        for channel, message_id in items:
            dedupe_key = f"{channel}:{message_id}"
            if dedupe_key in seen:
                continue
            seen.add(dedupe_key)
            new_items.append(
                {
                    "dedupe_key": dedupe_key,
                    "digest_id": digest_id,
                    "sent_at": stamp,
                }
            )
        self._append_jsonl(self._sent_path, new_items)
        return digest_id

    def count_digests(self) -> int:
        return len(self._read_jsonl(self._digests_path))

    def _read_meta(self) -> dict[str, str]:
        if not self._meta_path.is_file():
            return {}
        data = json.loads(self._meta_path.read_text(encoding="utf-8"))
        return {str(key): str(value) for key, value in data.items()}

    def get_meta(self, key: str) -> str | None:
        return self._read_meta().get(key)

    def set_meta(self, key: str, value: str) -> None:
        meta = self._read_meta()
        meta[key] = value
        _write_atomic(
            self._meta_path, json.dumps(meta, ensure_ascii=False, indent=2) + "\n"
        )
