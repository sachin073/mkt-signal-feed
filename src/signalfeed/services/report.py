"""Turn a saved per-page OCR report into short digest lines."""

from __future__ import annotations

import re

from signalfeed.services.pdf_pages import PAGE_PARSED

SUMMARY_PREFIX = "pages:"
PAGE_PREFIX = "page "
MAX_PROBLEM_LINES = 5
MAX_LINE_CHARS = 160
GATE_RE = re.compile(r"gate: ([^;)]+)")


def _counts(summary: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for part in summary.split("|"):
        key, _, value = part.partition(":")
        try:
            counts[key.strip()] = int(value.strip())
        except ValueError:
            counts[key.strip()] = 0
    return counts


def _is_issue(line: str) -> bool:
    """A page line is fine only when its last step is PARSED."""
    last = line.rsplit(" -> ", 1)[-1].strip()
    return not last.startswith(PAGE_PARSED)


def _trim(line: str) -> str:
    if len(line) <= MAX_LINE_CHARS:
        return line
    return line[: MAX_LINE_CHARS - 3].rstrip() + "..."


def _format_issue(line: str) -> str:
    """Turn a raw page line into a short, readable page line."""
    number = line[len(PAGE_PREFIX) :].split(":", 1)[0].strip()
    last_step = line.rsplit(" -> ", 1)[-1]
    state = last_step.split(" (", 1)[0].strip()
    gates = [
        gate.strip()
        for gate in GATE_RE.findall(line)
        if gate.strip() and gate.strip() != "-"
    ]
    if gates:
        text = f"page {int(number) if number.isdigit() else number}: {state} (gate: {gates[-1]})"
    else:
        text = f"page {int(number) if number.isdigit() else number}: {state}"
    return _trim(text)


def short_report(report_text: str) -> list[str]:
    """Return one summary line, plus one short line per page with an issue.

    When every page is PARSED the summary alone is returned, for example
    'OCR: passed (12 pages)'. Problem lines keep the gate reply of the page.
    """
    lines = [line.strip() for line in report_text.splitlines()]
    summary = next(
        (line for line in lines if line.startswith(SUMMARY_PREFIX)), ""
    )
    if not summary:
        return []
    pages = _counts(summary).get("pages", 0)
    issues = [
        line
        for line in lines
        if line.startswith(PAGE_PREFIX) and _is_issue(line)
    ]
    if not issues:
        return [f"OCR: passed ({pages} pages)"]
    result = [f"OCR: {pages} pages, {len(issues)} with issues"]
    result.extend(_format_issue(line) for line in issues[:MAX_PROBLEM_LINES])
    hidden = len(issues) - MAX_PROBLEM_LINES
    if hidden > 0:
        result.append(f"+{hidden} more page(s) with issues")
    return result
