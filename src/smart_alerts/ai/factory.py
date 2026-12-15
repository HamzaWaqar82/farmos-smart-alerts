"""Build scorers from configuration: the only place that names concrete adapters."""

from __future__ import annotations

from smart_alerts.ai.http_scorer import HttpScorer
from smart_alerts.ai.iforest import IsolationForestScorer
from smart_alerts.ai.interface import Scorer
from smart_alerts.ai.null_scorer import NullScorer
from smart_alerts.ai.seasonal import SeasonalBaselineScorer
from smart_alerts.config.settings import Settings


def build_scorer(name: str | None, settings: Settings) -> Scorer | None:
    """Return the adapter named in configuration (``None`` means no scorer)."""
    if name is None:
        return None
    if name == "seasonal":
        return SeasonalBaselineScorer(k=settings.sensitivity_k)
    if name == "iforest":
        return IsolationForestScorer()
    if name == "http":
        return HttpScorer(settings.scorer_url, settings.scorer_api_key, settings.timeout_s)
    return NullScorer()
