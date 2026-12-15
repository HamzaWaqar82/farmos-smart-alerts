"""Synthetic farm-sensor dataset with labelled, injected faults (Assignment 3 version).

Larger and more varied than the Assignment 1 pilot (one sensor type, 10 test
streams): four sensor types with different shapes and sampling rates, sensor
offline gaps, timestamp jitter, and six fault types including a new rare one
(calibration offset). Everything is generated from a seed, so it is
reproducible; no external data is used.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

DAY = 86_400
HOUR = 3_600
START = 1_767_225_600  # 2026-01-01 00:00 UTC
DAYS = 30
CALIBRATION_DAYS = 10
EVENTS_PER_STREAM = 12

FAULT_TYPES = ("spike", "stuck", "drift", "noise", "dropout", "offset")
FAULT_WEIGHTS = (0.30, 0.20, 0.15, 0.15, 0.10, 0.10)


@dataclass(frozen=True)
class SensorType:
    """How one kind of sensor behaves and which fixed rule farmOS would use."""

    name: str
    interval_s: int
    unit_scale: float  # size of "one unit" used to size faults
    rule_low: float  # farmOS fixed rule: alert if value < rule_low
    rule_high: float  # ... or value > rule_high
    valid_min: float
    valid_max: float
    group: str  # "common" or "rare"


SENSOR_TYPES = {
    "temperature": SensorType("temperature", 900, 1.0, 5.0, 35.0, -40.0, 70.0, "common"),
    "humidity": SensorType("humidity", 900, 2.5, 20.0, 99.0, 0.0, 100.0, "common"),
    "soil_moisture": SensorType("soil_moisture", 1800, 1.5, 8.0, 60.0, 0.0, 100.0, "rare"),
    "light": SensorType("light", 600, 3.0, -1.0, 120.0, 0.0, 200.0, "rare"),
}


@dataclass
class Stream:
    """One generated stream: timestamps, values and per-point fault labels."""

    name: str
    sensor: SensorType
    ts: np.ndarray
    values: np.ndarray
    label: np.ndarray  # 0 = normal, else event number (1..n)
    fault_type: np.ndarray  # "" or one of FAULT_TYPES
    events: list[dict] = field(default_factory=list)


def _base_signal(kind: str, t: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    hours = (t % DAY) / HOUR
    days = (t - START) / DAY
    if kind == "temperature":
        base, amp = rng.uniform(18, 24), rng.uniform(4, 7)
        trend = rng.uniform(-2, 2) / 30 * days
        return (
            base + trend + amp * np.sin(2 * np.pi * (hours - 9) / 24) + rng.normal(0, 0.3, t.size)
        )
    if kind == "humidity":
        base, amp = rng.uniform(60, 75), rng.uniform(10, 18)
        y = base - amp * np.sin(2 * np.pi * (hours - 9) / 24) + rng.normal(0, 1.0, t.size)
        return np.clip(y, 0, 100)
    if kind == "soil_moisture":
        y = np.empty(t.size)
        level = rng.uniform(30, 40)
        next_irrigation = rng.uniform(2, 4) * DAY
        last = t[0]
        for i, ti in enumerate(t):
            level *= np.exp(-0.06 * (ti - last) / DAY)
            if ti - t[0] >= next_irrigation:
                level += rng.uniform(8, 15)
                next_irrigation += rng.uniform(2, 4) * DAY
            last = ti
            y[i] = level
        return np.clip(y + rng.normal(0, 0.2, t.size), 0, 100)
    # light (kilolux): zero at night, bell curve in daytime scaled by daily cloudiness
    cloud = rng.uniform(0.4, 1.0, DAYS + 2)[np.floor(days).astype(int)]
    peak = rng.uniform(60, 90)
    day_shape = np.clip(np.sin(np.pi * (hours - 6) / 12), 0, None)
    y = peak * cloud * day_shape
    y = y + np.where(day_shape > 0, rng.normal(0, 1.0, t.size), 0.0)
    return np.clip(y, 0, None)


def _inject(stream: Stream, rng: np.random.Generator) -> None:
    t, v, s = stream.ts, stream.values, stream.sensor
    u = s.unit_scale
    first = np.searchsorted(t, START + CALIBRATION_DAYS * DAY)
    usable = np.arange(first, t.size - 1)
    slot = usable.size // EVENTS_PER_STREAM
    for e in range(EVENTS_PER_STREAM):
        kind = rng.choice(FAULT_TYPES, p=FAULT_WEIGHTS)
        lo = usable[e * slot] + 4
        start = int(rng.integers(lo, lo + max(1, slot // 3)))
        points_per_hour = HOUR // s.interval_s
        if kind == "spike":
            idx = np.array([start])
            v[idx] += rng.choice([-1, 1]) * rng.uniform(4, 8) * u
        elif kind == "stuck":
            idx = np.arange(start, start + int(rng.uniform(4, 12) * points_per_hour))
            v[idx] = v[start]
        elif kind == "drift":
            idx = np.arange(start, start + 24 * points_per_hour)
            v[idx] += np.linspace(0, 5 * u, idx.size)
        elif kind == "noise":
            idx = np.arange(start, start + 6 * points_per_hour)
            v[idx] += rng.normal(0, 2 * u, idx.size)
        elif kind == "dropout":
            idx = np.arange(start, start + int(rng.uniform(1, 3) * points_per_hour))
            v[idx] = 0.0
        else:  # offset: calibration shift
            idx = np.arange(start, start + int(rng.uniform(6, 12) * points_per_hour))
            v[idx] += rng.choice([-1, 1]) * 3 * u
        idx = idx[idx < t.size]
        stream.label[idx] = e + 1
        stream.fault_type[idx] = kind
        stream.events.append(
            {"event": e + 1, "type": str(kind), "start": int(t[idx[0]]), "end": int(t[idx[-1]])}
        )
    np.clip(v, s.valid_min, s.valid_max, out=v)


def _gaps(t: np.ndarray, rng: np.random.Generator, interval: int) -> np.ndarray:
    """Remove 1-2 offline periods of 2-6 h each (sensor not sending)."""
    keep = np.ones(t.size, dtype=bool)
    for _ in range(int(rng.integers(1, 3))):
        start = int(rng.integers(t.size // 5, t.size - 50))
        keep[start : start + int(rng.uniform(2, 6) * HOUR / interval)] = False
    return keep


def make_stream(name: str, kind: str, rng: np.random.Generator, faults: bool = True) -> Stream:
    """Generate one stream; ``faults=False`` gives a clean stream."""
    sensor = SENSOR_TYPES[kind]
    t = np.arange(START, START + DAYS * DAY, sensor.interval_s, dtype=np.int64)
    t = t + rng.integers(-30, 31, t.size)  # timestamp jitter
    v = _base_signal(kind, t, rng)
    stream = Stream(
        name, sensor, t, v, np.zeros(t.size, dtype=int), np.full(t.size, "", dtype=object)
    )
    if faults:
        _inject(stream, rng)
    keep = _gaps(t, rng, sensor.interval_s)
    stream.ts, stream.values = stream.ts[keep], stream.values[keep]
    stream.label, stream.fault_type = stream.label[keep], stream.fault_type[keep]
    stream.events = [e for e in stream.events if (stream.label == e["event"]).any()]
    return stream


def make_dataset(seed: int, per_type: int, prefix: str) -> list[Stream]:
    """``per_type`` streams of every sensor type, generated from ``seed``."""
    rng = np.random.default_rng(seed)
    return [
        make_stream(f"{prefix}_{kind}_{i:02d}", kind, rng)
        for kind in SENSOR_TYPES
        for i in range(per_type)
    ]
