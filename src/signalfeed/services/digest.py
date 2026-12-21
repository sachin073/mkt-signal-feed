"""Build digest messages from raw posts (text, PDF and image posts)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime

from signalfeed.models import RawPost, utc_now
from signalfeed.services.report import short_report

HEADER_TITLE = "mkt-signal-feed"
MAX_MESSAGE_CHARS = 4096
MAX_MESSAGES = 10
DESCRIPTION_WORDS = 5
MAX_CAPTION_CHARS = 300
MAX_TITLE_CHARS = 120
_FOOTER_RESERVE = 48


@dataclass(frozen=True, slots=True)
class DigestMessage:
    """One Telegram message of the digest and the posts in it."""

    text: str
    posts: tuple[RawPost, ...]


def post_key(post: RawPost) -> str:
    return f"{post.channel}:{post.message_id}"


def source_url(post: RawPost) -> str | None:
    """Return a link to the source post, when the channel is known."""
    channel = post.channel
    if post.source == "twitter":
        handle = channel.lstrip("@")
        return f"https://x.com/{handle}/status/{post.message_id}"
    if channel.startswith("@"):
        return f"https://t.me/{channel[1:]}/{post.message_id}"
    digits = channel.lstrip("-")
    if digits.isdigit():
        return f"https://t.me/c/{digits}/{post.message_id}"
    return None


def media_label(post: RawPost) -> str:
    if post.media_kind == "photo":
        return "[image]"
    if post.media_kind == "document":
        name = post.file_name.strip()
        if name.lower().endswith(".pdf"):
            return f"[PDF] {name}"
        return f"[file] {name}" if name else "[file]"
    return ""


def _trim(text: str, limit: int) -> str:
    text = " ".join(text.split())
    if len(text) <= limit:
        return text
    return text[: limit - 3].rstrip() + "..."


def five_word_description(text: str) -> str:
    """Return the first five words of the text, as a short description."""
    words: list[str] = []
    for word in text.split():
        clean = word.strip(".,;:!?()[]{}<>\"'")
        if any(ch.isalnum() for ch in clean):
            words.append(clean)
        if len(words) == DESCRIPTION_WORDS:
            break
    return " ".join(words)


def title_and_description(post: RawPost) -> tuple[str, str]:
    """Split the post text into a short title and a description.

    The caption is used first. OCR text is used when the caption is empty.
    The first non-empty line is the title. The text after it is the
    description.
    """
    body_text = post.text.strip() or post.ocr_text.strip()
    lines = [" ".join(line.split()) for line in body_text.splitlines()]
    lines = [line.lstrip("#").strip() for line in lines if line]
    lines = [line for line in lines if line]
    if not lines:
        return "", ""
    first = lines[0]
    rest = " ".join(lines[1:])
    if not rest:
        # One long line: split after the first sentence, else after the title.
        sentence_end = first.find(". ")
        if 0 < sentence_end < MAX_TITLE_CHARS:
            title = first[: sentence_end + 1]
            rest = first[sentence_end + 2 :]
        elif len(first) > MAX_TITLE_CHARS:
            cut = first.rfind(" ", 0, MAX_TITLE_CHARS)
            cut = cut if cut > 0 else MAX_TITLE_CHARS
            title = first[:cut].rstrip() + "..."
            rest = first[cut:].strip()
        else:
            title = first
    else:
        title = _trim(first, MAX_TITLE_CHARS)
    description = _trim(rest, MAX_CAPTION_CHARS)
    return title, description


def post_description(post: RawPost) -> str:
    """Return the five-word description of a post."""
    title, description = title_and_description(post)
    return five_word_description(
        description or title or post.ocr_text or post.text
    )


def _item_block(
    index: int, post: RawPost, report_lines: tuple[str, ...]
) -> str:
    """One item line: title | description | media | source, then report lines."""
    title, description = title_and_description(post)
    label = media_label(post)
    url = source_url(post)
    parts = [
        title or label or post.channel,
        description,
        f"desc: {post_description(post)}" if post_description(post) else "",
        label,
        f"Source: {url}" if url else "",
    ]
    lines = [f"{index}. " + " | ".join(part for part in parts if part)]
    lines.extend(f"   {line}" for line in report_lines)
    return "\n".join(lines)


def _header(now: datetime) -> str:
    return f"{HEADER_TITLE} — {now.strftime('%d %b, %H:%M')}"


def _footer(count: int, channels: int) -> str:
    return f"{count} items from {channels} channels"


def build_digest(
    posts: list[RawPost],
    *,
    now: datetime | None = None,
    max_chars: int = MAX_MESSAGE_CHARS,
    max_messages: int = MAX_MESSAGES,
    reports: Mapping[str, str] | None = None,
) -> list[DigestMessage]:
    """Build digest messages, each within `max_chars` and `max_messages` total.

    `reports` maps a post key to its saved per-page OCR report. A PDF gets a
    short parsing report under its line. Posts that do not fit in
    `max_messages` messages are left out, so a later send can pick them up.
    """
    now = now or utc_now()
    reports = reports or {}
    max_messages = max(1, max_messages)
    header = _header(now)
    messages: list[DigestMessage] = []
    current_posts: list[RawPost] = []
    current_blocks: list[str] = []
    current_len = len(header)
    block_limit = max_chars - len(header) - _FOOTER_RESERVE

    def flush() -> None:
        nonlocal current_posts, current_blocks, current_len
        if not current_posts:
            return
        channels = len({post.channel for post in current_posts})
        text = "\n".join(
            [
                header,
                "",
                *current_blocks,
                "",
                _footer(len(current_posts), channels),
            ]
        )
        messages.append(DigestMessage(text=text, posts=tuple(current_posts)))
        current_posts = []
        current_blocks = []
        current_len = len(header)

    for index, post in enumerate(posts, start=1):
        if len(messages) >= max_messages:
            break
        report_lines = tuple(short_report(reports.get(post_key(post), "")))
        if not report_lines and media_label(post).startswith("[PDF]"):
            report_lines = ("OCR: no report",)
        block = _item_block(index, post, report_lines)
        if len(block) > block_limit:
            block = block[: block_limit - 3].rstrip() + "..."
        add_len = len(block) + 2
        if current_posts and current_len + add_len + _FOOTER_RESERVE > max_chars:
            flush()
        if len(messages) >= max_messages:
            break
        current_posts.append(post)
        current_blocks.append(block)
        current_len += add_len
    flush()
    return messages


def build_processing_reply(
    posts: list[RawPost],
    reports: Mapping[str, str] | None = None,
    *,
    max_chars: int = MAX_MESSAGE_CHARS,
) -> list[str]:
    """Return the processing reply: one short line per item and its OCR status.

    The reply goes back to the channel at the send step, so a reader can see
    what was processed and which pages had an issue.
    """
    reports = reports or {}
    lines = [f"{HEADER_TITLE} — processed {len(posts)} item(s)"]
    for index, post in enumerate(posts, start=1):
        description = post_description(post) or media_label(post) or post.channel
        report_lines = short_report(reports.get(post_key(post), ""))
        status = report_lines[0] if report_lines else "OCR: not processed"
        lines.append(f"{index}. {description} — {status}")
        lines.extend(f"   {line}" for line in report_lines[1:])
    messages: list[str] = []
    current: list[str] = []
    current_len = 0
    for line in lines:
        add_len = len(line) + 1
        if current and current_len + add_len > max_chars:
            messages.append("\n".join(current))
            current = []
            current_len = 0
        current.append(line)
        current_len += add_len
    if current:
        messages.append("\n".join(current))
    return messages
