"""Feature helpers shared by the AI adapters (pure functions, no I/O)."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

SECONDS_PER_DAY = 86_400
SECONDS_PER_HOUR = 3_600
LOCAL_WINDOW = 8
FEATURE_WINDOW = 12


def hour_of_day(timestamps: np.ndarray | int) -> np.ndarray | int:
    """Return the hour (0-23, UTC) for one timestamp or an array of timestamps."""
    return (np.asarray(timestamps) % SECONDS_PER_DAY) // SECONDS_PER_HOUR


def split_history(history: Sequence[tuple[int, float]]) -> tuple[np.ndarray, np.ndarray]:
    """Convert ``[(ts, value), ...]`` into two NumPy arrays sorted by time."""
    if len(history) == 0:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=float)
    arr = np.asarray(history, dtype=float)
    order = np.argsort(arr[:, 0], kind="stable")
    return arr[order, 0].astype(np.int64), arr[order, 1]


def rolling_std(values: np.ndarray, window: int = LOCAL_WINDOW) -> np.ndarray:
    """Standard deviation of each trailing window; NaN until the window is full."""
    out = np.full(values.shape, np.nan)
    if values.size < window:
        return out
    view = np.lib.stride_tricks.sliding_window_view(values, window)
    out[window - 1 :] = view.std(axis=1)
    return out


def window_features(values: np.ndarray, hour: int) -> np.ndarray:
    """Seven features for the last value of ``values`` (used by Isolation Forest).

    Features: value, 1-step change, 4-step change, local standard deviation,
    deviation from the local median, and the hour encoded as sine and cosine.
    """
    v = values[-FEATURE_WINDOW:]
    current = v[-1]
    diff1 = current - v[-2] if v.size >= 2 else 0.0
    diff4 = current - v[-5] if v.size >= 5 else diff1
    local_sd = float(np.std(v[-LOCAL_WINDOW:]))
    dev_median = current - float(np.median(v))
    angle = 2 * np.pi * hour / 24
    return np.array([current, diff1, diff4, local_sd, dev_median, np.sin(angle), np.cos(angle)])
