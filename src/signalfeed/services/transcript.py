"""Restore speaker turns in extracted transcript text.

Docling joins PDF lines into one paragraph. In conference call transcripts
each speaker turn starts on a new line in the PDF, but the Markdown export
puts many turns in one paragraph. This module puts each turn on its own
Markdown paragraph.
"""

from __future__ import annotations

import re

_NAME_PART = r"[A-Z][A-Za-z'’&-]*\.?"
_TITLE = r"(?:Mr\.?|Mrs\.?|Ms\.?|Dr\.?|Shri|Smt)"
_WORD = rf"(?:{_TITLE}\s*)?{_NAME_PART}(?:\s+{_NAME_PART}){{0,3}}"
_INLINE_TURN = re.compile(
    rf"(?P<end>[.!?][\"')\]]*)[ \t]+(?P<label>{_WORD}):[ \t]+"
)
_ROLE_TURN = re.compile(
    r"(?P<label>MODERATOR|OPERATOR|MANAGEMENT|Moderator|Operator|"
    r"Management|Host|Coordinator):[ \t]+"
)
_STOP_WORDS = {
    "a",
    "an",
    "and",
    "attention",
    "date",
    "dear",
    "disclaimer",
    "encl",
    "for",
    "from",
    "note",
    "page",
    "ref",
    "regards",
    "re",
    "result",
    "results",
    "source",
    "sub",
    "subject",
    "the",
    "this",
    "time",
    "to",
}


def _is_stop_label(label: str) -> bool:
    first = label.split()[0].rstrip(".").lower()
    return first in _STOP_WORDS


def _split_inline_turn(match: re.Match[str]) -> str:
    label = match.group("label")
    if _is_stop_label(label):
        return match.group(0)
    return f"{match.group('end')}\n\n{label}: "


def _split_role_turn(match: re.Match[str]) -> str:
    if match.start() == 0:
        return match.group(0)
    return f"\n\n{match.group('label')}: "


def _split_line(line: str) -> str:
    line = _ROLE_TURN.sub(_split_role_turn, line)
    return _INLINE_TURN.sub(_split_inline_turn, line)


def separate_speaker_turns(text: str) -> str:
    """Put each inline transcript speaker turn on its own Markdown paragraph.

    Table rows, headings, comments, fenced blocks and picture placeholders
    are left as they are.
    """
    lines: list[str] = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            lines.append(line)
            continue
        if (
            in_fence
            or stripped.startswith("|")
            or stripped.startswith("#")
            or stripped.startswith("<!--")
        ):
            lines.append(line)
            continue
        lines.append(_split_line(line))
    return "\n".join(lines)
