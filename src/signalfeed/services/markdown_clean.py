"""Clean OCR Markdown before it is saved.

This is code only, no LLM. It keeps the words and numbers as they are.
It removes page noise, joins page breaks, drops duplicate blocks, splits
long paragraphs and splits speaker turns on one line for transcripts.
"""

from __future__ import annotations

import html
import json
import re
from collections import Counter

MAX_BLOCK_CHARS = 1200
MIN_DUPLICATE_CHARS = 30
MAX_NOISE_LINE_CHARS = 100
MIN_PASSED_PAGE_WORDS = 10
MIN_PRESENTATION_DUPLICATE_CHARS = 20
PAGE_SEPARATOR = "---"
TRANSCRIPT_WORDS = ("concall", "transcript", "earnings call", "analyst call")
PRESENTATION_WORDS = ("presentation", "investor", "ppt", "slide")

PAGE_NUMBER_RE = re.compile(r"^page\s+\d+\s*(?:of|/)\s*\d+$", re.I)
LOGO_RE = re.compile(r"^\|[A-Z][A-Z0-9&.\-]{1,24}$")
# No dot in a name, so "Mr. Gautam. Rahul Gautam:" matches only "Rahul Gautam".
SPEAKER_RE = re.compile(
    r"(?P<name>[A-Z][A-Za-z'\-]+(?:\s+[A-Z][A-Za-z'\-]+){0,3})\s*:\s+"
)
SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?])\s+")
LIST_LINE_RE = re.compile(r"^(?:[-*+]\s+|\d+[.)]\s+)")
QUARTER_RE = re.compile(r"\bQ[1-4]\s*FY\s?\d{2,4}\b", re.I)
TABLE_SEPARATOR_RE = re.compile(r"^:?-+:?$")
GLUED_WORD_RE = re.compile(
    r"(?<![A-Za-z])"
    r"(in|a|of|to|by|and|for|from|at|on|with|since|over|about|around|nearly)"
    r"(?=\d)"
)


def _normalize_line(line: str) -> str:
    return " ".join(line.split())


def _dedupe_key(text: str) -> str:
    """Normalize text for duplicate checks.

    Docling writes the same page text twice, once with &amp; and once with &.
    Unescape entities so the two copies compare equal.
    """
    return " ".join(html.unescape(text).split())


def _is_heading(line: str) -> bool:
    return line.startswith("#") and (
        len(line) == 1 or line[1] in " #"
    )


def _is_table_line(line: str) -> bool:
    return line.startswith("|") and line.endswith("|") and len(line) > 2


def _is_list_line(line: str) -> bool:
    return LIST_LINE_RE.match(line) is not None


def _is_block_start(line: str) -> bool:
    return (
        _is_heading(line)
        or _is_table_line(line)
        or _is_list_line(line)
        or line.startswith("```")
    )


def _page_lines(text: str) -> list[str]:
    lines = [_normalize_line(line) for line in text.splitlines()]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _table_cells(line: str) -> list[str]:
    """Return the text cells of one table row. Empty for a separator row."""
    inner = line.strip()
    if inner.startswith("|"):
        inner = inner[1:]
    if inner.endswith("|"):
        inner = inner[:-1]
    cells = [cell.strip() for cell in inner.split("|")]
    filled = [cell for cell in cells if cell]
    if not filled:
        return []
    if all(TABLE_SEPARATOR_RE.match(cell.replace(" ", "")) for cell in filled):
        return []
    return filled


def _transcript_lines(lines: list[str]) -> list[str]:
    """Remove heading and table markup so a transcript reads as plain talk."""
    result: list[str] = []
    for line in lines:
        if _is_table_line(line):
            cells = _table_cells(line)
            if cells:
                result.append(" ".join(cells))
                result.append("")
            continue
        if _is_heading(line):
            heading = line.lstrip("#").strip()
            if heading:
                result.append(heading)
            continue
        if _is_list_line(line):
            result.append(LIST_LINE_RE.sub("", line, count=1))
            continue
        result.append(line)
    while result and not result[-1]:
        result.pop()
    return result


def _noise_lines(pages: list[list[str]]) -> set[str]:
    counts: Counter[str] = Counter()
    for lines in pages:
        for line in set(lines):
            if line:
                counts[line] += 1
    return {
        line
        for line, count in counts.items()
        if count >= 2
        and len(line) <= MAX_NOISE_LINE_CHARS
        and not line.endswith((".", "?", "!", ":"))
        and not _is_block_start(line)
    }


def _drop_noise(lines: list[str], noise: set[str]) -> list[str]:
    kept: list[str] = []
    for line in lines:
        if PAGE_NUMBER_RE.match(line) or LOGO_RE.match(line):
            continue
        if line in noise:
            continue
        kept.append(line)
    while kept and not kept[0]:
        kept.pop(0)
    while kept and not kept[-1]:
        kept.pop()
    return kept


def _dedupe_page_lines(lines: list[str]) -> list[str]:
    """Drop a long line that repeats an earlier line on the same page."""
    seen: set[str] = set()
    kept: list[str] = []
    for line in lines:
        key = _dedupe_key(line)
        if (
            len(key) >= MIN_DUPLICATE_CHARS
            and not _is_block_start(line)
            and key in seen
        ):
            continue
        seen.add(key)
        kept.append(line)
    return kept


def _fix_glued_numbers(text: str) -> str:
    """Put a space between a small word and a number: in2025 -> in 2025."""
    return GLUED_WORD_RE.sub(r"\1 ", text)


def _slide_line_key(line: str) -> str:
    """Normalize a slide line for duplicate checks on the same page."""
    text = LIST_LINE_RE.sub("", html.unescape(line).strip())
    text = re.sub(r"^#+\s*", "", text)
    return " ".join(text.split()).lower()


def _dedupe_slide_lines(lines: list[str]) -> list[str]:
    """Drop a short line that repeats on the same slide."""
    seen: set[str] = set()
    kept: list[str] = []
    for line in lines:
        key = _slide_line_key(line)
        if (
            len(key) >= MIN_PRESENTATION_DUPLICATE_CHARS
            and key in seen
        ):
            continue
        if len(key) >= MIN_PRESENTATION_DUPLICATE_CHARS:
            seen.add(key)
        kept.append(line)
    return kept


def is_short_passed_page(text: str, gate_status: str) -> bool:
    """Return True when a page passed the gate but has too few words."""
    return gate_status == "PASS" and len(text.split()) < MIN_PASSED_PAGE_WORDS


def _join_pages(pages: list[list[str]]) -> list[str]:
    """Join pages and repair a sentence cut by a page break."""
    merged: list[str] = []
    for lines in pages:
        for index, line in enumerate(lines):
            if (
                index == 0
                and merged
                and line
                and merged[-1]
                and not _is_block_start(merged[-1])
                and not merged[-1].endswith((".", "?", "!", ":", '|'))
                and line[0].islower()
            ):
                merged[-1] = merged[-1] + " " + line
                continue
            merged.append(line)
    return merged


def _speaker_turns(text: str) -> list[tuple[int, str, str]]:
    """Return (start, name, body) for speaker turns found in one line."""
    turns: list[tuple[int, str, str]] = []
    for match in SPEAKER_RE.finditer(text):
        start = match.start("name")
        if start > 0:
            before = text[:start].rstrip()
            if not before or before[-1] not in ".!?":
                continue
        turns.append((start, match.group("name"), match.end()))
    result: list[tuple[int, str, str]] = []
    for index, (start, name, body_start) in enumerate(turns):
        end = turns[index + 1][0] if index + 1 < len(turns) else len(text)
        body = text[body_start:end].strip()
        result.append((start, name, body))
    return result


def _split_text(text: str) -> list[str]:
    """Split one paragraph at sentence ends, under MAX_BLOCK_CHARS."""
    if len(text) <= MAX_BLOCK_CHARS:
        return [text]
    chunks: list[str] = []
    current = ""
    for sentence in SENTENCE_SPLIT_RE.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        while len(sentence) > MAX_BLOCK_CHARS:
            cut = sentence.rfind(" ", 0, MAX_BLOCK_CHARS)
            if cut <= 0:
                cut = MAX_BLOCK_CHARS
            if current:
                chunks.append(current)
                current = ""
            chunks.append(sentence[:cut].strip())
            sentence = sentence[cut:].strip()
        if not sentence:
            continue
        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= MAX_BLOCK_CHARS:
            current = candidate
        else:
            if current:
                chunks.append(current)
            current = sentence
    if current:
        chunks.append(current)
    return chunks or [text]


def _count_speaker_turns(pages: list[str]) -> int:
    count = 0
    for page in pages:
        for line in page.splitlines():
            for start, _, _ in _speaker_turns(_normalize_line(line)):
                if start == 0:
                    count += 1
    return count


def detect_presentation(file_name: str, caption: str = "") -> bool:
    """Return True when the file name or caption says it is a PPT."""
    lowered = f"{file_name} {caption}".lower()
    return any(word in lowered for word in PRESENTATION_WORDS)


def detect_transcript(
    file_name: str, caption: str, pages: list[str]
) -> bool:
    """Return True when the document is a speaker transcript."""
    lowered = f"{file_name} {caption}".lower()
    if any(word in lowered for word in TRANSCRIPT_WORDS):
        return True
    if detect_presentation(file_name, caption):
        return False
    return _count_speaker_turns(pages) >= 2


def _paragraph_blocks(text: str, transcript: bool) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    if not transcript:
        return [("text", part) for part in _split_text(text)]
    turns = _speaker_turns(text)
    if not turns:
        return [("text", part) for part in _split_text(text)]
    prefix = text[: turns[0][0]].strip()
    if prefix:
        blocks.extend(
            ("text", part) for part in _split_text(prefix)
        )
    for _, name, body in turns:
        for part in _split_text(body):
            blocks.append(("text", f"**{name}:** {part}"))
    return blocks


def _build_blocks(
    lines: list[str], transcript: bool, *, keep_lines: bool = False
) -> list[tuple[str, str]]:
    blocks: list[tuple[str, str]] = []
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            joined = " ".join(paragraph)
            blocks.extend(_paragraph_blocks(joined, transcript))
            paragraph.clear()

    index = 0
    total = len(lines)
    while index < total:
        line = lines[index]
        if not line:
            flush()
            index += 1
            continue
        if line.startswith("```"):
            flush()
            fence = [line]
            index += 1
            while index < total:
                fence.append(lines[index])
                if lines[index].startswith("```"):
                    index += 1
                    break
                index += 1
            blocks.append(("raw", "\n".join(fence)))
            continue
        if _is_heading(line):
            heading_text = line.lstrip("#").strip()
            if not (keep_lines and heading_text[:1].islower()):
                flush()
                blocks.append(("raw", line))
                index += 1
                continue
            line = heading_text
        if _is_table_line(line):
            flush()
            rows: list[str] = []
            while index < total and _is_table_line(lines[index]):
                rows.append(lines[index])
                index += 1
            blocks.append(("raw", "\n".join(rows)))
            continue
        if _is_list_line(line):
            flush()
            items: list[str] = []
            while index < total and _is_list_line(lines[index]):
                items.append(lines[index])
                index += 1
            blocks.append(("raw", "\n".join(items)))
            continue
        if keep_lines:
            flush()
            fixed = _fix_glued_numbers(line)
            blocks.extend(("text", part) for part in _split_text(fixed))
            index += 1
            continue
        paragraph.append(line)
        index += 1
    flush()
    return blocks


def _drop_duplicates(blocks: list[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    kept: list[tuple[str, str]] = []
    for kind, block in blocks:
        key = _dedupe_key(block)
        if len(key) >= MIN_DUPLICATE_CHARS and key in seen:
            continue
        if len(key) >= MIN_DUPLICATE_CHARS:
            seen.add(key)
        kept.append((kind, block))
    return kept


def clean_markdown(
    pages: list[str],
    *,
    file_name: str = "",
    caption: str = "",
    transcript: bool | None = None,
) -> str:
    """Return cleaned Markdown from the OCR text of each page."""
    texts = [page for page in pages if page]
    if not texts:
        return ""
    presentation = detect_presentation(file_name, caption)
    if transcript is None:
        transcript = detect_transcript(file_name, caption, texts)
    page_lines = [_page_lines(text) for text in texts]
    if transcript:
        page_lines = [_transcript_lines(lines) for lines in page_lines]
    noise = _noise_lines(page_lines)
    cleaned_pages = [
        _dedupe_page_lines(_drop_noise(lines, noise)) for lines in page_lines
    ]
    if presentation:
        cleaned_pages = [_dedupe_slide_lines(lines) for lines in cleaned_pages]
    if transcript:
        lines = _join_pages(cleaned_pages)
        blocks = _build_blocks(lines, transcript)
    else:
        blocks = []
        for lines in cleaned_pages:
            page_blocks = _build_blocks(
                lines, transcript, keep_lines=presentation
            )
            if not page_blocks:
                continue
            if blocks:
                blocks.append(("raw", PAGE_SEPARATOR))
            blocks.extend(page_blocks)
    blocks = _drop_duplicates(blocks)
    return "\n\n".join(block for _, block in blocks)


def _title(text: str) -> str:
    lines = [_normalize_line(line) for line in text.splitlines()]
    for line in lines:
        if _is_heading(line):
            title = line.lstrip("#").strip()
            if title:
                return title[:120]
    for line in lines:
        if not line:
            continue
        if _is_block_start(line) or _speaker_turns(line):
            return ""
        return line[:120]
    return ""


def front_matter_fields(file_name: str, text: str) -> dict[str, str]:
    """Return front matter values that are present in the file name or text."""
    fields: dict[str, str] = {}
    lowered = file_name.lower()
    if any(word in lowered for word in TRANSCRIPT_WORDS):
        fields["doc_type"] = "concall"
        fields["source_type"] = "concall"
    elif any(
        word in lowered
        for word in ("presentation", "investor", "ppt", "slide")
    ):
        fields["doc_type"] = "ppt"
        fields["source_type"] = "ppt"
    elif "report" in lowered or "research" in lowered:
        fields["doc_type"] = "report"
        fields["source_type"] = "research_report"
    quarter = QUARTER_RE.search(text) or QUARTER_RE.search(file_name)
    if quarter:
        fields["quarter"] = " ".join(quarter.group(0).split()).upper()
    title = _title(text)
    if title:
        fields["title"] = title
    return fields


def format_front_matter(fields: dict[str, str], body: str) -> str:
    """Return YAML front matter lines followed by the Markdown body."""
    lines = ["---"]
    for key, value in fields.items():
        lines.append(f"{key}: {json.dumps(value, ensure_ascii=False)}")
    lines.append("---\n")
    return "\n".join(lines) + "\n" + body
