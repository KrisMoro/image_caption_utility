"""Application logging helpers."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import sys
import threading


LOGGER_NAME = "image_caption_utility"


def repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def log_path() -> Path:
    return repo_root() / "logs" / "image_caption_utility.log"


def configure_logging() -> logging.Logger:
    """Configure the application logger once and return it."""
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        return logger

    path = log_path()
    path.parent.mkdir(parents=True, exist_ok=True)

    handler = RotatingFileHandler(
        path,
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    handler.setFormatter(
        logging.Formatter(
            "%(asctime)s %(levelname)s [%(name)s] %(message)s"
        )
    )

    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.propagate = False
    logger.info("Logging initialized at %s", path)
    return logger


def get_logger(name: str | None = None) -> logging.Logger:
    base = configure_logging()
    if not name:
        return base
    return logging.getLogger(f"{LOGGER_NAME}.{name}")


def install_global_exception_logging():
    """Send uncaught main-thread and worker-thread exceptions to the log."""
    logger = configure_logging()

    def _sys_hook(exc_type, exc_value, exc_traceback):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_traceback)
            return
        logger.exception(
            "Uncaught exception",
            exc_info=(exc_type, exc_value, exc_traceback),
        )

    sys.excepthook = _sys_hook

    def _thread_hook(args: threading.ExceptHookArgs):
        logger.exception(
            "Uncaught thread exception in %s",
            getattr(args.thread, "name", "<unknown>"),
            exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
        )

    threading.excepthook = _thread_hook
