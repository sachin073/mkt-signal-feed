"""Zero-LLM structure checks on extracted page text.

These checks find common slide parse problems that a word count cannot see:
bad table values, table shape errors, short split labels, words glued to
numbers and repeated lines on one page.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

MIN_REPEATED_LINE_CHARS = 10
MIN_SHORT_LINE_SAMPLE = 5
SHORT_LINE_MAX_WORDS = 3
TABLE_SEPARATOR_RE = re.compile(r"^:?-+:?$")
NUMBER_RE = re.compile(
    r"^[~+-]?\s*(?:rs\.?|inr|usd|\$|€|£)?\s*\d[\d,]*(?:\.\d+)?\s*%?\+?$",
    re.I,
)
LETTER_RE = re.compile(r"[A-Za-z]")
GLUED_NUMBER_RE = re.compile(r"(?<![A-Za-z])([a-z]{1,6})(\d{1,4})\b")
GLUED_NUMBER_EXCEPTIONS = {
    "m",
    "cm",
    "mm",
    "km",
    "sq",
    "q",
    "h",
    "kg",
    "g",
    "ml",
    "l",
    "no",
    "vs",
    "fy",
    "cy",
    "b",
    "k",
    "mn",
    "bn",
    "cr",
    "rs",
}
LIST_MARKER_RE = re.compile(r"^[-*+•]\s+")


@dataclass(frozen=True, slots=True)
class PageStructure:
    table_count: int = 0
    table_rows: int = 0
    table_empty_cell_ratio: float = 0.0
    table_bad_numeric: bool = False
    table_bad_shape: bool = False
    short_line_ratio: float = 0.0
    glued_numbers: int = 0
    repeated_lines: int = 0
    repeated_line_ratio: float = 0.0


@dataclass(frozen=True, slots=True)
class _TableStats:
    rows: int = 0
    empty_cell_ratio: float = 0.0
    bad_numeric: bool = False
    bad_shape: bool = False


def _is_table_line(line: str) -> bool:
    return line.startswith("|") and line.endswith("|") and len(line) > 2


def _cells(line: str) -> list[str]:
    inner = line.strip().strip("|")
    return [cell.strip() for cell in inner.split("|")]


def _is_separator(cells: list[str]) -> bool:
    filled = [cell for cell in cells if cell]
    return bool(filled) and all(
        TABLE_SEPARATOR_RE.match(cell.replace(" ", "")) for cell in filled
    )


def _numeric_columns(header: list[str], rows: list[list[str]]) -> set[int]:
    numeric: set[int] = set()
    for index in range(len(header)):
        values = [row[index] for row in rows if index < len(row) and row[index]]
        if not values:
            continue
        hits = sum(1 for value in values if NUMBER_RE.match(value))
        if hits * 2 > len(values):
            numeric.add(index)
    return numeric


def _check_table(rows: list[list[str]]) -> _TableStats:
    if len(rows) < 2:
        return _TableStats(rows=max(len(rows) - 1, 0))
    header = rows[0]
    data = rows[1:]
    total_cells = empty_cells = 0
    bad_shape = False
    for row in data:
        if len(row) != len(header):
            bad_shape = True
        for cell in row:
            total_cells += 1
            if not cell:
                empty_cells += 1
    ratio = empty_cells / total_cells if total_cells else 0.0
    numeric = _numeric_columns(header, data)
    bad_numeric = False
    for row in data:
        for index in numeric:
            if index >= len(row):
                continue
            cell = row[index]
            if not cell or NUMBER_RE.match(cell):
                continue
            if LETTER_RE.search(cell):
                bad_numeric = True
    return _TableStats(
        rows=len(data),
        empty_cell_ratio=round(ratio, 3),
        bad_numeric=bad_numeric,
        bad_shape=bad_shape,
    )


def _tables(lines: list[str]) -> list[list[list[str]]]:
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in lines:
        if _is_table_line(line):
            cells = _cells(line)
            if not _is_separator(cells):
                current.append(cells)
            continue
        if current:
            tables.append(current)
            current = []
    if current:
        tables.append(current)
    return tables


def _normalize_line(line: str) -> str:
    text = html.unescape(line).strip()
    text = LIST_MARKER_RE.sub("", text)
    text = re.sub(r"^#+\s*", "", text)
    return " ".join(text.split()).lower()


def analyze_page_structure(text: str) -> PageStructure:
    """Measure table, line and repeat problems in one page of text."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    tables = _tables(lines)
    rows = 0
    empty_cells = table_cells = 0
    bad_numeric = bad_shape = False
    for table in tables:
        stats = _check_table(table)
        rows += stats.rows
        bad_numeric = bad_numeric or stats.bad_numeric
        bad_shape = bad_shape or stats.bad_shape
        for row in table[1:]:
            table_cells += len(row)
            empty_cells += sum(1 for cell in row if not cell)
    empty_ratio = (
        round(empty_cells / table_cells, 3) if table_cells else 0.0
    )

    text_lines = [
        line
        for line in lines
        if not _is_table_line(line) and not line.startswith("#")
    ]
    short_ratio = 0.0
    if len(text_lines) >= MIN_SHORT_LINE_SAMPLE:
        short = sum(
            1
            for line in text_lines
            if len(LIST_MARKER_RE.sub("", line).split())
            <= SHORT_LINE_MAX_WORDS
        )
        short_ratio = round(short / len(text_lines), 3)

    glued = sum(
        1
        for match in GLUED_NUMBER_RE.finditer(text)
        if match.group(1) not in GLUED_NUMBER_EXCEPTIONS
    )

    seen: dict[str, int] = {}
    repeated = 0
    long_lines = 0
    for line in lines:
        key = _normalize_line(line)
        if len(key) < MIN_REPEATED_LINE_CHARS:
            continue
        long_lines += 1
        if key in seen:
            repeated += 1
        seen[key] = seen.get(key, 0) + 1
    repeat_ratio = round(repeated / long_lines, 3) if long_lines else 0.0
    return PageStructure(
        table_count=len(tables),
        table_rows=rows,
        table_empty_cell_ratio=empty_ratio,
        table_bad_numeric=bad_numeric,
        table_bad_shape=bad_shape,
        short_line_ratio=short_ratio,
        glued_numbers=glued,
        repeated_lines=repeated,
        repeated_line_ratio=repeat_ratio,
    )
