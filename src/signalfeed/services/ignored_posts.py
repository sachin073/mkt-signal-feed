"""Ignore short Telegram OCR posts and alert on recommendation words."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path

from signalfeed.config import IgnoredConfig
from signalfeed.models import RawPost, utc_now
from signalfeed.persistence.store import Store
from signalfeed.services.deliver import SOURCE_CHAT
from signalfeed.services.digest import source_url

logger = logging.getLogger(__name__)

INDEX_NAME = "ignored_items.jsonl"
HEADER_CHARS = 200


@dataclass(frozen=True, slots=True)
class IgnoreResult:
    moved: int
    flagged: int
    total_ignored: int
    details: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class IgnoredSendResult:
    items: int
    messages: int


def count_content_lines(text: str) -> int:
    """Count non-empty lines in the text."""
    return sum(1 for line in text.splitlines() if line.strip())


def match_keyword(text: str, keywords: tuple[str, ...]) -> str:
    """Return the first keyword found in the text, or an empty string."""
    lowered = text.lower()
    for keyword in keywords:
        word = keyword.strip()
        if word and word.lower() in lowered:
            return word
    return ""


def _load_index(path: Path) -> list[dict[str, object]]:
    if not path.is_file():
        return []
    records: list[dict[str, object]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except ValueError:
            continue
    return records


def _save_index(path: Path, records: list[dict[str, object]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "".join(
        json.dumps(record, ensure_ascii=False) + "\n" for record in records
    )
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(body, encoding="utf-8")
    tmp.replace(path)


def _header_line(text: str) -> str:
    for line in text.splitlines():
        line = " ".join(line.lstrip("#").split())
        if line:
            if len(line) > HEADER_CHARS:
                return line[: HEADER_CHARS - 3].rstrip() + "..."
            return line
    return ""


def _record_for(post: RawPost, lines: int, keyword: str, file: Path) -> dict[str, object]:
    return {
        "channel": post.channel,
        "message_id": post.message_id,
        "posted_at": post.posted_at.isoformat(),
        "title": _header_line(post.ocr_text),
        "lines": lines,
        "keyword": keyword,
        "file": str(file),
        "source_url": source_url(post) or "",
        "ignored_at": utc_now().isoformat(),
        "sent_at": "",
    }


def apply_ignore_rule(store: Store, config: IgnoredConfig) -> IgnoreResult:
    """Move short Telegram OCR Markdown to the ignored folder.

    A post is ignored when its OCR text has fewer non-empty lines than
    config.min_lines. The Markdown file moves to config.data_dir, the post
    is marked ignored so the digest skips it, and the header goes in the
    ignored index. A record is flagged when its text has a keyword.
    """
    if not config.enabled:
        return IgnoreResult(0, 0, 0)
    index_path = config.data_dir / INDEX_NAME
    records = _load_index(index_path)
    known = {
        (str(record.get("channel", "")), int(str(record.get("message_id", 0))))
        for record in records
    }
    moved = 0
    flagged = 0
    details: list[str] = []
    for post in store.list_raw_posts():
        if post.ignored or post.source != "telegram":
            continue
        text = post.ocr_text.strip()
        if not text:
            continue
        lines = count_content_lines(text)
        if lines >= config.min_lines:
            continue
        target = store.ignore_post(
            post.channel, post.message_id, config.data_dir
        )
        if target is None:
            continue
        moved += 1
        title = _header_line(text) or f"{post.channel} {post.message_id}"
        details.append(
            f"{title} (post {post.message_id}: {lines} lines < {config.min_lines})"
        )
        keyword = match_keyword(text, config.keywords)
        if keyword:
            flagged += 1
        key = (post.channel, post.message_id)
        if key not in known:
            records.append(_record_for(post, lines, keyword, target))
            known.add(key)
    if moved:
        _save_index(index_path, records)
        logger.info(
            "ignored: moved %d short file(s), %d flagged, %d total",
            moved,
            flagged,
            len(records),
        )
    return IgnoreResult(
        moved=moved,
        flagged=flagged,
        total_ignored=len(records),
        details=tuple(details),
    )


def _header_message(record: dict[str, object]) -> str:
    lines = [
        f"Ignored short post: {record.get('title', '')}",
        (
            f"Channel: {record.get('channel', '')} | "
            f"Post: {record.get('message_id', '')} | "
            f"Lines: {record.get('lines', '')}"
        ),
        f"Keyword: {record.get('keyword', '')}",
    ]
    if record.get("source_url"):
        lines.append(f"Source: {record.get('source_url')}")
    lines.append(f"File: {record.get('file', '')}")
    return "\n".join(lines)


def send_ignored_headers(
    client: object, config: IgnoredConfig
) -> IgnoredSendResult:
    """Send unsent flagged headers to ignored.target_chat.

    Only records with a keyword are sent. Other ignored files stay local.
    With target_chat="source", each header goes to the channel of its post.
    """
    target = config.target_chat.strip()
    if not config.enabled or not target:
        return IgnoredSendResult(0, 0)
    use_source = target.lower() == SOURCE_CHAT
    index_path = config.data_dir / INDEX_NAME
    records = _load_index(index_path)
    sent_at = utc_now().isoformat()
    items = 0
    changed = False
    for record in records:
        if not record.get("keyword") or record.get("sent_at"):
            continue
        chat = (
            str(record.get("channel", "")).strip()
            if use_source
            else target
        )
        if not chat:
            continue
        client.send_message(  # type: ignore[attr-defined]
            chat, _header_message(record)
        )
        record["sent_at"] = sent_at
        items += 1
        changed = True
    if changed:
        _save_index(index_path, records)
        logger.info(
            "ignored send: sent %d header(s) to %s",
            items,
            target,
        )
    return IgnoredSendResult(items=items, messages=items)
