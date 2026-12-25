"""Load the stock universe file and resolve names to Screener company URLs."""

from __future__ import annotations

import csv
import io
import re
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from signalfeed.models import StockCompany


class CompanyResolver(Protocol):
    def search_company(self, name: str) -> str | None: ...


@dataclass(frozen=True, slots=True)
class StockSpec:
    name: str = ""
    url: str = ""


def _is_url(value: str) -> bool:
    return value.startswith("http://") or value.startswith("https://")


def _company_name_from_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    parts = [part for part in parsed.path.split("/") if part]
    for index, part in enumerate(parts):
        if part.lower() == "company" and index + 1 < len(parts):
            name = urllib.parse.unquote(parts[index + 1]).replace("_", " ")
            return " ".join(name.split())
    slug = urllib.parse.unquote(parts[-1]) if parts else url
    return " ".join(slug.replace("_", " ").split())


def _parse_csv(text: str) -> list[StockSpec]:
    lines = [
        line
        for line in text.splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    specs: list[StockSpec] = []
    reader = csv.reader(io.StringIO("\n".join(lines)))
    for index, row in enumerate(reader):
        if not row:
            continue
        value = row[0].strip()
        if index == 0 and value.lower() == "stock":
            continue
        if not value:
            continue
        if _is_url(value):
            specs.append(StockSpec(url=value))
        else:
            specs.append(StockSpec(name=value))
    return specs


def _parse_markdown(text: str) -> list[StockSpec]:
    specs: list[StockSpec] = []
    bullet = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+(.+?)\s*$")
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("<!--"):
            continue
        match = bullet.match(raw_line)
        if not match:
            continue
        value = match.group(1).strip().strip('"').strip("'")
        if not value:
            continue
        if _is_url(value):
            specs.append(StockSpec(url=value))
        else:
            specs.append(StockSpec(name=value))
    return specs


def load_stock_specs(path: Path | str) -> list[StockSpec]:
    """Read stocks from a CSV file or a Markdown list file."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError(f"Stock list file not found: {file_path}")
    text = file_path.read_text(encoding="utf-8")
    if file_path.suffix.lower() in (".md", ".markdown"):
        return _parse_markdown(text)
    return _parse_csv(text)


def company_key(url: str) -> str:
    """Return a stable key for a company page URL, used to drop duplicates."""
    parsed = urllib.parse.urlparse(url.strip())
    parts = [part for part in parsed.path.split("/") if part]
    for index, part in enumerate(parts):
        if part.lower() == "company" and index + 1 < len(parts):
            slug = urllib.parse.unquote(parts[index + 1])
            return re.sub(r"[^a-z0-9]", "", slug.lower())
    return re.sub(r"[^a-z0-9]", "", url.lower())


def resolve_stocks(
    specs: list[StockSpec],
    resolver: CompanyResolver,
) -> tuple[list[StockCompany], list[tuple[str, str]]]:
    """Resolve names to Screener URLs and drop duplicate companies.

    Returns (resolved companies, unresolved (label, reason) pairs).
    """
    resolved: list[StockCompany] = []
    unresolved: list[tuple[str, str]] = []
    seen: set[str] = set()
    for spec in specs:
        if spec.url:
            url = spec.url.strip()
            name = _company_name_from_url(url)
        else:
            name = " ".join(spec.name.split())
            if not name:
                continue
            try:
                found = resolver.search_company(name)
            except Exception as exc:
                unresolved.append((name, f"search failed: {exc}"))
                continue
            if not found:
                unresolved.append((name, "not found on Screener"))
                continue
            url = found.strip()
        key = company_key(url)
        if not key or key in seen:
            continue
        seen.add(key)
        resolved.append(StockCompany(name=name, url=url))
    return resolved, unresolved
