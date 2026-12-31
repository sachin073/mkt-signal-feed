"""Command line entry point: python -m signalfeed <command>."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
import time
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path

from signalfeed import __version__
from signalfeed.clients.screener import ScreenerClient, ScreenerError
from signalfeed.clients.telegram import TelegramApiError, TelegramBotClient
from signalfeed.clients.twitter import TwitterApiClient, TwitterApiError
from signalfeed.config import (
    AppConfig,
    ConfigError,
    DEFAULT_CONFIG_PATH,
    load_config,
)
from rich import box
from rich.console import Console
from rich.panel import Panel

from signalfeed.controllers.dashboard import Dashboard
from signalfeed.logs import setup_logging
from signalfeed.models import RawPost
from signalfeed.persistence.store import Store
from signalfeed.services.batch_download import run_download_cycle
from signalfeed.services.cleanup import clean_data
from signalfeed.services.company_ocr import run_company_ocr
from signalfeed.services.deliver import select_unsent_posts, send_digest
from signalfeed.services.digest import (
    DigestMessage,
    build_digest,
    media_label,
    title_and_description,
)
from signalfeed.services.download_scheduler import (
    DownloadScheduler,
    start_download_scheduler,
)
from signalfeed.services.ignored_posts import (
    apply_ignore_rule,
    send_ignored_headers,
)
from signalfeed.services.ingest import poll_once
from signalfeed.services.ocr import run_ocr
from signalfeed.services.poll_scheduler import PollScheduler
from signalfeed.services.process_worker import ProcessWorker
from signalfeed.sources.telegram import TelegramBotSource
from signalfeed.sources.twitter import TwitterUserSource

logger = logging.getLogger(__name__)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="signalfeed",
        description="Read Telegram channel posts and build a short digest.",
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="Path to config.toml (default: config.toml)",
    )
    parser.add_argument(
        "--version", action="version", version=f"%(prog)s {__version__}"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)
    subparsers.add_parser(
        "poll", help="Fetch new channel posts and save them to the database."
    )
    digest_parser = subparsers.add_parser(
        "digest", help="Build the digest text and print it. Does not send."
    )
    digest_parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print kept items with their source link. No send.",
    )
    digest_parser.add_argument(
        "--max-messages",
        type=int,
        default=None,
        help="Maximum digest messages (default: digest.max_messages).",
    )
    ocr_parser = subparsers.add_parser(
        "ocr",
        help="Download PDF and image posts and extract their text with Docling.",
    )
    ocr_parser.add_argument(
        "--force",
        action="store_true",
        help="Process all media posts again, even those with OCR text.",
    )
    send_parser = subparsers.add_parser(
        "send", help="Send the digest of new posts to the target channel."
    )
    send_parser.add_argument(
        "--max-messages",
        type=int,
        default=None,
        help="Maximum digest messages (default: digest.max_messages).",
    )
    download_parser = subparsers.add_parser(
        "download",
        help="Download stock announcements, presentations, concalls and shareholding files.",
    )
    download_parser.add_argument(
        "--once",
        action="store_true",
        help="Run one download cycle and exit instead of scheduling hourly.",
    )
    clean_parser = subparsers.add_parser(
        "clean",
        help="Delete stored data for a fresh run (posts, media, downloads, logs).",
    )
    clean_parser.add_argument(
        "--yes",
        action="store_true",
        help="Confirm the delete. Without it the command lists files only.",
    )
    subparsers.add_parser(
        "run",
        help=(
            "Poll Telegram/X on a schedule and run stock downloads in "
            "parallel."
        ),
    )
    return parser


def _pipeline_steps(config: AppConfig) -> tuple[tuple[str, bool], ...]:
    ocr = config.ocr
    return (
        ("Docling", True),
        ("Quality gate", ocr.quality.enabled),
        ("Local VLM", ocr.fallback_local.enabled),
        ("Google", ocr.fallback_google.enabled),
        ("LlamaParse", ocr.fallback_llamaparse.enabled),
        ("Cloud VLM", ocr.fallback_cloud.enabled),
        ("Manual review", True),
    )


def _make_dashboard(config: AppConfig) -> Dashboard:
    return Dashboard(pipeline=_pipeline_steps(config))


def _poll_sources(config: AppConfig) -> tuple[int, int, list[RawPost]]:
    total_fetched = 0
    total_saved = 0
    new_posts: list[RawPost] = []
    with Store(config.storage.data_dir) as store:
        client = TelegramBotClient(
            config.telegram.bot_token, config.telegram.api_base
        )
        source = TelegramBotSource(client, store)
        result = poll_once(source, store)
        total_fetched += result.fetched
        total_saved += result.saved
        new_posts.extend(result.posts)
        if config.twitter.enabled:
            twitter_client = TwitterApiClient(
                config.twitter.bearer_token, config.twitter.api_base
            )
            twitter_source = TwitterUserSource(
                twitter_client,
                store,
                config.twitter.users,
                max_results=config.twitter.max_results,
            )
            twitter_result = poll_once(twitter_source, store)
            total_fetched += twitter_result.fetched
            total_saved += twitter_result.saved
            new_posts.extend(twitter_result.posts)
    return total_fetched, total_saved, new_posts


def _post_labels(posts: Sequence[RawPost], limit: int = 3) -> tuple[str, ...]:
    labels: list[str] = []
    for post in posts[:limit]:
        title, _ = title_and_description(post)
        labels.append(title or media_label(post) or post.channel)
    return tuple(labels)


def _cmd_poll(config_path: str) -> int:
    config = load_config(config_path)
    dashboard = _make_dashboard(config)
    dashboard.telegram_status("polling")
    fetched, saved, new_posts = _poll_sources(config)
    dashboard.telegram_polled(fetched, saved, _post_labels(new_posts))
    dashboard.print_once()
    return 0


def _apply_ignore(config: AppConfig):
    with Store(config.storage.data_dir) as store:
        return apply_ignore_rule(store, config.ignored)


def _build_digest_text(
    config: AppConfig,
    max_messages: int | None = None,
    *,
    all_posts: bool = True,
) -> tuple[str, list[DigestMessage]]:
    _apply_ignore(config)
    with Store(config.storage.data_dir) as store:
        # The digest command shows every unsent post in the DB.
        # The run dashboard uses the same selection as send.
        posts = select_unsent_posts(
            store, config.digest, all_posts=all_posts
        )
        reports = store.list_ocr_reports()
    limit = max_messages if max_messages else config.digest.max_messages
    messages = build_digest(posts, max_messages=limit, reports=reports)
    if not messages:
        logger.info("digest: no unsent posts")
        return "", []
    logger.info("digest: %d unsent post(s)", len(posts))
    return "\n\n".join(message.text for message in messages), messages


def _cmd_digest(config_path: str, max_messages: int | None = None) -> int:
    config = load_config(config_path)
    dashboard = _make_dashboard(config)
    dashboard.digest_status("building")
    text, digest_messages = _build_digest_text(config, max_messages=max_messages)
    dashboard.digest_built(digest_messages)
    ignored = _apply_ignore(config)
    dashboard.ignored_updated(
        ignored.moved,
        ignored.flagged,
        ignored.total_ignored,
        details=ignored.details,
    )
    dashboard.print_once()
    console = Console()
    if not text:
        console.print(Panel("digest: no new posts", box=box.ROUNDED))
        return 0
    console.print(
        Panel(text, title="Digest report", box=box.ROUNDED, border_style="yellow")
    )
    return 0


def _run_company_ocr(config: AppConfig, progress: object | None = None):
    data_dir = Path(config.storage.data_dir)
    return run_company_ocr(
        config.stocks.data_dir,
        report_dir=data_dir / "reports",
        review_path=data_dir / "company_review_queue.jsonl",
        page_workers=config.ocr.page_workers,
        quality=config.ocr.quality,
        fallback_local=config.ocr.fallback_local,
        fallback_llamaparse=config.ocr.fallback_llamaparse,
        fallback_google=config.ocr.fallback_google,
        fallback_cloud=config.ocr.fallback_cloud,
        progress=progress,
    )


def _run_telegram_ocr(config: AppConfig, *, force: bool = False):
    with Store(config.storage.data_dir) as store:
        client = TelegramBotClient(
            config.telegram.bot_token, config.telegram.api_base
        )
        return run_ocr(
            store,
            client,
            config.ocr.media_dir,
            force=force,
            page_workers=config.ocr.page_workers,
            quality=config.ocr.quality,
            fallback_local=config.ocr.fallback_local,
            fallback_llamaparse=config.ocr.fallback_llamaparse,
            fallback_google=config.ocr.fallback_google,
            fallback_cloud=config.ocr.fallback_cloud,
        )


def _print_ocr_result(result, company_result=None) -> None:
    for line in result.lines:
        print(line)
    print(
        f"ocr done: processed {result.processed}, failed {result.failed}, "
        f"manual review pages {result.review}, "
        f"error calls {result.failed_calls}"
    )
    if company_result is not None:
        for line in company_result.lines:
            print(line)
        print(
            f"company ocr done: processed {company_result.processed}, "
            f"failed {company_result.failed}, manual review pages "
            f"{company_result.review}, skipped {company_result.skipped}, "
            f"error calls {company_result.failed_calls}"
        )


def _cmd_ocr(config_path: str, force: bool = False) -> int:
    # Fetch new posts first, so OCR can process posts that just arrived.
    config = load_config(config_path)
    dashboard = _make_dashboard(config)
    dashboard.telegram_status("polling")
    fetched, saved, new_posts = _poll_sources(config)
    dashboard.telegram_polled(fetched, saved, _post_labels(new_posts))
    if not config.ocr.enabled:
        dashboard.ocr_disabled()
        dashboard.print_once()
        return 0
    dashboard.ocr_status("running")
    result = _run_telegram_ocr(config, force=force)
    dashboard.telegram_ocr_finished(result)
    ignored = _apply_ignore(config)
    dashboard.ignored_updated(
        ignored.moved,
        ignored.flagged,
        ignored.total_ignored,
        details=ignored.details,
    )
    company_result = _run_company_ocr(config, progress=dashboard.progress)
    dashboard.company_ocr_finished(company_result)
    dashboard.print_once()
    print(
        f"ocr done: processed {result.processed}, failed {result.failed}, "
        f"manual review pages {result.review}, error calls {result.failed_calls}"
    )
    print(
        f"company ocr done: processed {company_result.processed}, "
        f"failed {company_result.failed}, manual review pages "
        f"{company_result.review}, skipped {company_result.skipped}, "
        f"error calls {company_result.failed_calls}"
    )
    return 1 if result.failed else 0


def _send_ignored(config: AppConfig):
    client = TelegramBotClient(
        config.telegram.bot_token, config.telegram.api_base
    )
    return send_ignored_headers(client, config.ignored)


def _send_now(config: AppConfig, max_messages: int | None = None):
    _apply_ignore(config)
    with Store(config.storage.data_dir) as store:
        client = TelegramBotClient(
            config.telegram.bot_token, config.telegram.api_base
        )
        return send_digest(
            store, client, config.digest, max_messages=max_messages
        )


def _cmd_send(config_path: str, max_messages: int | None = None) -> int:
    config = load_config(config_path)
    dashboard = _make_dashboard(config)
    dashboard.send_status("sending")
    try:
        result = _send_now(config, max_messages=max_messages)
    except ConfigError as exc:
        dashboard.send_failed(str(exc))
        dashboard.print_once()
        return 1
    dashboard.send_finished(result.items, result.messages)
    ignored_result = _send_ignored(config)
    ignored = _apply_ignore(config)
    dashboard.ignored_updated(
        ignored.moved,
        ignored.flagged,
        ignored.total_ignored,
        ignored_result.items,
        details=ignored.details,
    )
    dashboard.print_once()
    return 0


def _make_download_cycle(
    config: AppConfig, dashboard: Dashboard | None = None
) -> Callable[[], None]:
    def run_cycle() -> None:
        if dashboard is not None:
            dashboard.download_started()
        client = ScreenerClient(
            config.stocks.api_base,
            timeout=config.stocks.request_timeout_seconds,
            max_retries=config.stocks.max_retries,
            retry_backoff_seconds=config.stocks.retry_backoff_seconds,
            requests_per_minute=config.stocks.requests_per_minute,
        )
        try:
            result = run_download_cycle(
                config.stocks,
                config.execution,
                client=client,
                listener=dashboard,
            )
        except (OSError, ScreenerError) as exc:
            if dashboard is not None:
                dashboard.download_failed(str(exc))
            raise
        if dashboard is not None:
            dashboard.download_done(result)
        else:
            print(
                f"download cycle: {result.stocks} stock(s) in "
                f"{result.batches} batch(es), "
                f"{result.failed_categories} failed category(ies)"
            )
        if config.ocr.enabled:
            if dashboard is not None:
                dashboard.ocr_status("running")
            company_result = _run_company_ocr(
                config,
                progress=dashboard.progress if dashboard is not None else None,
            )
            if dashboard is not None:
                dashboard.company_ocr_finished(company_result)
            else:
                for line in company_result.lines:
                    print(line)
                print(
                    f"company ocr done: processed {company_result.processed}, "
                    f"failed {company_result.failed}, manual review pages "
                    f"{company_result.review}, skipped {company_result.skipped}, "
                    f"error calls {company_result.failed_calls}"
                )

    return run_cycle


def _run_schedulers_until_stop(
    schedulers: Sequence[DownloadScheduler | PollScheduler],
) -> None:
    stop = threading.Event()
    signals_seen = 0

    def handle_stop(signum: int, frame: object) -> None:
        nonlocal signals_seen
        signals_seen += 1
        if signals_seen >= 2:
            # A running OCR page can hold the process open. Exit at once.
            logger.warning("run: second stop signal %s, exit now", signum)
            os._exit(130)
        logger.info("run: shutdown signal %s", signum)
        stop.set()
        for scheduler in schedulers:
            scheduler.request_stop()

    previous_handlers: dict[int, object] = {}
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            previous_handlers[sig] = signal.signal(sig, handle_stop)
        except (ValueError, OSError):
            pass
    try:
        while not stop.wait(0.5):
            if not any(scheduler.is_running for scheduler in schedulers):
                break
    except KeyboardInterrupt:
        stop.set()
    finally:
        for scheduler in schedulers:
            scheduler.stop(timeout=10)
        for sig, handler in previous_handlers.items():
            try:
                signal.signal(sig, handler)  # type: ignore[arg-type]
            except (ValueError, OSError):
                pass


def _cmd_download(config_path: str, once: bool = False) -> int:
    config = load_config(config_path)
    if not config.stocks.enabled:
        print("download: disabled in config")
        return 0

    dashboard = _make_dashboard(config)
    run_cycle = _make_download_cycle(config, dashboard)

    if once:
        try:
            run_cycle()
        except (OSError, ScreenerError, ConfigError) as exc:
            logger.error("download: %s", exc)
            dashboard.download_failed(str(exc))
            dashboard.print_once()
            return 1
        dashboard.print_once()
        return 0

    dashboard.start()
    scheduler = start_download_scheduler(
        run_cycle,
        interval_minutes=config.download_scheduler.interval_minutes,
        run_on_startup=config.download_scheduler.run_on_startup,
        on_next_run=dashboard.download_next_run,
    )
    try:
        _run_schedulers_until_stop([scheduler])
    finally:
        dashboard.stop()
        dashboard.print_once()
    return 0


def _send_burst(config: AppConfig, dashboard: Dashboard) -> None:
    """Send unsent posts in batches until none are left.

    Each send takes up to digest.max_items posts and digest.max_messages
    messages. The leftover posts go in the next batch. When no unsent
    posts are left, the burst stops and keeps the last digest on screen.
    """
    total_items = 0
    total_messages = 0
    while True:
        try:
            text, digest_messages = _build_digest_text(
                config, all_posts=False
            )
        except Exception as exc:
            logger.error("digest failed: %s", exc)
            dashboard.digest_failed(str(exc))
            return
        if not digest_messages:
            if total_items == 0:
                dashboard.digest_built(digest_messages)
            return
        dashboard.digest_built(digest_messages)
        dashboard.send_status("sending")
        try:
            result = _send_now(config)
            ignored_sent = _send_ignored(config)
        except Exception as exc:
            logger.error("send failed: %s", exc)
            dashboard.send_failed(str(exc))
            return
        total_items += result.items
        total_messages += result.messages
        dashboard.send_finished(total_items, total_messages)
        ignored = _apply_ignore(config)
        dashboard.ignored_updated(
            ignored.moved,
            ignored.flagged,
            ignored.total_ignored,
            ignored_sent.items,
            details=ignored.details,
        )
        if result.items == 0:
            return


def _make_poll_runner(
    config_path: str,
    dashboard: Dashboard | None,
    worker: ProcessWorker,
) -> Callable[[], None]:
    """Poll Telegram/X, show the new posts, and wake the process worker.

    The poll returns right after the fetch, so a slow OCR step does not
    delay the next poll.
    """

    def run_poll() -> None:
        if dashboard is None:
            if _cmd_poll(config_path) != 0:
                return
            worker.trigger(fresh=True)
            return
        dashboard.telegram_status("polling")
        config = load_config(config_path)
        fetched, saved, new_posts = _poll_sources(config)
        dashboard.telegram_polled(fetched, saved, _post_labels(new_posts))
        worker.trigger(fresh=saved > 0)

    return run_poll


def _make_process_runner(
    config_path: str, dashboard: Dashboard | None = None
) -> Callable[[bool], None]:
    """One process cycle: Telegram OCR, then digest and send.

    A new post or a finished OCR run sends right away, so a post goes out
    in the same poll cycle. With no new work, digest and send run every
    digest_interval_minutes.
    """
    next_digest_at = 0.0

    def run_process(fresh: bool = False) -> None:
        nonlocal next_digest_at
        config = load_config(config_path)
        processed = 0
        if not config.ocr.enabled:
            if dashboard is not None:
                dashboard.ocr_disabled()
            else:
                print("ocr done: disabled in config")
        else:
            if dashboard is not None:
                dashboard.ocr_status("running telegram OCR")
            result = _run_telegram_ocr(config)
            processed = result.processed
            if dashboard is not None:
                dashboard.telegram_ocr_finished(result)
            else:
                _print_ocr_result(result)
            ignored = _apply_ignore(config)
            if dashboard is not None:
                dashboard.ignored_updated(
                    ignored.moved,
                    ignored.flagged,
                    ignored.total_ignored,
                    details=ignored.details,
                )
        now = time.monotonic()
        if not fresh and processed == 0 and now < next_digest_at:
            return
        if dashboard is None:
            _cmd_digest(config_path)
            _cmd_send(config_path)
        else:
            _send_burst(config, dashboard)
        digest_seconds = config.schedule.digest_interval_minutes * 60
        next_digest_at = now + digest_seconds
        if dashboard is not None:
            dashboard.digest_next_run(
                datetime.now() + timedelta(seconds=digest_seconds)
            )

    return run_process


def _cmd_run(config_path: str) -> int:
    config = load_config(config_path)
    dashboard = _make_dashboard(config)
    dashboard.start()
    worker = ProcessWorker(_make_process_runner(config_path, dashboard))
    worker.start()
    poll_scheduler = PollScheduler(
        _make_poll_runner(config_path, dashboard, worker),
        interval_seconds=config.schedule.poll_interval_seconds,
        on_next_run=dashboard.telegram_next_run,
    )
    schedulers: list[DownloadScheduler | PollScheduler] = [poll_scheduler]
    if config.stocks.enabled:
        download_scheduler = start_download_scheduler(
            _make_download_cycle(config, dashboard),
            interval_minutes=config.download_scheduler.interval_minutes,
            run_on_startup=config.download_scheduler.run_on_startup,
            on_next_run=dashboard.download_next_run,
        )
        schedulers.append(download_scheduler)
    poll_scheduler.start()
    logger.info(
        "run: poll every %d s, download scheduler %s",
        config.schedule.poll_interval_seconds,
        "on" if config.stocks.enabled else "off",
    )
    try:
        _run_schedulers_until_stop(schedulers)
    finally:
        worker.stop(timeout=10)
        dashboard.stop()
        dashboard.print_once()
    return 0


def _cmd_clean(config_path: str, yes: bool = False) -> int:
    config = load_config(config_path)
    if not yes:
        print(
            "clean removes data/store, Telegram media, ignored files, "
            "Screener downloads, the batch status log and empties "
            "data/signalfeed.log."
        )
        print("Run 'clean --yes' to delete. Nothing was deleted.")
        return 0
    result = clean_data(config)
    print(f"clean done: removed {len(result.removed)} item(s)")
    if result.kept_log:
        print(f"emptied log file: {result.kept_log}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    setup_logging()
    logger.info("command: %s", args.command)
    try:
        if args.command == "poll":
            return _cmd_poll(args.config)
        if args.command == "digest":
            return _cmd_digest(args.config, max_messages=args.max_messages)
        if args.command == "ocr":
            return _cmd_ocr(args.config, force=args.force)
        if args.command == "send":
            return _cmd_send(args.config, max_messages=args.max_messages)
        if args.command == "download":
            return _cmd_download(args.config, once=args.once)
        if args.command == "clean":
            return _cmd_clean(args.config, yes=args.yes)
        if args.command == "run":
            return _cmd_run(args.config)
    except (
        ConfigError,
        ScreenerError,
        TelegramApiError,
        TwitterApiError,
    ) as exc:
        logger.error("%s", exc)
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(f"error: command '{args.command}' is not implemented yet", file=sys.stderr)
    return 1
