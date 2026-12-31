"""Load settings from config.toml and secrets from the environment."""

from __future__ import annotations

import os
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CONFIG_PATH = Path("config.toml")
DEFAULT_ENV_PATH = Path(".env")
TOKEN_ENV_VAR = "TELEGRAM_BOT_TOKEN"
TWITTER_TOKEN_ENV_VAR = "TWITTER_BEARER_TOKEN"
DEFAULT_API_BASE = "https://api.telegram.org"
DEFAULT_TWITTER_API_BASE = "https://api.x.com/2"
DEFAULT_SCREENER_API_BASE = "https://www.screener.in"


class ConfigError(RuntimeError):
    """Raised when config or secrets are missing or invalid."""


@dataclass(frozen=True, slots=True)
class TelegramConfig:
    bot_token: str
    api_base: str = DEFAULT_API_BASE


@dataclass(frozen=True, slots=True)
class ScheduleConfig:
    poll_interval_seconds: int = 60
    digest_interval_minutes: int = 5


@dataclass(frozen=True, slots=True)
class StorageConfig:
    data_dir: Path = Path("data/store")


@dataclass(frozen=True, slots=True)
class StockDownloadConfig:
    """Settings for the stock document downloader."""

    enabled: bool = True
    stocks_file: Path = Path("config/stocks.csv")
    rules_file: Path = Path("config/announcement-rules.yaml")
    data_dir: Path = Path("data/screener/company")
    status_log: Path = Path("logs/batch-job-status.log")
    api_base: str = DEFAULT_SCREENER_API_BASE
    lookback_days: int = 365
    document_lookback_quarters: int = 4
    request_timeout_seconds: float = 30.0
    max_retries: int = 3
    retry_backoff_seconds: float = 1.0
    requests_per_minute: int = 120


@dataclass(frozen=True, slots=True)
class ExecutionConfig:
    batch_size: int = 5
    parallel_processing: bool = True


@dataclass(frozen=True, slots=True)
class DownloadSchedulerConfig:
    run_on_startup: bool = True
    interval_minutes: int = 60


@dataclass(frozen=True, slots=True)
class DigestConfig:
    target_chat: str = ""
    max_items: int = 10
    max_messages: int = 10


@dataclass(frozen=True, slots=True)
class IgnoredConfig:
    """Settings for short Telegram posts that are kept out of the digest."""

    enabled: bool = True
    min_lines: int = 50
    data_dir: Path = Path("data/ignored")
    keywords: tuple[str, ...] = ("recommend", "trade setup", "btst")
    target_chat: str = ""


@dataclass(frozen=True, slots=True)
class QualityGateConfig:
    """Thresholds for the zero-LLM extraction-completeness check."""

    enabled: bool = True
    doc_types: tuple[str, ...] = ("investor_presentation",)
    min_words: int = 100
    # Set by the gate for a presentation file. Presentation slides can be
    # mostly blank or image-only, so the low_words rule is skipped.
    presentation: bool = False
    min_table_rows: int = 3
    max_empty_table_cell_ratio: float = 0.35
    max_short_line_ratio: float = 0.6
    max_repeated_line_ratio: float = 0.1
    high_dark_pixel_ratio: float = 0.15
    high_visual_max_words: int = 20
    large_graphic_area_ratio: float = 0.10
    low_chars_for_visual: int = 50
    blank_dark_pixel_ratio: float = 0.002


@dataclass(frozen=True, slots=True)
class VisionModelConfig:
    """One model in a vision fallback rotation with its own call limits."""

    name: str
    requests_per_minute: int = 0
    # Calls that may run at the same time on this model. 0 = no extra limit.
    parallel_requests: int = 0


@dataclass(frozen=True, slots=True)
class FallbackConfig:
    """Settings for one vision fallback level (local VLM or cloud VLM)."""

    enabled: bool = False
    base_url: str = ""
    model: str = ""
    models: tuple[VisionModelConfig, ...] = ()
    api_key_env: str = ""
    api_key: str = field(default="", repr=False)
    timeout_seconds: int = 120
    max_output_tokens: int = 1500
    requests_per_minute: int = 0
    prompt: str = ""
    max_attempts: int = 3
    error_wait_seconds: int = 30


@dataclass(frozen=True, slots=True)
class LlamaParseConfig:
    """Settings for the LlamaParse fallback level."""

    enabled: bool = False
    base_url: str = "https://api.cloud.llamaindex.ai"
    api_key_env: str = "LLAMA_CLOUD_API_KEY"
    api_key: str = field(default="", repr=False)
    tier: str = "cost_effective"
    timeout_seconds: int = 120
    max_wait_seconds: int = 300


@dataclass(frozen=True, slots=True)
class OcrConfig:
    enabled: bool = True
    media_dir: Path = Path("data/telegram/media")
    page_workers: int = 4
    quality: QualityGateConfig = QualityGateConfig()
    fallback_local: FallbackConfig = FallbackConfig(
        base_url="http://127.0.0.1:11434/v1",
        model="granite3.2-vision",
        api_key_env="LOCAL_VLM_API_KEY",
    )
    fallback_llamaparse: LlamaParseConfig = LlamaParseConfig()
    fallback_google: FallbackConfig = FallbackConfig(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        models=(
            VisionModelConfig("gemma-4-31b-it", 25, 10),
            VisionModelConfig("gemma-4-26b-a4b-it", 10, 10),
        ),
        api_key_env="GOOGLE_AI_API_KEY",
        requests_per_minute=10,
    )
    fallback_cloud: FallbackConfig = FallbackConfig(
        base_url="https://api.openai.com/v1",
        model="",
        api_key_env="CLOUD_VLM_API_KEY",
    )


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
    stocks: StockDownloadConfig = StockDownloadConfig()
    execution: ExecutionConfig = ExecutionConfig()
    download_scheduler: DownloadSchedulerConfig = DownloadSchedulerConfig()
    ignored: IgnoredConfig = IgnoredConfig()


def _load_quality(raw: Mapping[str, object]) -> QualityGateConfig:
    defaults = QualityGateConfig()
    raw_types = raw.get("doc_types", list(defaults.doc_types))
    if isinstance(raw_types, str):
        raw_types = [raw_types]
    doc_types = tuple(
        str(item).strip().lower() for item in raw_types if str(item).strip()
    )
    return QualityGateConfig(
        enabled=bool(raw.get("enabled", defaults.enabled)),
        doc_types=doc_types,
        min_words=int(raw.get("min_words", defaults.min_words)),
        min_table_rows=int(
            raw.get("min_table_rows", defaults.min_table_rows)
        ),
        max_empty_table_cell_ratio=float(
            raw.get(
                "max_empty_table_cell_ratio",
                defaults.max_empty_table_cell_ratio,
            )
        ),
        max_short_line_ratio=float(
            raw.get("max_short_line_ratio", defaults.max_short_line_ratio)
        ),
        max_repeated_line_ratio=float(
            raw.get(
                "max_repeated_line_ratio", defaults.max_repeated_line_ratio
            )
        ),
        high_dark_pixel_ratio=float(
            raw.get("high_dark_pixel_ratio", defaults.high_dark_pixel_ratio)
        ),
        high_visual_max_words=int(
            raw.get("high_visual_max_words", defaults.high_visual_max_words)
        ),
        large_graphic_area_ratio=float(
            raw.get("large_graphic_area_ratio", defaults.large_graphic_area_ratio)
        ),
        low_chars_for_visual=int(
            raw.get("low_chars_for_visual", defaults.low_chars_for_visual)
        ),
        blank_dark_pixel_ratio=float(
            raw.get("blank_dark_pixel_ratio", defaults.blank_dark_pixel_ratio)
        ),
    )


def _load_models(
    raw_models: object,
    default_requests_per_minute: int,
    section: str,
) -> tuple[VisionModelConfig, ...]:
    """Read model entries. A string uses the section call limit."""
    if isinstance(raw_models, str):
        raw_models = [raw_models]
    models: list[VisionModelConfig] = []
    for item in raw_models or []:
        parallel_requests = 0
        if isinstance(item, Mapping):
            name = str(item.get("name", "")).strip()
            requests_per_minute = int(
                item.get("requests_per_minute", default_requests_per_minute)
            )
            parallel_requests = int(item.get("parallel_requests", 0))
        else:
            name = str(item).strip()
            requests_per_minute = default_requests_per_minute
        if not name:
            continue
        if requests_per_minute < 0:
            raise ConfigError(
                f"ocr.{section} model {name}: "
                "requests_per_minute must be 0 or more."
            )
        if parallel_requests < 0:
            raise ConfigError(
                f"ocr.{section} model {name}: "
                "parallel_requests must be 0 or more."
            )
        models.append(
            VisionModelConfig(name, requests_per_minute, parallel_requests)
        )
    return tuple(models)


def _load_fallback(
    raw: Mapping[str, object],
    defaults: FallbackConfig,
    env_vars: Mapping[str, str],
    *,
    section: str,
    key_required: bool,
    prompt_required: bool = False,
) -> FallbackConfig:
    enabled = bool(raw.get("enabled", defaults.enabled))
    base_url = str(raw.get("base_url", defaults.base_url)).strip().rstrip("/")
    model = str(raw.get("model", defaults.model)).strip()
    requests_per_minute = int(
        raw.get("requests_per_minute", defaults.requests_per_minute)
    )
    if requests_per_minute < 0:
        raise ConfigError(
            f"ocr.{section}.requests_per_minute must be 0 or more."
        )
    models = _load_models(
        raw.get("models", list(defaults.models)),
        requests_per_minute,
        section,
    )
    api_key_env = str(raw.get("api_key_env", defaults.api_key_env)).strip()
    api_key = env_vars.get(api_key_env, "").strip() if api_key_env else ""
    if enabled and not base_url:
        raise ConfigError(f"ocr.{section}.base_url is empty.")
    if enabled and not model and not models:
        raise ConfigError(
            f"ocr.{section}.models is empty. Set a model in config.toml."
        )
    if enabled and key_required and not api_key:
        raise ConfigError(
            f"{api_key_env} is not set. Put it in .env or the environment."
        )
    prompt = str(raw.get("prompt", defaults.prompt)).strip()
    if enabled and prompt_required and not prompt:
        raise ConfigError(f"ocr.{section}.prompt is empty.")
    return FallbackConfig(
        enabled=enabled,
        base_url=base_url,
        model=model,
        models=models,
        api_key_env=api_key_env,
        api_key=api_key,
        timeout_seconds=int(
            raw.get("timeout_seconds", defaults.timeout_seconds)
        ),
        max_output_tokens=int(
            raw.get("max_output_tokens", defaults.max_output_tokens)
        ),
        requests_per_minute=requests_per_minute,
        prompt=prompt,
        max_attempts=max(
            1, int(raw.get("max_attempts", defaults.max_attempts))
        ),
        error_wait_seconds=max(
            0,
            int(raw.get("error_wait_seconds", defaults.error_wait_seconds)),
        ),
    )


def _load_llama_parse(
    raw: Mapping[str, object],
    defaults: LlamaParseConfig,
    env_vars: Mapping[str, str],
) -> LlamaParseConfig:
    enabled = bool(raw.get("enabled", defaults.enabled))
    base_url = str(raw.get("base_url", defaults.base_url)).strip().rstrip("/")
    api_key_env = str(raw.get("api_key_env", defaults.api_key_env)).strip()
    api_key = env_vars.get(api_key_env, "").strip() if api_key_env else ""
    if enabled and not base_url:
        raise ConfigError("ocr.fallback_llamaparse.base_url is empty.")
    if enabled and not api_key:
        raise ConfigError(
            f"{api_key_env} is not set. Put it in .env or the environment."
        )
    return LlamaParseConfig(
        enabled=enabled,
        base_url=base_url,
        api_key_env=api_key_env,
        api_key=api_key,
        tier=str(raw.get("tier", defaults.tier)).strip().lower()
        or defaults.tier,
        timeout_seconds=int(raw.get("timeout_seconds", defaults.timeout_seconds)),
        max_wait_seconds=int(
            raw.get("max_wait_seconds", defaults.max_wait_seconds)
        ),
    )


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
    env_path: Path | str | None = None,
    environ: Mapping[str, str] | None = None,
) -> AppConfig:
    """Load settings from config.toml and secrets from .env.

    By default the .env file sits next to config.toml. Environment
    variables take priority over values in the .env file.
    """
    config_path = Path(config_path)
    if env_path is None:
        env_path = config_path.parent / DEFAULT_ENV_PATH
    if not config_path.is_file():
        raise ConfigError(f"Config file not found: {config_path}.")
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
    quality_raw = ocr_raw.get("quality", {})
    local_raw = ocr_raw.get("fallback_local", {})
    llamaparse_raw = ocr_raw.get("fallback_llamaparse", {})
    google_raw = ocr_raw.get("fallback_google", {})
    cloud_raw = ocr_raw.get("fallback_cloud", {})
    twitter_raw = raw.get("twitter", {})
    stocks_raw = raw.get("stocks", {})
    execution_raw = raw.get("execution", {})
    scheduler_raw = raw.get("scheduler", {})
    ignored_raw = raw.get("ignored", {})
    page_workers = int(ocr_raw.get("page_workers", 4))
    if page_workers < 1:
        raise ConfigError("ocr.page_workers must be 1 or more.")
    ocr_defaults = OcrConfig()
    ignored_keywords = tuple(
        str(keyword).strip()
        for keyword in ignored_raw.get(
            "keywords", list(IgnoredConfig().keywords)
        )
        if str(keyword).strip()
    )
    batch_size = int(execution_raw.get("batch_size", 5))
    if batch_size < 1:
        raise ConfigError("execution.batch_size must be 1 or more.")
    interval_minutes = int(scheduler_raw.get("interval_minutes", 60))
    if interval_minutes < 1:
        raise ConfigError("scheduler.interval_minutes must be 1 or more.")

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
                schedule_raw.get("digest_interval_minutes", 5)
            ),
        ),
        storage=StorageConfig(
            data_dir=Path(storage_raw.get("data_dir", "data/store"))
        ),
        digest=DigestConfig(
            target_chat=str(digest_raw.get("target_chat", "")).strip(),
            max_items=int(digest_raw.get("max_items", 10)),
            max_messages=int(digest_raw.get("max_messages", 10)),
        ),
        ocr=OcrConfig(
            enabled=bool(ocr_raw.get("enabled", True)),
            media_dir=Path(
                ocr_raw.get("media_dir", "data/telegram/media")
            ),
            page_workers=page_workers,
            quality=_load_quality(quality_raw),
            fallback_local=_load_fallback(
                local_raw,
                ocr_defaults.fallback_local,
                env_vars,
                section="fallback_local",
                key_required=False,
                prompt_required=True,
            ),
            fallback_llamaparse=_load_llama_parse(
                llamaparse_raw,
                ocr_defaults.fallback_llamaparse,
                env_vars,
            ),
            fallback_google=_load_fallback(
                google_raw,
                ocr_defaults.fallback_google,
                env_vars,
                section="fallback_google",
                key_required=True,
                prompt_required=True,
            ),
            fallback_cloud=_load_fallback(
                cloud_raw,
                ocr_defaults.fallback_cloud,
                env_vars,
                section="fallback_cloud",
                key_required=True,
                prompt_required=True,
            ),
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
        stocks=StockDownloadConfig(
            enabled=bool(stocks_raw.get("enabled", True)),
            stocks_file=Path(
                str(stocks_raw.get("file", "config/stocks.csv"))
            ),
            rules_file=Path(
                str(
                    stocks_raw.get(
                        "rules_file", "config/announcement-rules.yaml"
                    )
                )
            ),
            data_dir=Path(
                str(stocks_raw.get("data_dir", "data/screener/company"))
            ),
            status_log=Path(
                str(
                    stocks_raw.get(
                        "status_log", "logs/batch-job-status.log"
                    )
                )
            ),
            api_base=str(
                stocks_raw.get("api_base", DEFAULT_SCREENER_API_BASE)
            ).rstrip("/"),
            lookback_days=int(stocks_raw.get("lookback_days", 365)),
            document_lookback_quarters=int(
                stocks_raw.get("document_lookback_quarters", 4)
            ),
            request_timeout_seconds=float(
                stocks_raw.get("request_timeout_seconds", 30.0)
            ),
            max_retries=int(stocks_raw.get("max_retries", 3)),
            retry_backoff_seconds=float(
                stocks_raw.get("retry_backoff_seconds", 1.0)
            ),
            requests_per_minute=int(
                stocks_raw.get("requests_per_minute", 120)
            ),
        ),
        execution=ExecutionConfig(
            batch_size=batch_size,
            parallel_processing=bool(
                execution_raw.get("parallel_processing", True)
            ),
        ),
        download_scheduler=DownloadSchedulerConfig(
            run_on_startup=bool(scheduler_raw.get("run_on_startup", True)),
            interval_minutes=interval_minutes,
        ),
        ignored=IgnoredConfig(
            enabled=bool(ignored_raw.get("enabled", True)),
            min_lines=int(
                ignored_raw.get("min_lines", IgnoredConfig().min_lines)
            ),
            data_dir=Path(
                str(ignored_raw.get("data_dir", "data/ignored"))
            ),
            keywords=ignored_keywords,
            target_chat=str(ignored_raw.get("target_chat", "")).strip(),
        ),
    )
