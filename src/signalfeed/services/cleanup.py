"""Remove stored data so the next run starts fresh."""

from __future__ import annotations

import shutil
from dataclasses import dataclass
from pathlib import Path

from signalfeed.config import AppConfig
from signalfeed.logs import DEFAULT_LOG_PATH


@dataclass(frozen=True, slots=True)
class CleanResult:
    removed: tuple[str, ...]
    kept_log: str = ""


def _clear_dir(root: Path, removed: list[str]) -> None:
    if not root.is_dir():
        return
    for child in sorted(root.iterdir()):
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()
        removed.append(str(child))


def clean_data(
    config: AppConfig, log_path: Path | str | None = None
) -> CleanResult:
    """Delete stored posts, media, downloads, ignored files and status log.

    The data folder itself stays, and the log file is emptied so the
    running log handler keeps working.
    """
    removed: list[str] = []
    folders = (
        Path(config.storage.data_dir),
        Path(config.ocr.media_dir),
        Path(config.ignored.data_dir),
        Path(config.stocks.data_dir),
    )
    seen: set[Path] = set()
    for folder in folders:
        resolved = folder.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        _clear_dir(folder, removed)

    status_log = Path(config.stocks.status_log)
    if status_log.is_file():
        status_log.unlink()
        removed.append(str(status_log))

    kept_log = ""
    log_file = Path(log_path) if log_path is not None else Path(DEFAULT_LOG_PATH)
    if log_file.is_file():
        log_file.write_text("", encoding="utf-8")
        kept_log = str(log_file)
    return CleanResult(tuple(removed), kept_log)
