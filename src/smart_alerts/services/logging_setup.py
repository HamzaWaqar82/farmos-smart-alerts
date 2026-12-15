"""Structured JSON logging with redaction of secrets.

Every AI call is logged with request id, output, confidence, latency and model
version. Keys, tokens and passwords are masked before anything is written.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable
from pathlib import Path
from typing import Any

LOGGER_NAME = "smart_alerts"
SENSITIVE_KEYS = (
    "private_key",
    "api_key",
    "apikey",
    "password",
    "token",
    "authorization",
    "secret",
)
_PATTERN = re.compile(
    r"(?i)(" + "|".join(SENSITIVE_KEYS) + r")([\"']?\s*[:=]\s*[\"']?)([^\s\"',&}]+)"
)
MASK = "***"


def redact_text(text: str, secrets: Iterable[str] = ()) -> str:
    """Mask ``key=value`` style secrets and any known secret value."""
    text = _PATTERN.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", text)
    for secret in secrets:
        if secret and len(secret) >= 4:
            text = text.replace(secret, MASK)
    return text


def redact_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``data`` with sensitive field values masked."""
    return {
        k: (MASK if any(s in k.lower() for s in SENSITIVE_KEYS) else v) for k, v in data.items()
    }


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with redaction applied last."""

    def __init__(self, secrets: Iterable[str] = ()) -> None:
        super().__init__()
        self._secrets = tuple(secrets)

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if isinstance(extra, dict):
            payload.update(redact_fields(extra))
        return redact_text(json.dumps(payload, default=str), self._secrets)


def configure_logging(log_path: str | None, secrets: Iterable[str] = ()) -> logging.Logger:
    """Configure the package logger to write JSON lines to ``log_path`` (or nowhere)."""
    logger = logging.getLogger(LOGGER_NAME)
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if log_path:
        Path(log_path).parent.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = logging.FileHandler(log_path, encoding="utf-8")
    else:
        handler = logging.NullHandler()
    handler.setFormatter(JsonFormatter(secrets))
    logger.addHandler(handler)
    return logger


def log_event(logger: logging.Logger, event: str, **fields: Any) -> None:
    """Log one structured event."""
    logger.info(event, extra={"fields": fields})
