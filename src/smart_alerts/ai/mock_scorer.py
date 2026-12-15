"""Configurable fake adapter for repeatable tests and failure injection.

It records every request it receives, so tests can prove what data reached
the AI layer (privacy checks) and whether the AI was called at all.
"""

from __future__ import annotations

import time
from collections.abc import Callable

from smart_alerts.ai.interface import (
    FLAG_UNUSUAL,
    Scorer,
    ScorerError,
    ScoreRequest,
    ScoreResult,
)


class MockScorer(Scorer):
    """Return a fixed result, sleep, or raise an error on demand."""

    name = "mock"

    def __init__(
        self,
        result: ScoreResult | None = None,
        delay_s: float = 0.0,
        error: ScorerError | None = None,
        factory: Callable[[ScoreRequest], ScoreResult] | None = None,
        version: str = "mock-1.0",
    ) -> None:
        self.result = result
        self.delay_s = delay_s
        self.error = error
        self.factory = factory
        self.version = version
        self.calls: list[ScoreRequest] = []

    def model_version(self, stream: str) -> str | None:
        return self.version

    def score(self, request: ScoreRequest) -> ScoreResult:
        self.calls.append(request)
        if self.delay_s:
            time.sleep(self.delay_s)
        if self.error is not None:
            raise self.error
        if self.factory is not None:
            return self.factory(request)
        if self.result is not None:
            return self.result
        return ScoreResult(FLAG_UNUSUAL, 6.0, 4.0, 0.75, ("mock reason",), self.version, 0.1)
