"""Read a Screener company page and turn its links into document metadata."""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterator

from signalfeed.clients.screener import ScreenerClient
from signalfeed.models import (
    Announcement,
    AnnouncementAttachment,
    DiscoveredDocument,
    StockCompany,
)
from signalfeed.sources.html_tree import (
    HtmlNode,
    nearest_ancestor,
    node_text,
    parse_html,
)

CATEGORY_ANNOUNCEMENT = "ANNOUNCEMENT"
CATEGORY_PRESENTATION = "PRESENTATION"
CATEGORY_CONCALL = "CONCALL"
CATEGORY_SHAREHOLDING = "SHAREHOLDING"

PRESENTATION_EXTENSIONS = {".pdf", ".ppt", ".pptx"}
CONCALL_EXTENSIONS = {".pdf", ".html", ".htm", ".doc", ".docx", ".txt"}
SHAREHOLDING_EXTENSIONS = {".pdf", ".xbrl", ".xml", ".csv", ".xls", ".xlsx"}

KNOWN_FILE_EXTENSIONS = {
    ".pdf",
    ".ppt",
    ".pptx",
    ".doc",
    ".docx",
    ".txt",
    ".xbrl",
    ".xml",
    ".csv",
    ".xls",
    ".xlsx",
    ".html",
    ".htm",
}

MONTH_PATTERN = (
    r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?"
)
DATE_IN_TEXT = re.compile(
    rf"(?P<head>.*?)\s+(?P<date>\d{{1,2}}\s+{MONTH_PATTERN}"
    rf"(?:\s*,?\s*20\d{{2}})?)\s*(?:-\s*(?P<summary>.*))?$",
    re.IGNORECASE,
)
ISO_DATE = re.compile(r"(20\d{2})-(\d{2})-(\d{2})")
DAY_MONTH_YEAR = re.compile(
    rf"(\d{{1,2}})\s+({MONTH_PATTERN})\s*,?\s*(20\d{{2}})",
    re.IGNORECASE,
)
MONTH_YEAR = re.compile(
    rf"({MONTH_PATTERN})\s*,?\s*(20\d{{2}})", re.IGNORECASE
)
QUARTER_PERIOD = re.compile(
    r"\bQ([1-4])\s*(?:FY)?\s*['’]?\s*(\d{2,4})\b", re.IGNORECASE
)
MONTH_NUMBERS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}


def _clean(text: str) -> str:
    return " ".join(text.split())


def _document_extension(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    candidates = [parsed.path]
    query = urllib.parse.parse_qs(parsed.query)
    for values in query.values():
        candidates.extend(values)
    for candidate in candidates:
        suffix = urllib.parse.unquote(candidate)
        dot = suffix.rfind(".")
        if dot == -1:
            continue
        extension = suffix[dot:].lower()
        if extension in KNOWN_FILE_EXTENSIONS:
            return extension
    return ""


def _file_name_from_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    base = urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1])
    if base and base.lower().endswith(".aspx"):
        query = urllib.parse.parse_qs(parsed.query)
        for key in ("Pname", "filename", "file"):
            values = query.get(key)
            if values:
                return urllib.parse.unquote(values[0].rsplit("/", 1)[-1])
    return base


def _is_http(url: str) -> bool:
    return url.startswith("http://") or url.startswith("https://")


def _extract_date(text: str) -> str:
    iso = ISO_DATE.search(text)
    if iso:
        return iso.group(0)
    day_month = DAY_MONTH_YEAR.search(text)
    if day_month:
        day, month, year = day_month.groups()
        month_number = MONTH_NUMBERS.get(month[:3].lower(), 0)
        if month_number:
            return f"{int(year):04d}-{month_number:02d}-{int(day):02d}"
    return ""


def _extract_month_year(text: str) -> str:
    month_year = MONTH_YEAR.search(text)
    if not month_year:
        return ""
    month, year = month_year.groups()
    month_number = MONTH_NUMBERS.get(month[:3].lower(), 0)
    if not month_number:
        return ""
    return f"{int(year):04d}-{month_number:02d}"


def _extract_period(text: str) -> str:
    match = QUARTER_PERIOD.search(text)
    if not match:
        return ""
    quarter, year = match.groups()
    year_number = int(year)
    if year_number >= 100:
        year_number %= 100
    return f"q{quarter}_fy{year_number:02d}"


def _parse_announcement_text(text: str) -> tuple[str, str, str]:
    cleaned = _clean(text)
    match = DATE_IN_TEXT.match(cleaned)
    if match:
        category = match.group("head").strip(" -:")
        summary = _clean(match.group("summary") or "")
        raw_date = _clean(match.group("date"))
        published_at = _extract_date(raw_date) or raw_date
        title = summary or category
        return title, category or title, published_at
    return cleaned, cleaned, _extract_date(cleaned)


def _walk_links(
    node: HtmlNode,
    state: dict[str, str] | None = None,
    ancestors: str = "",
) -> Iterator[tuple[HtmlNode, str]]:
    if state is None:
        state = {"heading": ""}
    if node.tag in ("h1", "h2", "h3", "h4", "h5", "h6"):
        heading = _clean(node_text(node)).lower()
        if heading:
            state["heading"] = heading
    own = f"{node.attrs.get('id', '')} {node.attrs.get('class', '')}".lower()
    current = f"{state['heading']} {ancestors} {own}".strip()
    if node.tag == "a" and node.attrs.get("href"):
        yield node, current
    child_ancestors = f"{ancestors} {own}".strip()
    for child in node.children:
        if isinstance(child, HtmlNode):
            yield from _walk_links(child, state, child_ancestors)


class ScreenerSource:
    """Discover announcements and documents from Screener company pages."""

    def __init__(self, client: ScreenerClient) -> None:
        self._client = client

    def fetch_page(self, company: StockCompany) -> HtmlNode:
        return parse_html(self._client.fetch_text(company.url))

    def discover_announcements(
        self, company: StockCompany, page: HtmlNode
    ) -> list[Announcement]:
        groups: dict[int, list[tuple[HtmlNode, str]]] = {}
        group_nodes: dict[int, HtmlNode] = {}
        for anchor, context in _walk_links(page):
            href = (anchor.attrs.get("href") or "").strip()
            if not href or href.startswith("#"):
                continue
            url = urllib.parse.urljoin(company.url, href)
            if not _is_http(url):
                continue
            text = _clean(node_text(anchor))
            lowered = f"{context} {text} {url}".lower()
            if "announcement" not in lowered:
                continue
            if text.lower() == "all" or "corp-announcements" in url.lower():
                continue
            if url == company.url:
                continue
            item = nearest_ancestor(anchor, {"li", "tr"})
            key = id(item) if item is not None else id(anchor)
            groups.setdefault(key, []).append((anchor, context))
            group_nodes.setdefault(key, item or anchor)

        announcements: list[Announcement] = []
        for key, anchors in groups.items():
            group_node = group_nodes[key]
            group_text = _clean(node_text(group_node)) or _clean(
                node_text(anchors[0][0])
            )
            title, category, published_at = _parse_announcement_text(
                group_text
            )
            attachments: list[AnnouncementAttachment] = []
            seen_urls: set[str] = set()
            extra = group_node.attrs.get("data-attachments", "")
            for raw_url in re.split(r"[\s,]+", extra):
                raw_url = raw_url.strip()
                if not raw_url:
                    continue
                url = urllib.parse.urljoin(company.url, raw_url)
                if _is_http(url) and url not in seen_urls:
                    seen_urls.add(url)
                    attachments.append(
                        AnnouncementAttachment(url, _file_name_from_url(url))
                    )
            for anchor, _ in anchors:
                url = urllib.parse.urljoin(
                    company.url, (anchor.attrs.get("href") or "").strip()
                )
                if not _is_http(url) or url in seen_urls:
                    continue
                if url == company.url:
                    continue
                seen_urls.add(url)
                attachments.append(
                    AnnouncementAttachment(url, _file_name_from_url(url))
                )
            if not attachments:
                continue
            announcements.append(
                Announcement(
                    stock=company.name,
                    title=title,
                    category=category,
                    source_url=company.url,
                    attachments=tuple(attachments),
                    published_at=published_at,
                    filing_date=published_at,
                )
            )
        return announcements

    def discover_documents(
        self,
        company: StockCompany,
        category: str,
        page: HtmlNode,
    ) -> list[DiscoveredDocument]:
        documents: list[DiscoveredDocument] = []
        seen: set[str] = set()
        for anchor, context in _walk_links(page):
            href = (anchor.attrs.get("href") or "").strip()
            if not href or href.startswith("#"):
                continue
            url = urllib.parse.urljoin(company.url, href)
            if not _is_http(url) or url in seen:
                continue
            extension = _document_extension(url)
            if not self._matches_category(
                category, anchor, context, url, extension
            ):
                continue
            seen.add(url)
            title = _clean(node_text(anchor)) or _file_name_from_url(url)
            row = nearest_ancestor(anchor, {"li", "tr"})
            row_text = _clean(node_text(row)) if row is not None else ""
            combined = f"{context} {row_text} {title} {url}"
            documents.append(
                DiscoveredDocument(
                    stock=company.name,
                    category=category,
                    title=title,
                    url=url,
                    file_name=_file_name_from_url(url),
                    published_at=_extract_date(combined)
                    or _extract_month_year(combined),
                    reporting_period=_extract_period(combined),
                    identifier=str(anchor.attrs.get("data-id") or url),
                )
            )
        return documents

    def _matches_category(
        self,
        category: str,
        anchor: HtmlNode,
        context: str,
        url: str,
        extension: str,
    ) -> bool:
        title = _clean(node_text(anchor)).lower()
        combined = f"{context} {title} {url}".lower()
        if category == CATEGORY_PRESENTATION:
            if "annual report" in combined:
                return False
            if extension not in PRESENTATION_EXTENSIONS:
                return False
            return (
                "presentation" in combined
                or title in ("ppt", "pptx", "presentation")
                or "investor deck" in combined
            )
        if category == CATEGORY_CONCALL:
            if extension not in CONCALL_EXTENSIONS:
                return False
            if "presentation" in title or title in ("ppt", "pptx", "rec"):
                return False
            if any(
                word in title
                for word in (
                    "transcript",
                    "concall",
                    "conference call",
                    "earnings call",
                )
            ):
                return True
            return "concall" in context and title in (
                "",
                "download",
                "link",
                "pdf",
                "transcript",
            )
        if category == CATEGORY_SHAREHOLDING:
            if extension not in SHAREHOLDING_EXTENSIONS:
                return False
            return "shareholding" in combined or "share holding" in combined
        return False
