"""Command line entry point: python -m signalfeed <command>."""

from __future__ import annotations

import argparse
import logging
import signal
import sys
import threading
from collections.abc import Callable, Sequence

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
from signalfeed.logs import setup_logging
from signalfeed.persistence.store import Store
from signalfeed.services.batch_download import run_download_cycle
from signalfeed.services.deliver import select_unsent_posts, send_digest
from signalfeed.services.digest import build_digest
from signalfeed.services.download_scheduler import (
    DownloadScheduler,
    start_download_scheduler,
)
from signalfeed.services.ingest import poll_once
from signalfeed.services.ocr import run_ocr
from signalfeed.services.poll_scheduler import PollScheduler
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
    subparsers.add_parser(
        "run",
        help=(
            "Poll Telegram/X on a schedule and run stock downloads in "
            "parallel."
        ),
    )
    return parser


def _cmd_poll(config_path: str) -> int:
    config = load_config(config_path)
    total_fetched = 0
    total_saved = 0
    with Store(config.storage.data_dir) as store:
        client = TelegramBotClient(
            config.telegram.bot_token, config.telegram.api_base
        )
        source = TelegramBotSource(client, store)
        result = poll_once(source, store)
        total_fetched += result.fetched
        total_saved += result.saved
        print(
            f"poll [telegram]: fetched {result.fetched}, "
            f"saved {result.saved} new"
        )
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
            print(
                f"poll [twitter]: fetched {twitter_result.fetched}, "
                f"saved {twitter_result.saved} new"
            )
    print(
        f"poll done: fetched {total_fetched}, saved {total_saved} new"
    )
    return 0


def _cmd_digest(config_path: str, max_messages: int | None = None) -> int:
    config = load_config(config_path)
    with Store(config.storage.data_dir) as store:
        # Show every unsent post in the DB, no time window or item limit.
        posts = select_unsent_posts(store, config.digest, all_posts=True)
        reports = store.list_ocr_reports()
    limit = max_messages if max_messages else config.digest.max_messages
    messages = build_digest(posts, max_messages=limit, reports=reports)
    if not messages:
        logger.info("digest: no unsent posts")
        print("digest: no new posts")
        return 0
    logger.info("digest: %d unsent post(s)", len(posts))
    print("\n\n".join(message.text for message in messages))
    return 0


def _cmd_ocr(config_path: str, force: bool = False) -> int:
    # Fetch new posts first, so OCR can process posts that just arrived.
    poll_rc = _cmd_poll(config_path)
    if poll_rc != 0:
        return poll_rc
    config = load_config(config_path)
    if not config.ocr.enabled:
        print("ocr done: disabled in config")
        return 0
    with Store(config.storage.data_dir) as store:
        client = TelegramBotClient(config.telegram.bot_token, config.telegram.api_base)
        result = run_ocr(
            store,
            client,
            config.ocr.media_dir,
            force=force,
            page_workers=config.ocr.page_workers,
            quality=config.ocr.quality,
            fallback_local=config.ocr.fallback_local,
            fallback_cloud=config.ocr.fallback_cloud,
        )
    for line in result.lines:
        print(line)
    print(
        f"ocr done: processed {result.processed}, failed {result.failed}, "
        f"manual review pages {result.review}"
    )
    return 1 if result.failed else 0


def _cmd_send(config_path: str, max_messages: int | None = None) -> int:
    config = load_config(config_path)
    with Store(config.storage.data_dir) as store:
        client = TelegramBotClient(config.telegram.bot_token, config.telegram.api_base)
        result = send_digest(
            store, client, config.digest, max_messages=max_messages
        )
    if result.items == 0:
        print("send done: nothing new")
    else:
        print(
            f"send done: sent {result.items} items in {result.messages} message(s)"
        )
    return 0


def _make_download_cycle(config: AppConfig) -> Callable[[], None]:
    def run_cycle() -> None:
        client = ScreenerClient(
            config.stocks.api_base,
            timeout=config.stocks.request_timeout_seconds,
            max_retries=config.stocks.max_retries,
            retry_backoff_seconds=config.stocks.retry_backoff_seconds,
            requests_per_minute=config.stocks.requests_per_minute,
        )
        result = run_download_cycle(
            config.stocks, config.execution, client=client
        )
        print(
            f"download cycle: {result.stocks} stock(s) in "
            f"{result.batches} batch(es), "
            f"{result.failed_categories} failed category(ies)"
        )

    return run_cycle


def _run_schedulers_until_stop(
    schedulers: Sequence[DownloadScheduler | PollScheduler],
) -> None:
    stop = threading.Event()

    def handle_stop(signum: int, frame: object) -> None:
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

    run_cycle = _make_download_cycle(config)

    if once:
        try:
            run_cycle()
        except (OSError, ScreenerError, ConfigError) as exc:
            logger.error("download: %s", exc)
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    scheduler = start_download_scheduler(
        run_cycle,
        interval_minutes=config.download_scheduler.interval_minutes,
        run_on_startup=config.download_scheduler.run_on_startup,
    )
    _run_schedulers_until_stop([scheduler])
    return 0


def _cmd_run(config_path: str) -> int:
    config = load_config(config_path)
    poll_scheduler = PollScheduler(
        lambda: _cmd_poll(config_path),
        interval_seconds=config.schedule.poll_interval_seconds,
    )
    schedulers: list[DownloadScheduler | PollScheduler] = [poll_scheduler]
    if config.stocks.enabled:
        download_scheduler = start_download_scheduler(
            _make_download_cycle(config),
            interval_minutes=config.download_scheduler.interval_minutes,
            run_on_startup=config.download_scheduler.run_on_startup,
        )
        schedulers.append(download_scheduler)
    poll_scheduler.start()
    logger.info(
        "run: poll every %d s, download scheduler %s",
        config.schedule.poll_interval_seconds,
        "on" if config.stocks.enabled else "off",
    )
    _run_schedulers_until_stop(schedulers)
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
