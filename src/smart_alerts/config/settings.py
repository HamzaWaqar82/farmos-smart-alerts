"""Application configuration.

All settings come from environment variables (optionally loaded from a local,
git-ignored ``.env`` file). No secret has a real default value, and the scorer
URL is restricted to local or private addresses so sensor data cannot be sent
to an outside service by a configuration mistake (Assignment 1, REQ-12).
"""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlparse

PREFIX = "SMART_ALERTS_"
KNOWN_SCORERS = ("seasonal", "iforest", "http", "null")


class ConfigError(ValueError):
    """Raised when a configuration value is missing or unsafe."""


def load_dotenv(path: str | Path = ".env") -> dict[str, str]:
    """Read ``KEY=VALUE`` lines from a .env file without touching os.environ."""
    values: dict[str, str] = {}
    p = Path(path)
    if not p.is_file():
        return values
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip().strip('"').strip("'")
    return values


def _as_bool(value: str) -> bool:
    return value.strip().lower() in {"1", "true", "yes", "on"}


def is_local_url(url: str) -> bool:
    """Return True when the URL points to localhost or a private network address."""
    host = urlparse(url).hostname or ""
    if host in {"localhost", "scoring-service"}:
        return True
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    return addr.is_loopback or addr.is_private


@dataclass(frozen=True)
class Settings:
    """Typed, validated settings for the smart-alerts prototype."""

    ai_enabled: bool = True
    scorer: str = "seasonal"
    shadow_scorer: str | None = "iforest"
    timeout_s: float = 0.2
    confidence_threshold: float = 0.6
    sensitivity_k: float = 4.0
    warm_up_days: int = 10
    max_missing_ratio: float = 0.2
    scorer_url: str = "http://127.0.0.1:8765"
    scorer_api_key: str = field(default="", repr=False)
    db_path: str = "smart_alerts.db"
    log_path: str = "logs/smart_alerts.log"

    def __post_init__(self) -> None:
        if self.scorer not in KNOWN_SCORERS:
            raise ConfigError(f"Unknown scorer '{self.scorer}'. Use one of {KNOWN_SCORERS}.")
        if self.shadow_scorer is not None and self.shadow_scorer not in KNOWN_SCORERS:
            raise ConfigError(f"Unknown shadow scorer '{self.shadow_scorer}'.")
        if not 0.0 < self.timeout_s <= 10.0:
            raise ConfigError("timeout_s must be in (0, 10].")
        if not 0.0 <= self.confidence_threshold <= 1.0:
            raise ConfigError("confidence_threshold must be in [0, 1].")
        if self.sensitivity_k <= 0:
            raise ConfigError("sensitivity_k must be positive.")
        if not is_local_url(self.scorer_url):
            raise ConfigError(
                "scorer_url must be a local or private address; external AI services "
                "are not allowed (REQ-12)."
            )

    @classmethod
    def from_env(
        cls, env: Mapping[str, str] | None = None, dotenv: str | Path | None = ".env"
    ) -> Settings:
        """Build settings from a .env file overridden by real environment variables."""
        merged: dict[str, str] = {}
        if dotenv is not None:
            merged.update(load_dotenv(dotenv))
        merged.update(os.environ if env is None else env)

        def get(name: str) -> str | None:
            return merged.get(PREFIX + name)

        kwargs: dict[str, object] = {}
        text_fields = ("scorer", "scorer_url", "scorer_api_key", "db_path", "log_path")
        for name in text_fields:
            value = get(name.upper())
            if value is not None:
                kwargs[name] = value
        if (value := get("SHADOW_SCORER")) is not None:
            kwargs["shadow_scorer"] = value or None
        if (value := get("AI_ENABLED")) is not None:
            kwargs["ai_enabled"] = _as_bool(value)
        number_fields = {
            "timeout_s": float,
            "confidence_threshold": float,
            "sensitivity_k": float,
            "warm_up_days": int,
            "max_missing_ratio": float,
        }
        for name, cast in number_fields.items():
            value = get(name.upper())
            if value is not None:
                try:
                    kwargs[name] = cast(value)
                except ValueError as exc:
                    raise ConfigError(f"{PREFIX}{name.upper()} is not a valid number") from exc
        return cls(**kwargs)  # type: ignore[arg-type]
