"""Key=value decision lines and the rotating log file."""

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 5

log = logging.getLogger("zoom_scheduler.audit")


def configure_logging(log_path: str, *, foreground: bool, debug: bool) -> None:
    logger = logging.getLogger("zoom_scheduler")
    logger.handlers.clear()
    logger.setLevel(logging.DEBUG if debug else logging.INFO)
    logger.propagate = False
    path = Path(log_path).expanduser()
    path.parent.mkdir(parents=True, exist_ok=True)
    file_handler = RotatingFileHandler(
        path,
        maxBytes=LOG_BYTES,
        backupCount=LOG_BACKUPS,
        encoding="utf-8",
    )
    file_handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    logger.addHandler(file_handler)
    if foreground:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        logger.addHandler(stream)


def flush_logs() -> None:
    for handler in logging.getLogger("zoom_scheduler").handlers:
        handler.flush()


def log_decision(line: str) -> None:
    log.info(line)


def quoted(text: str) -> str:
    cleaned = " ".join(text.split())
    escaped = cleaned.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'
