"""Run stock downloads in bounded batches, in parallel across companies."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import datetime

from signalfeed.clients.screener import ScreenerClient
from signalfeed.config import ExecutionConfig, StockDownloadConfig
from signalfeed.models import StockCompany
from signalfeed.persistence.batch_log import BatchStatusLog
from signalfeed.persistence.company_store import CompanyDocumentStore
from signalfeed.services.announcement_rules import load_announcement_rules
from signalfeed.services.company_download import (
    CompanyDownloader,
    CompanyResult,
)
from signalfeed.services.download_progress import (
    DownloadProgressListener,
    NullDownloadProgress,
)
from signalfeed.services.stock_universe import (
    load_stock_specs,
    resolve_stocks,
)
from signalfeed.sources.screener import ScreenerSource

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class CycleResult:
    batches: int
    stocks: int
    failed_categories: int
    results: tuple[CompanyResult, ...]


def _chunks(
    companies: list[StockCompany], size: int
) -> list[list[StockCompany]]:
    return [
        companies[index : index + size]
        for index in range(0, len(companies), size)
    ]


def _run_safe(
    downloader: CompanyDownloader,
    company: StockCompany,
    batch_number: int,
    status_log: BatchStatusLog,
) -> CompanyResult:
    try:
        return downloader.run(company, batch_number)
    except Exception as exc:
        reason = str(exc) or type(exc).__name__
        logger.exception("download: (%s) company job failed", company.name)
        status_log.log_event(
            batch_number,
            company.name,
            "COMPANY_ERROR",
            "FAILED",
            doc_type="COMPANY",
            reason=reason,
        )
        return CompanyResult(company.name, ())


def _download_summary(results: list[CompanyResult]) -> tuple[int, int]:
    downloaded = 0
    failed = 0
    for result in results:
        for category in result.categories:
            downloaded += category.downloaded
            failed += category.failed
    return downloaded, failed


def run_download_cycle(
    stock_config: StockDownloadConfig,
    execution: ExecutionConfig,
    *,
    client: object | None = None,
    now: datetime | None = None,
    listener: DownloadProgressListener | None = None,
) -> CycleResult:
    """Load the stock list, resolve it, and download in batches."""
    progress = listener or NullDownloadProgress()
    if client is None:
        client = ScreenerClient(
            stock_config.api_base,
            timeout=stock_config.request_timeout_seconds,
            max_retries=stock_config.max_retries,
            retry_backoff_seconds=stock_config.retry_backoff_seconds,
            requests_per_minute=stock_config.requests_per_minute,
        )
    status_log = BatchStatusLog(stock_config.status_log)
    specs = load_stock_specs(stock_config.stocks_file)
    companies, unresolved = resolve_stocks(specs, client)  # type: ignore[arg-type]
    for label, reason in unresolved:
        logger.warning("download: unresolved stock %s: %s", label, reason)
        status_log.log_event(
            0,
            label,
            "UNRESOLVED_STOCK",
            "FAILED",
            doc_type="STOCK",
            reason=reason,
        )
    rules = load_announcement_rules(stock_config.rules_file)
    store = CompanyDocumentStore(stock_config.data_dir)
    source = ScreenerSource(client)  # type: ignore[arg-type]
    downloader = CompanyDownloader(
        source,
        client,
        rules,
        store,
        status_log,
        lookback_days=stock_config.lookback_days,
        document_lookback_quarters=stock_config.document_lookback_quarters,
        now=now,
        listener=progress,
    )

    batch_size = max(1, execution.batch_size)
    batches = _chunks(companies, batch_size)
    progress.cycle_started(len(companies), len(batches), len(unresolved))
    logger.info(
        "download cycle: %d stock(s), %d batch(es), batch size %d",
        len(companies),
        len(batches),
        batch_size,
    )
    all_results: list[CompanyResult] = []
    for batch_number, batch in enumerate(batches, start=1):
        names = [company.name for company in batch]
        status_log.log_batch(
            batch_number, "START", names, status="STARTED"
        )
        logger.info(
            "download batch %d start: %s",
            batch_number,
            ", ".join(names),
        )
        batch_results: list[CompanyResult] = []
        parallel = execution.parallel_processing and len(batch) > 1
        if parallel:
            workers = min(batch_size, len(batch))
            with ThreadPoolExecutor(
                max_workers=workers, thread_name_prefix="stock-download"
            ) as pool:
                futures = {
                    pool.submit(
                        _run_safe,
                        downloader,
                        company,
                        batch_number,
                        status_log,
                    ): company
                    for company in batch
                }
                for future in as_completed(futures):
                    batch_results.append(future.result())
        else:
            for company in batch:
                batch_results.append(
                    _run_safe(
                        downloader, company, batch_number, status_log
                    )
                )
        downloaded, failed_files = _download_summary(batch_results)
        failed_stocks = sum(
            1 for result in batch_results if result.failed
        )
        status = "SUCCESS" if failed_stocks == 0 and failed_files == 0 else "FAILED"
        status_log.log_batch(
            batch_number,
            "COMPLETE",
            names,
            status=status,
            downloaded=downloaded,
            failed=failed_files,
        )
        logger.info(
            "download batch %d complete: %d downloaded, %d failure(s)",
            batch_number,
            downloaded,
            failed_files,
        )
        all_results.extend(batch_results)

    failed_categories = sum(
        1
        for result in all_results
        for category in result.categories
        if category.status != "SUCCESS"
    )
    return CycleResult(
        batches=len(batches),
        stocks=len(companies),
        failed_categories=failed_categories,
        results=tuple(all_results),
    )
