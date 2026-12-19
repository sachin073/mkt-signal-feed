"""Logging setup for signalfeed: short lines on stderr and a log file."""

from __future__ import annotations

import logging
from pathlib import Path

DEFAULT_LOG_PATH = Path("data/signalfeed.log")
LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def setup_logging(
    log_path: Path | str = DEFAULT_LOG_PATH, level: int = logging.INFO
) -> None:
    """Send signalfeed logs to stderr and to a file. Safe to call twice."""
    logger = logging.getLogger("signalfeed")
    logger.setLevel(level)
    if logger.handlers:
        return
    formatter = logging.Formatter(LOG_FORMAT)

    stream = logging.StreamHandler()
    stream.setFormatter(formatter)
    logger.addHandler(stream)

    try:
        path = Path(log_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = logging.FileHandler(path, encoding="utf-8")
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)
    except OSError:
        # A read-only folder must not stop the command.
        logger.warning("cannot write log file %s", log_path)

    logger.propagate = False
