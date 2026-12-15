"""Adapter used when AI is switched off or misconfigured: always "no model"."""

from __future__ import annotations

from smart_alerts.ai.interface import NotEnoughData, Scorer, ScoreRequest, ScoreResult


class NullScorer(Scorer):
    """Forces the fixed-rule fallback for every reading."""

    name = "null"

    def score(self, request: ScoreRequest) -> ScoreResult:
        raise NotEnoughData("NullScorer: AI disabled, fixed rule will be used")
