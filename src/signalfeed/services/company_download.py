"""Download all configured document types for one company."""

from __future__ import annotations

import logging
import re
import urllib.parse
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from signalfeed.models import Announcement, StockCompany
from signalfeed.persistence.batch_log import BatchStatusLog
from signalfeed.persistence.company_store import (
    STATUS_DOWNLOADED,
    CompanyDocumentStore,
)
from signalfeed.services.announcement_rules import (
    ACTION_DOWNLOAD,
    AnnouncementRules,
    FilterDecision,
    evaluate_announcement,
)
from signalfeed.services.download_progress import (
    DownloadProgressListener,
    NullDownloadProgress,
)
from signalfeed.sources.screener import (
    CATEGORY_ANNOUNCEMENT,
    CATEGORY_CONCALL,
    CATEGORY_PRESENTATION,
    CATEGORY_SHAREHOLDING,
    ScreenerSource,
)

logger = logging.getLogger(__name__)

ALL_CATEGORIES = (
    CATEGORY_ANNOUNCEMENT,
    CATEGORY_PRESENTATION,
    CATEGORY_CONCALL,
    CATEGORY_SHAREHOLDING,
)
DOWNLOAD_TYPES = {
    CATEGORY_PRESENTATION: "investor_presentation",
    CATEGORY_CONCALL: "concall_transcript",
    CATEGORY_SHAREHOLDING: "shareholding",
}
KNOWN_EXTENSIONS = {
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


@dataclass(frozen=True, slots=True)
class CategoryResult:
    category: str
    status: str
    downloaded: int = 0
    skipped: int = 0
    existing: int = 0
    failed: int = 0
    reason: str = ""
    rules: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class CompanyResult:
    stock: str
    categories: tuple[CategoryResult, ...]

    @property
    def failed(self) -> bool:
        return any(
            category.status != "SUCCESS" for category in self.categories
        )


def _slug(text: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9]+", "_", text).strip("_").lower()
    return cleaned[:60]


def _extension_from_url(url: str) -> str:
    parsed = urllib.parse.urlparse(url)
    candidates = [parsed.path]
    for values in urllib.parse.parse_qs(parsed.query).values():
        candidates.extend(values)
    for candidate in candidates:
        suffix = urllib.parse.unquote(candidate)
        dot = suffix.rfind(".")
        if dot != -1 and suffix[dot:].lower() in KNOWN_EXTENSIONS:
            return suffix[dot:].lower()
    return ".pdf"


def build_original_name(
    file_name: str, title: str, period: str, url: str
) -> str:
    base = file_name.strip().replace("\\", "/").rsplit("/", 1)[-1]
    if not base or base.lower().endswith(".aspx"):
        ext = _extension_from_url(url)
        base = f"{_slug(title) or 'document'}{ext}"
    if period and period.lower() not in base.lower():
        suffix = ""
        stem = base
        dot = base.rfind(".")
        if dot > 0:
            stem, suffix = base[:dot], base[dot:]
        base = f"{period}_{stem}{suffix}"
    return base


def _within_lookback(
    published_at: str, lookback_days: int, now: datetime
) -> bool:
    if lookback_days <= 0 or not published_at:
        return True
    try:
        date_value = datetime.fromisoformat(published_at[:10]).date()
    except ValueError:
        return True
    cutoff = (now - timedelta(days=lookback_days)).date()
    return date_value >= cutoff


def _fiscal_quarter_index(year: int, month: int) -> int:
    """Return a running quarter number for an Indian fiscal quarter."""
    if month >= 4:
        fiscal_year = year + 1
        quarter = (month - 4) // 3 + 1
    else:
        fiscal_year = year
        quarter = 4
    return fiscal_year * 4 + quarter - 1


def _document_quarter(
    reporting_period: str, published_at: str
) -> int | None:
    """Find the fiscal quarter of a document, or None when unknown."""
    period = reporting_period.strip().lower()
    if period.startswith("q") and "_fy" in period:
        try:
            quarter = int(period[1])
            year = int(period.split("_fy", 1)[1])
        except ValueError:
            return None
        if 1 <= quarter <= 4:
            return (2000 + year) * 4 + quarter - 1
    text = published_at.strip()
    if not text:
        return None
    try:
        if len(text) >= 10:
            date_value = datetime.fromisoformat(text[:10])
        else:
            date_value = datetime.fromisoformat(text[:7] + "-01")
    except ValueError:
        return None
    return _fiscal_quarter_index(date_value.year, date_value.month)


def _within_quarter_lookback(
    reporting_period: str,
    published_at: str,
    quarters: int,
    now: datetime,
) -> bool:
    if quarters <= 0:
        return True
    quarter_index = _document_quarter(reporting_period, published_at)
    if quarter_index is None:
        return True
    current = _fiscal_quarter_index(now.year, now.month)
    return quarter_index > current - quarters


class CompanyDownloader:
    """Run all four download categories for one company."""

    def __init__(
        self,
        source: ScreenerSource,
        client: object,
        rules: AnnouncementRules,
        store: CompanyDocumentStore,
        status_log: BatchStatusLog,
        *,
        lookback_days: int = 365,
        document_lookback_quarters: int = 4,
        now: datetime | None = None,
        listener: DownloadProgressListener | None = None,
    ) -> None:
        self._listener = listener or NullDownloadProgress()
        self._source = source
        self._client = client
        self._rules = rules
        self._store = store
        self._status_log = status_log
        self._lookback_days = lookback_days
        self._document_lookback_quarters = document_lookback_quarters
        self._now = now or datetime.now(timezone.utc)

    def run(self, company: StockCompany, batch_number: int) -> CompanyResult:
        self._listener.company_started(company.name)
        try:
            return self._run_company(company, batch_number)
        finally:
            self._listener.company_finished(company.name)

    def _run_company(
        self, company: StockCompany, batch_number: int
    ) -> CompanyResult:
        try:
            page = self._source.fetch_page(company)
        except Exception as exc:
            reason = str(exc) or type(exc).__name__
            logger.error(
                "download: (%s) company page failed: %s",
                company.name,
                reason,
            )
            results = []
            for category in ALL_CATEGORIES:
                self._status_log.log_stock(
                    batch_number,
                    company.name,
                    category,
                    "FAILED",
                    reason=reason,
                )
                results.append(
                    CategoryResult(
                        category, "FAILED", failed=1, reason=reason
                    )
                )
            return CompanyResult(company.name, tuple(results))

        results = [self._run_announcements(company, page, batch_number)]
        for category in (
            CATEGORY_PRESENTATION,
            CATEGORY_CONCALL,
            CATEGORY_SHAREHOLDING,
        ):
            results.append(
                self._run_documents(company, page, category, batch_number)
            )
        return CompanyResult(company.name, tuple(results))

    def _run_announcements(
        self,
        company: StockCompany,
        page: object,
        batch_number: int,
    ) -> CategoryResult:
        downloaded = skipped = existing = failed = 0
        errors: list[str] = []
        rule_counts: dict[str, int] = {}
        try:
            announcements = self._source.discover_announcements(company, page)
        except Exception as exc:
            reason = str(exc) or type(exc).__name__
            self._status_log.log_stock(
                batch_number,
                company.name,
                CATEGORY_ANNOUNCEMENT,
                "FAILED",
                reason=reason,
            )
            return CategoryResult(
                CATEGORY_ANNOUNCEMENT, "FAILED", failed=1, reason=reason
            )

        for announcement in announcements:
            decision = evaluate_announcement(
                self._rules, announcement.title, announcement.category
            )
            rule_counts[decision.rule] = (
                rule_counts.get(decision.rule, 0) + 1
            )
            if not self._should_download(announcement, decision, rule_counts):
                skipped += 1
                continue
            if not announcement.attachments:
                message = "missing attachment URL"
                failed += 1
                errors.append(message)
                self._status_log.log_event(
                    batch_number,
                    company.name,
                    "MISSING_ATTACHMENT",
                    "FAILED",
                    doc_type=CATEGORY_ANNOUNCEMENT,
                    reason=f"{announcement.title}: {message}",
                )
                continue
            download_type = f"announcement_{decision.rule}"
            for attachment in announcement.attachments:
                original = build_original_name(
                    attachment.file_name,
                    f"{announcement.title} {announcement.category}",
                    "",
                    attachment.url,
                )
                self._listener.files_found(company.name, 1)
                self._listener.file_started(company.name, original)
                try:
                    data = self._client.download(attachment.url)  # type: ignore[attr-defined]
                    if not data:
                        raise ValueError("empty file")
                    result = self._store.save(
                        company.name,
                        download_type,
                        original,
                        data,
                        source_url=attachment.url,
                    )
                    if result.status == STATUS_DOWNLOADED:
                        downloaded += 1
                    else:
                        existing += 1
                    self._listener.file_saved(
                        company.name, result.status
                    )
                except Exception as exc:
                    message = str(exc) or type(exc).__name__
                    failed += 1
                    self._listener.file_failed(company.name)
                    errors.append(message)
                    self._status_log.log_event(
                        batch_number,
                        company.name,
                        "DOWNLOAD_FAILED",
                        "FAILED",
                        doc_type=CATEGORY_ANNOUNCEMENT,
                        reason=f"{attachment.url}: {message}",
                    )

        return self._finish_category(
            company.name,
            batch_number,
            CATEGORY_ANNOUNCEMENT,
            downloaded=downloaded,
            skipped=skipped,
            existing=existing,
            failed=failed,
            errors=errors,
            rules=rule_counts,
        )

    def _should_download(
        self,
        announcement: Announcement,
        decision: FilterDecision,
        rule_counts: dict[str, int],
    ) -> bool:
        if decision.action != ACTION_DOWNLOAD:
            return False
        if not _within_lookback(
            announcement.published_at, self._lookback_days, self._now
        ):
            rule_counts["lookback"] = rule_counts.get("lookback", 0) + 1
            return False
        return True

    def _run_documents(
        self,
        company: StockCompany,
        page: object,
        category: str,
        batch_number: int,
    ) -> CategoryResult:
        downloaded = skipped = existing = failed = 0
        errors: list[str] = []
        download_type = DOWNLOAD_TYPES[category]
        try:
            documents = self._source.discover_documents(
                company, category, page
            )
        except Exception as exc:
            reason = str(exc) or type(exc).__name__
            self._status_log.log_stock(
                batch_number,
                company.name,
                category,
                "FAILED",
                reason=reason,
            )
            return CategoryResult(
                category, "FAILED", failed=1, reason=reason
            )

        self._listener.files_found(company.name, len(documents))
        for document in documents:
            if category in (CATEGORY_PRESENTATION, CATEGORY_CONCALL) and (
                not _within_quarter_lookback(
                    document.reporting_period,
                    document.published_at,
                    self._document_lookback_quarters,
                    self._now,
                )
            ):
                skipped += 1
                continue
            original = build_original_name(
                document.file_name,
                document.title,
                document.reporting_period,
                document.url,
            )
            self._listener.file_started(company.name, original)
            try:
                data = self._client.download(document.url)  # type: ignore[attr-defined]
                if not data:
                    raise ValueError("empty file")
                result = self._store.save(
                    company.name,
                    download_type,
                    original,
                    data,
                    source_url=document.url,
                )
                if result.status == STATUS_DOWNLOADED:
                    downloaded += 1
                else:
                    existing += 1
                self._listener.file_saved(company.name, result.status)
            except Exception as exc:
                message = str(exc) or type(exc).__name__
                failed += 1
                self._listener.file_failed(company.name)
                errors.append(message)
                self._status_log.log_event(
                    batch_number,
                    company.name,
                    "DOWNLOAD_FAILED",
                    "FAILED",
                    doc_type=category,
                    reason=f"{document.url}: {message}",
                )

        return self._finish_category(
            company.name,
            batch_number,
            category,
            downloaded=downloaded,
            skipped=skipped,
            existing=existing,
            failed=failed,
            errors=errors,
            published_at=documents[0].published_at if documents else "",
            reporting_period=(
                documents[0].reporting_period if documents else ""
            ),
        )

    def _finish_category(
        self,
        stock: str,
        batch_number: int,
        category: str,
        *,
        downloaded: int,
        failed: int,
        errors: list[str],
        skipped: int = 0,
        existing: int = 0,
        rules: dict[str, int] | None = None,
        published_at: str = "",
        reporting_period: str = "",
    ) -> CategoryResult:
        status = "FAILED" if failed else "SUCCESS"
        reason = "; ".join(dict.fromkeys(errors))[:500]
        self._status_log.log_stock(
            batch_number,
            stock,
            category,
            status,
            downloaded=downloaded,
            skipped=skipped,
            existing=existing,
            reason=reason,
            rules=rules,
            published_at=published_at,
            reporting_period=reporting_period,
        )
        if failed:
            logger.warning(
                "download: (%s) %s finished with %d failure(s): %s",
                stock,
                category,
                failed,
                reason,
            )
        return CategoryResult(
            category,
            status,
            downloaded=downloaded,
            skipped=skipped,
            existing=existing,
            failed=failed,
            reason=reason,
            rules=dict(rules or {}),
        )
