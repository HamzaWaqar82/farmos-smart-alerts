"""Shared fixtures: an in-memory workflow with users, one stream and 11 days of history."""

from __future__ import annotations

import math
import secrets
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from smart_alerts.ai.interface import FLAG_NORMAL, FLAG_UNUSUAL, Scorer, ScoreResult
from smart_alerts.config.settings import Settings
from smart_alerts.data.repository import Repository
from smart_alerts.rules.notification import Notification
from smart_alerts.rules.numeric_condition import NumericCondition
from smart_alerts.services.logging_setup import configure_logging
from smart_alerts.services.workflow import AlertWorkflow

DAY = 86_400
START = 1_767_225_600  # 2026-01-01 00:00 UTC
NOW = START + 11 * DAY
STREAM = "greenhouse_temp"
SENSOR_KEY = "test-" + secrets.token_hex(8)  # generated per run, never a literal
API_KEY = "test-" + secrets.token_hex(12)
MANAGER, WORKER, VIEWER = 1, 2, 3


def series(days: int = 11, interval: int = 900, start: int = START) -> list[tuple[int, float]]:
    """Clean daily-cycle temperature readings (deterministic, no noise)."""
    out = []
    for i in range(int(days * DAY / interval)):
        t = start + i * interval
        hour = (t % DAY) / 3600
        out.append(
            (t, round(20 + 5 * math.sin(2 * math.pi * (hour - 9) / 24) + 0.2 * math.sin(i), 3))
        )
    return out


def expected_value(t: int) -> float:
    """Value the clean series would have at time ``t`` (without the small wiggle)."""
    hour = (t % DAY) / 3600
    return 20 + 5 * math.sin(2 * math.pi * (hour - 9) / 24)


def result(confidence: float, flag: str = FLAG_UNUSUAL, version: str = "mock-1.0") -> ScoreResult:
    """A rule-consistent ScoreResult with the given confidence."""
    score = 8.0 if flag == FLAG_UNUSUAL else 1.0
    return ScoreResult(flag, score, 4.0, confidence, ("mock reason",), version, 0.1)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        scorer="seasonal",
        shadow_scorer=None,
        db_path=":memory:",
        log_path=str(tmp_path / "smart_alerts.log"),
        scorer_api_key=API_KEY,
        timeout_s=0.2,
    )


@pytest.fixture
def make_workflow(settings: Settings) -> Callable[..., AlertWorkflow]:
    def factory(
        scorer: Scorer | None = None,
        history: bool = True,
        shadow: Scorer | None = None,
        **overrides: object,
    ) -> AlertWorkflow:
        cfg = replace(settings, **overrides) if overrides else settings
        repo = Repository(":memory:")
        repo.add_user(MANAGER, "manager", "farm_manager")
        repo.add_user(WORKER, "worker", "farm_worker")
        repo.add_user(VIEWER, "viewer", "farm_viewer")
        stream_id = repo.add_stream(STREAM, SENSOR_KEY, -40.0, 70.0, "C")
        if history:
            repo.insert_readings(stream_id, series())
        logger = configure_logging(cfg.log_path, [cfg.scorer_api_key])
        wf = AlertWorkflow(
            cfg, repo=repo, scorer=scorer, shadow_scorer=shadow, logger=logger, clock=lambda: NOW
        )
        wf.notifications = [
            Notification(
                id="greenhouse_alerts",
                stream=STREAM,
                conditions=[NumericCondition("<", 5.0), NumericCondition(">", 35.0)],
                emails=["farmer@example.org"],
                use_ai=True,
            )
        ]
        return wf

    return factory


def post(wf: AlertWorkflow, value: object, ts: int = NOW, **extra: object):
    """POST one reading with the right key."""
    return wf.post_reading(STREAM, {STREAM: value, "timestamp": ts, **extra}, SENSOR_KEY)


def read_log(settings: Settings) -> str:
    """Return the JSON log written so far."""
    path = Path(settings.log_path)
    return path.read_text() if path.exists() else ""


__all__ = [
    "API_KEY",
    "DAY",
    "FLAG_NORMAL",
    "MANAGER",
    "NOW",
    "SENSOR_KEY",
    "START",
    "STREAM",
    "VIEWER",
    "WORKER",
    "expected_value",
    "post",
    "read_log",
    "result",
    "series",
]
