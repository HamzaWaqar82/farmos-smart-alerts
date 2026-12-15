"""Primary AI adapter: learned time-of-day baseline with a robust z-score.

For each stream the model learns (a) the typical shape of a day (median value
per hour after removing the daily level), (b) a robust spread (MAD), and (c)
how much readings normally move within a short window at each hour. A new
reading is unusual when it is far from the expected value for its hour, when
the sensor has stopped moving (stuck), or when it is much noisier than usual.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from smart_alerts.ai.features import (
    LOCAL_WINDOW,
    SECONDS_PER_DAY,
    hour_of_day,
    rolling_std,
    split_history,
)
from smart_alerts.ai.interface import (
    FLAG_NORMAL,
    FLAG_UNUSUAL,
    NotEnoughDataError,
    Scorer,
    ScoreRequest,
    ScoreResult,
    confidence_from_score,
)

MIN_FIT_DAYS = 2
MAD_TO_SD = 1.4826
TINY = 1e-9
FLAT_RATIO = 0.1  # local spread below 10% of normal at this hour looks stuck
NOISE_RATIO = 4.0  # local spread above 4x normal at this hour looks noisy
LEVEL_DAYS = 3


@dataclass(frozen=True)
class SeasonalModel:
    """Fitted parameters for one stream."""

    profile: np.ndarray  # expected offset from the daily level, per hour (24)
    spread: float  # robust standard deviation of residuals
    local_sd: np.ndarray  # typical short-window standard deviation, per hour (24)
    last_level: float
    trained_from: int
    trained_to: int
    points: int
    version: str


def _daily_level(ts: np.ndarray, vals: np.ndarray) -> np.ndarray:
    """Median of each calendar day, broadcast back to every point of that day."""
    days = ts // SECONDS_PER_DAY
    level = np.empty_like(vals)
    for day in np.unique(days):
        mask = days == day
        level[mask] = np.median(vals[mask])
    return level


def _per_hour_median(hours: np.ndarray, values: np.ndarray, default: float) -> np.ndarray:
    out = np.full(24, default, dtype=float)
    for h in range(24):
        selected = values[(hours == h) & ~np.isnan(values)]
        if selected.size:
            out[h] = float(np.median(selected))
    return out


def _local_spread(ts: np.ndarray, vals: np.ndarray, now: int, value: float) -> float:
    """Spread of the last LOCAL_WINDOW readings, or NaN if they are not recent.

    Only readings inside the expected time span of the window are used, so a
    sensor that was offline does not look "noisy" when it comes back (D-01).
    """
    if ts.size < LOCAL_WINDOW:
        return float("nan")
    interval = float(np.median(np.diff(ts[-50:])))
    recent = ts >= now - 1.5 * LOCAL_WINDOW * interval
    window = np.append(vals[recent][-(LOCAL_WINDOW - 1) :], value)
    return float(np.std(window)) if window.size >= LOCAL_WINDOW else float("nan")


class SeasonalBaselineScorer(Scorer):
    """Explainable per-stream seasonal baseline (Assignment 1 detector C)."""

    name = "seasonal"
    algorithm_version = "1.0"

    def __init__(self, k: float = 4.0) -> None:
        self.k = k
        self._models: dict[str, SeasonalModel] = {}

    def model_version(self, stream: str) -> str | None:
        model = self._models.get(stream)
        return model.version if model else None

    def fit(self, stream: str, history: Sequence[tuple[int, float]]) -> str:
        ts, vals = split_history(history)
        if ts.size == 0 or (ts[-1] - ts[0]) < MIN_FIT_DAYS * SECONDS_PER_DAY:
            raise NotEnoughDataError(f"{stream}: need at least {MIN_FIT_DAYS} days to fit")
        hours = hour_of_day(ts)
        level = _daily_level(ts, vals)
        offset = vals - level
        profile = _per_hour_median(hours, offset, default=0.0)
        resid = offset - profile[hours]
        spread = MAD_TO_SD * float(np.median(np.abs(resid - np.median(resid))))
        value_range = float(np.percentile(vals, 95) - np.percentile(vals, 5))
        spread = max(spread, 1e-3 * value_range, 1e-6)
        local_sd = _per_hour_median(hours, rolling_std(vals), default=0.0)
        version = f"seasonal-{self.algorithm_version}-k{self.k:g}:{stream}@{int(ts[-1])}"
        self._models[stream] = SeasonalModel(
            profile=profile,
            spread=spread,
            local_sd=local_sd,
            last_level=float(level[-1]),
            trained_from=int(ts[0]),
            trained_to=int(ts[-1]),
            points=int(ts.size),
            version=version,
        )
        return version

    def _model_for(self, request: ScoreRequest) -> SeasonalModel:
        model = self._models.get(request.stream)
        if model is None:
            self.fit(request.stream, request.history)
            model = self._models[request.stream]
        return model

    def _level(self, model: SeasonalModel, ts: np.ndarray, vals: np.ndarray, now: int) -> float:
        recent = ts >= now - LEVEL_DAYS * SECONDS_PER_DAY
        if not recent.any():
            return model.last_level
        return float(np.median(vals[recent] - model.profile[hour_of_day(ts[recent])]))

    def score(self, request: ScoreRequest) -> ScoreResult:
        started = time.perf_counter()
        model = self._model_for(request)
        ts, vals = split_history(request.history)
        hour = int(hour_of_day(request.timestamp))
        expected = self._level(model, ts, vals, request.timestamp) + model.profile[hour]
        z = (request.value - expected) / model.spread

        local = _local_spread(ts, vals, request.timestamp, request.value)
        usual = float(model.local_sd[hour])
        s_flat = s_noise = 0.0
        if usual > TINY and not np.isnan(local):
            s_flat = self.k * min(2.0, FLAT_RATIO * usual / (local + TINY))
            s_noise = self.k * min(2.0, local / (NOISE_RATIO * usual))

        score = max(abs(z), s_flat, s_noise)
        flag = FLAG_UNUSUAL if score >= self.k else FLAG_NORMAL
        reasons = self._reasons(z, s_flat, s_noise, hour, expected, request.value, flag)
        return ScoreResult(
            flag=flag,
            score=round(float(score), 4),
            cutoff=self.k,
            confidence=confidence_from_score(float(score), self.k),
            reasons=tuple(reasons),
            model_version=model.version,
            latency_ms=round((time.perf_counter() - started) * 1000, 3),
        )

    def _reasons(
        self,
        z: float,
        s_flat: float,
        s_noise: float,
        hour: int,
        expected: float,
        value: float,
        flag: str,
    ) -> list[str]:
        reasons = []
        if abs(z) >= self.k:
            reasons.append(
                f"{z:+.1f} sigma from normal for {hour:02d}:00 "
                f"(expected about {expected:.2f}, got {value:.2f})"
            )
        if s_flat >= self.k:
            reasons.append(f"value almost unchanged for the last {LOCAL_WINDOW} readings (stuck?)")
        if s_noise >= self.k:
            reasons.append(f"readings much noisier than usual for {hour:02d}:00")
        if flag == FLAG_NORMAL:
            reasons.append(f"within the learned range for {hour:02d}:00 ({z:+.1f} sigma)")
        return reasons
