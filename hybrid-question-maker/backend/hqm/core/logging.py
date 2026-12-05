"""Structured (JSON) logging with secret redaction.

stdout is always used (Render collects it). A rotating file under
``HYBRID_LOG_DIR`` is added only when configured - separate from Math Class logs.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
from logging.handlers import RotatingFileHandler
from typing import Iterable

_URI_CREDS = re.compile(r"(mongodb(?:\+srv)?://)[^@\s/]+@", re.IGNORECASE)
_STD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime"}


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    text = _URI_CREDS.sub(r"\1***@", text)
    for value in secrets:
        if value and len(value) >= 8:
            text = text.replace(value, "***")
    return text


class JsonFormatter(logging.Formatter):
    def __init__(self, secrets: Iterable[str] = ()):
        super().__init__()
        self._secrets = tuple(secrets)

    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created)) + f".{int(record.msecs):03d}Z",
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in _STD_ATTRS and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return redact(json.dumps(entry, default=str, ensure_ascii=False), self._secrets)


def configure_logging(settings) -> logging.Logger:
    logger = logging.getLogger("hqm")
    for handler in list(logger.handlers):  # idempotent (tests / reloads)
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(settings.log_level)
    logger.propagate = False
    formatter = JsonFormatter(settings.secret_values())
    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(formatter)
    logger.addHandler(stream)
    if settings.log_dir:
        try:
            settings.log_dir.mkdir(parents=True, exist_ok=True)
            file_handler = RotatingFileHandler(
                settings.log_dir / "hybrid-question-maker.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
            )
            file_handler.setFormatter(formatter)
            logger.addHandler(file_handler)
        except OSError as exc:
            logger.warning("file logging disabled: %s", exc.__class__.__name__)
    return logger
