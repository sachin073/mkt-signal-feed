"""Load settings from config.toml and secrets from the environment."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

DEFAULT_CONFIG_PATH = Path("config.toml")
DEFAULT_ENV_PATH = Path(".env")
TOKEN_ENV_VAR = "TELEGRAM_BOT_TOKEN"
TWITTER_TOKEN_ENV_VAR = "TWITTER_BEARER_TOKEN"
DEFAULT_API_BASE = "https://api.telegram.org"
DEFAULT_TWITTER_API_BASE = "https://api.x.com/2"


class ConfigError(RuntimeError):
    """Raised when config or secrets are missing or invalid."""


@dataclass(frozen=True, slots=True)
class TelegramConfig:
    bot_token: str
    api_base: str = DEFAULT_API_BASE


@dataclass(frozen=True, slots=True)
class ScheduleConfig:
    poll_interval_seconds: int = 60
    digest_interval_minutes: int = 1440


@dataclass(frozen=True, slots=True)
class StorageConfig:
    data_dir: Path = Path("data/store")


@dataclass(frozen=True, slots=True)
class DigestConfig:
    target_chat: str = ""
    max_items: int = 10
    window_hours: int = 24


@dataclass(frozen=True, slots=True)
class OcrConfig:
    enabled: bool = True
    media_dir: Path = Path("data/media")
    page_workers: int = 2


@dataclass(frozen=True, slots=True)
class TwitterConfig:
    enabled: bool = False
    api_base: str = DEFAULT_TWITTER_API_BASE
    users: tuple[str, ...] = ()
    max_results: int = 10
    bearer_token: str = ""


@dataclass(frozen=True, slots=True)
class AppConfig:
    telegram: TelegramConfig
    schedule: ScheduleConfig
    storage: StorageConfig
    digest: DigestConfig = DigestConfig()
    ocr: OcrConfig = OcrConfig()
    twitter: TwitterConfig = TwitterConfig()


def load_dotenv(path: Path) -> dict[str, str]:
    """Read simple KEY=VALUE lines from a .env file."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def load_config(
    config_path: Path | str = DEFAULT_CONFIG_PATH,
    *,
    env_path: Path | str = DEFAULT_ENV_PATH,
    environ: Mapping[str, str] | None = None,
) -> AppConfig:
    """Load settings from config.toml and secrets from the environment.

    Environment variables take priority over values in the .env file.
    """
    config_path = Path(config_path)
    if not config_path.is_file():
        raise ConfigError(
            f"Config file not found: {config_path}. "
            "Copy config.example.toml to config.toml."
        )
    with config_path.open("rb") as fh:
        raw = tomllib.load(fh)

    env_vars: dict[str, str] = {}
    env_vars.update(load_dotenv(Path(env_path)))
    env_vars.update(os.environ if environ is None else environ)

    token = env_vars.get(TOKEN_ENV_VAR, "").strip()
    if not token:
        raise ConfigError(
            f"{TOKEN_ENV_VAR} is not set. Put it in .env or the environment."
        )

    telegram_raw = raw.get("telegram", {})
    schedule_raw = raw.get("schedule", {})
    storage_raw = raw.get("storage", {})
    digest_raw = raw.get("digest", {})
    ocr_raw = raw.get("ocr", {})
    twitter_raw = raw.get("twitter", {})

    twitter_enabled = bool(twitter_raw.get("enabled", False))
    twitter_users = tuple(
        str(user).strip().lstrip("@")
        for user in twitter_raw.get("users", [])
        if str(user).strip().lstrip("@")
    )
    twitter_token = env_vars.get(TWITTER_TOKEN_ENV_VAR, "").strip()
    if twitter_enabled and not twitter_token:
        raise ConfigError(
            f"{TWITTER_TOKEN_ENV_VAR} is not set. Put it in .env or the environment."
        )
    if twitter_enabled and not twitter_users:
        raise ConfigError(
            "twitter.users is empty. Add handles to read in config.toml."
        )

    return AppConfig(
        telegram=TelegramConfig(
            bot_token=token,
            api_base=str(telegram_raw.get("api_base", DEFAULT_API_BASE)).rstrip("/"),
        ),
        schedule=ScheduleConfig(
            poll_interval_seconds=int(schedule_raw.get("poll_interval_seconds", 60)),
            digest_interval_minutes=int(
                schedule_raw.get("digest_interval_minutes", 1440)
            ),
        ),
        storage=StorageConfig(
            data_dir=Path(storage_raw.get("data_dir", "data/store"))
        ),
        digest=DigestConfig(
            target_chat=str(digest_raw.get("target_chat", "")).strip(),
            max_items=int(digest_raw.get("max_items", 10)),
            window_hours=int(digest_raw.get("window_hours", 24)),
        ),
        ocr=OcrConfig(
            enabled=bool(ocr_raw.get("enabled", True)),
            media_dir=Path(ocr_raw.get("media_dir", "data/media")),
            page_workers=int(ocr_raw.get("page_workers", 2)),
        ),
        twitter=TwitterConfig(
            enabled=twitter_enabled,
            api_base=str(
                twitter_raw.get("api_base", DEFAULT_TWITTER_API_BASE)
            ).rstrip("/"),
            users=twitter_users,
            max_results=int(twitter_raw.get("max_results", 10)),
            bearer_token=twitter_token,
        ),
    )
