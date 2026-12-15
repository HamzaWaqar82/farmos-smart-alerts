"""Shadow AI adapter: Isolation Forest on short-window features (detector D)."""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np
from sklearn.ensemble import IsolationForest

from smart_alerts.ai.features import FEATURE_WINDOW, hour_of_day, split_history, window_features
from smart_alerts.ai.interface import (
    FLAG_NORMAL,
    FLAG_UNUSUAL,
    NotEnoughDataError,
    Scorer,
    ScoreRequest,
    ScoreResult,
    confidence_from_score,
)

MIN_TRAIN_POINTS = 200


@dataclass
class ForestModel:
    """Fitted forest plus its cut-off for one stream."""

    forest: IsolationForest
    cutoff: float
    version: str


def feature_matrix(ts: np.ndarray, vals: np.ndarray) -> np.ndarray:
    """Build one feature row for every point that has a full feature window."""
    hours = hour_of_day(ts)
    rows = [
        window_features(vals[i - FEATURE_WINDOW + 1 : i + 1], int(hours[i]))
        for i in range(FEATURE_WINDOW - 1, vals.size)
    ]
    return np.vstack(rows) if rows else np.empty((0, 7))


class IsolationForestScorer(Scorer):
    """Isolation Forest scorer; kept in shadow mode (see Assignment 1, Table 3)."""

    name = "iforest"
    algorithm_version = "1.0"

    def __init__(self, quantile: float = 0.99, n_estimators: int = 200, seed: int = 7) -> None:
        self.quantile = quantile
        self.n_estimators = n_estimators
        self.seed = seed
        self._models: dict[str, ForestModel] = {}

    def model_version(self, stream: str) -> str | None:
        model = self._models.get(stream)
        return model.version if model else None

    def fit(self, stream: str, history: Sequence[tuple[int, float]]) -> str:
        ts, vals = split_history(history)
        x = feature_matrix(ts, vals)
        if x.shape[0] < MIN_TRAIN_POINTS:
            raise NotEnoughDataError(f"{stream}: need {MIN_TRAIN_POINTS} feature rows to fit")
        forest = IsolationForest(n_estimators=self.n_estimators, random_state=self.seed)
        forest.fit(x)
        cutoff = float(np.quantile(-forest.score_samples(x), self.quantile))
        version = f"iforest-{self.algorithm_version}-q{self.quantile:g}:{stream}@{int(ts[-1])}"
        self._models[stream] = ForestModel(forest=forest, cutoff=cutoff, version=version)
        return version

    def score_values(self, stream: str, ts: np.ndarray, vals: np.ndarray) -> np.ndarray:
        """Batch scores for evaluation; position i uses the window ending at i."""
        model = self._models[stream]
        scores = np.full(vals.size, np.nan)
        x = feature_matrix(ts, vals)
        if x.shape[0]:
            scores[FEATURE_WINDOW - 1 :] = -model.forest.score_samples(x)
        return scores

    def cutoff(self, stream: str) -> float:
        """Cut-off chosen at training time for a stream."""
        return self._models[stream].cutoff

    def score(self, request: ScoreRequest) -> ScoreResult:
        started = time.perf_counter()
        model = self._models.get(request.stream)
        if model is None:
            self.fit(request.stream, request.history)
            model = self._models[request.stream]
        ts, vals = split_history(request.history)
        window = np.append(vals[-(FEATURE_WINDOW - 1) :], request.value)
        if window.size < FEATURE_WINDOW:
            raise NotEnoughDataError(f"{request.stream}: window too short for features")
        x = window_features(window, int(hour_of_day(request.timestamp))).reshape(1, -1)
        score = float(-model.forest.score_samples(x)[0])
        flag = FLAG_UNUSUAL if score >= model.cutoff else FLAG_NORMAL
        return ScoreResult(
            flag=flag,
            score=round(score, 4),
            cutoff=round(model.cutoff, 4),
            confidence=confidence_from_score(score, model.cutoff),
            reasons=(f"isolation score {score:.3f} vs cut-off {model.cutoff:.3f}",),
            model_version=model.version,
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
        )
