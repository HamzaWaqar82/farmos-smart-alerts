"""Full-scale evaluation: baseline rules vs. AI detectors on the same test streams.

Usage:  python -m evaluation.evaluate            (writes results/ files)
        python -m evaluation.evaluate --quick    (small run used by the tests)

Detectors
  A  farmOS fixed rule (existing system, the baseline)
  B  fixed rule tightened to the calibration min/max (non-AI improvement)
  C  seasonal baseline + robust z-score (primary AI adapter, the real code)
  D  Isolation Forest (shadow AI adapter, the real code)
  E  hybrid as deployed: A, or C when confidence >= threshold; C below the
     threshold goes to human review; readings after gaps are not scored (BR-6)
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import time
import tracemalloc
from pathlib import Path
from typing import Any

import numpy as np
import sklearn

from evaluation.dataset import (
    CALIBRATION_DAYS,
    DAY,
    FAULT_TYPES,
    HOUR,
    SENSOR_TYPES,
    START,
    Stream,
    make_dataset,
)
from smart_alerts.ai.iforest import IsolationForestScorer
from smart_alerts.ai.interface import FLAG_UNUSUAL, ScoreRequest
from smart_alerts.ai.seasonal import SeasonalBaselineScorer

VALIDATION_SEED = 11
TEST_SEEDS = (101, 202, 303)
K_GRID = (3.0, 4.0, 5.0, 6.0)
Q_GRID = (0.99, 0.995, 0.999)
CONFIDENCE_THRESHOLD = 0.6
MAX_FALSE_PER_DAY = 1.0  # REQ-08
TOLERANCE_S = HOUR
DETECTORS = ("A", "B", "C", "D", "E")
NAMES = {
    "A": "A. farmOS fixed rule (baseline)",
    "B": "B. Fixed rule, tightened",
    "C": "C. Seasonal baseline (AI)",
    "D": "D. Isolation Forest (AI, shadow)",
    "E": "E. Hybrid as deployed (A + confident C)",
}


# --------------------------------------------------------------------- scoring
def _split(stream: Stream) -> int:
    return int(np.searchsorted(stream.ts, START + CALIBRATION_DAYS * DAY))


def rule_flags(stream: Stream) -> np.ndarray:
    """Detector A on every point."""
    s = stream.sensor
    return (stream.values < s.rule_low) | (stream.values > s.rule_high)


def tightened_flags(stream: Stream) -> np.ndarray:
    """Detector B: calibration min/max widened by one unit."""
    cal = stream.values[: _split(stream)]
    u = stream.sensor.unit_scale
    return (stream.values < cal.min() - u) | (stream.values > cal.max() + u)


def seasonal_scores(stream: Stream, k: float) -> dict[str, np.ndarray]:
    """Run the real SeasonalBaselineScorer adapter on every test reading."""
    cut = _split(stream)
    scorer = SeasonalBaselineScorer(k=k)
    pairs = np.column_stack([stream.ts, stream.values])
    scorer.fit(stream.name, pairs[:cut])
    n = stream.ts.size
    flags = np.zeros(n, dtype=bool)
    conf = np.zeros(n)
    latency = np.full(n, np.nan)
    for i in range(cut, n):
        j0 = int(np.searchsorted(stream.ts, stream.ts[i] - 3 * DAY))
        req = ScoreRequest(stream.name, int(stream.ts[i]), float(stream.values[i]), pairs[j0:i])
        t0 = time.perf_counter()
        res = scorer.score(req)
        latency[i] = (time.perf_counter() - t0) * 1000
        flags[i] = res.flag == FLAG_UNUSUAL
        conf[i] = res.confidence
    return {"flags": flags, "confidence": conf, "latency_ms": latency}


def forest_scores(stream: Stream) -> tuple[np.ndarray, dict[float, float], IsolationForestScorer]:
    """Fit the real IsolationForestScorer on calibration data and batch-score the stream."""
    cut = _split(stream)
    scorer = IsolationForestScorer()
    pairs = np.column_stack([stream.ts, stream.values])
    scorer.fit(stream.name, pairs[:cut])
    scores = scorer.score_values(stream.name, stream.ts, stream.values)
    train = scores[:cut]
    train = train[~np.isnan(train)]
    cutoffs = {q: float(np.quantile(train, q)) for q in Q_GRID}
    return scores, cutoffs, scorer


def not_scored_mask(stream: Stream, max_missing: float = 0.2) -> np.ndarray:
    """BR-6: True where more than ``max_missing`` of the last 24 h is missing."""
    counts = np.arange(stream.ts.size) - np.searchsorted(stream.ts, stream.ts - DAY)
    expected = DAY / stream.sensor.interval_s
    return 1 - counts / expected > max_missing


# --------------------------------------------------------------------- metrics
def metrics(stream: Stream, flags: np.ndarray) -> dict[str, Any]:
    """Point and event metrics on the test part of one stream."""
    cut = _split(stream)
    f, lab, ts = flags[cut:], stream.label[cut:], stream.ts[cut:]
    truth = lab > 0
    near_event = np.zeros(ts.size, dtype=bool)
    caught, delays, missed = [], [], []
    for ev in stream.events:
        window = (ts >= ev["start"]) & (ts <= ev["end"] + TOLERANCE_S)
        near_event |= window
        hit = np.flatnonzero(window & f)
        if hit.size:
            caught.append(ev)
            delays.append((ts[hit[0]] - ev["start"]) / 60)
        else:
            missed.append(ev)
    false = f & ~near_event
    episodes = int(np.sum(false & ~np.concatenate([[False], false[:-1]])))
    return {
        "tp": int(np.sum(f & truth)),
        "fp": int(np.sum(f & ~truth)),
        "fn": int(np.sum(~f & truth)),
        "events": len(stream.events),
        "caught": len(caught),
        "caught_types": [e["type"] for e in caught],
        "missed": missed,
        "delays": delays,
        "false_episodes": episodes,
        "false_mask": false,
        "days": (ts[-1] - ts[0]) / DAY,
    }


def aggregate(per_stream: list[dict[str, Any]]) -> dict[str, float]:
    """Combine per-stream metrics into one row."""
    tp = sum(m["tp"] for m in per_stream)
    fp = sum(m["fp"] for m in per_stream)
    fn = sum(m["fn"] for m in per_stream)
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    events = sum(m["events"] for m in per_stream)
    caught = sum(m["caught"] for m in per_stream)
    delays = [d for m in per_stream for d in m["delays"]]
    return {
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
        "events": events,
        "event_recall": round(caught / events, 3) if events else 0.0,
        "false_alerts_per_day": round(
            sum(m["false_episodes"] for m in per_stream) / sum(m["days"] for m in per_stream), 3
        ),
        "median_delay_min": round(float(np.median(delays)), 1) if delays else None,
    }


# ------------------------------------------------------------------- pipeline
def tune(validation: list[Stream]) -> dict[str, Any]:
    """Pick k for C and the quantile for D on validation streams only.

    Rule: highest point F1 among settings with at most MAX_FALSE_PER_DAY false
    alerts per stream-day (REQ-08). The whole grid is returned for the report.
    """
    table: dict[str, dict[str, Any]] = {}
    best_k, best_f1 = K_GRID[-1], -1.0
    for k in K_GRID:
        agg = aggregate([metrics(s, seasonal_scores(s, k)["flags"]) for s in validation])
        table[f"C k={k:g}"] = agg
        if agg["false_alerts_per_day"] <= MAX_FALSE_PER_DAY and agg["f1"] > best_f1:
            best_k, best_f1 = k, agg["f1"]
    forests = [forest_scores(s) for s in validation]
    best_q, best_qf1 = Q_GRID[-1], -1.0
    for q in Q_GRID:
        rows = [
            metrics(s, sc >= cut[q]) for s, (sc, cut, _) in zip(validation, forests, strict=True)
        ]
        agg = aggregate(rows)
        table[f"D q={q:g}"] = agg
        if agg["false_alerts_per_day"] <= MAX_FALSE_PER_DAY and agg["f1"] > best_qf1:
            best_q, best_qf1 = q, agg["f1"]
    return {"k": best_k, "quantile": best_q, "table": table}


def run_streams(streams: list[Stream], k: float, q: float) -> dict[str, Any]:
    """Score every stream with all detectors; collect metrics, latency and errors."""
    per: dict[str, list[dict[str, Any]]] = {d: [] for d in DETECTORS}
    lat_c: list[float] = []
    review_items = 0
    errors: list[dict[str, Any]] = []
    for s in streams:
        c = seasonal_scores(s, k)
        lat_c.extend(c["latency_ms"][~np.isnan(c["latency_ms"])].tolist())
        d_scores, d_cut, _ = forest_scores(s)
        flags = {
            "A": rule_flags(s),
            "B": tightened_flags(s),
            "C": c["flags"],
            "D": d_scores >= d_cut[q],
        }
        skip = not_scored_mask(s)
        confident = c["flags"] & (c["confidence"] >= CONFIDENCE_THRESHOLD) & ~skip
        flags["E"] = flags["A"] | confident
        review_items += int(np.sum(c["flags"] & (c["confidence"] < CONFIDENCE_THRESHOLD) & ~skip))
        for d in DETECTORS:
            m = metrics(s, flags[d])
            m["stream"], m["sensor"], m["group"] = s.name, s.sensor.name, s.sensor.group
            per[d].append(m)
        errors.extend(_error_cases(s, per["C"][-1], c))
    return {"per": per, "latency_c": lat_c, "review_items": review_items, "errors": errors}


def _error_cases(s: Stream, m: dict[str, Any], c: dict[str, np.ndarray]) -> list[dict[str, Any]]:
    cases = [
        {
            "kind": "missed_event",
            "stream": s.name,
            "sensor": s.sensor.name,
            "fault": e["type"],
            "start_hour": int((e["start"] % DAY) // HOUR),
            "duration_h": round((e["end"] - e["start"]) / HOUR, 1),
        }
        for e in m["missed"]
    ]
    cut = _split(s)
    false_idx = np.flatnonzero(m["false_mask"]) + cut
    for i in false_idx[:3]:
        cases.append(
            {
                "kind": "false_alert",
                "stream": s.name,
                "sensor": s.sensor.name,
                "fault": "",
                "start_hour": int((s.ts[i] % DAY) // HOUR),
                "value": round(float(s.values[i]), 2),
                "confidence": round(float(c["confidence"][i]), 3),
                "after_gap": bool(i > 0 and s.ts[i] - s.ts[i - 1] > 2 * s.sensor.interval_s),
            }
        )
    return cases


def by_group(per: dict[str, list[dict[str, Any]]]) -> dict[str, Any]:
    """Event recall and false alerts per sensor type, per common/rare group, per fault type."""
    out: dict[str, Any] = {"sensor": {}, "group": {}, "fault": {}}
    for d in DETECTORS:
        for key, field_name in (("sensor", "sensor"), ("group", "group")):
            for value in sorted({m[field_name] for m in per[d]}):
                rows = [m for m in per[d] if m[field_name] == value]
                out[key].setdefault(value, {})[d] = aggregate(rows)
        for ft in FAULT_TYPES:
            total = sum(1 for m in per[d] for e in m["missed"] if e["type"] == ft) + sum(
                m["caught_types"].count(ft) for m in per[d]
            )
            caught = sum(m["caught_types"].count(ft) for m in per[d])
            out["fault"].setdefault(ft, {})[d] = {"caught": caught, "total": total}
    return out


def memory_probe(stream: Stream, k: float) -> dict[str, float]:
    """Peak Python memory (tracemalloc) to fit and score one stream with C and D."""
    out = {}
    for name, fn in (
        ("C", lambda: seasonal_scores(stream, k)),
        ("D", lambda: forest_scores(stream)),
    ):
        tracemalloc.start()
        t0 = time.perf_counter()
        fn()
        elapsed = time.perf_counter() - t0
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        out[f"{name}_peak_mb"] = round(peak / 1e6, 2)
        out[f"{name}_seconds_per_stream"] = round(elapsed, 3)
    return out


def forest_call_latency(stream: Stream, samples: int = 300) -> list[float]:
    """Per-request latency of the real IsolationForestScorer.score() path."""
    _, _, scorer = forest_scores(stream)
    pairs = np.column_stack([stream.ts, stream.values])
    cut = _split(stream)
    out = []
    for i in range(cut, min(stream.ts.size, cut + samples)):
        req = ScoreRequest(
            stream.name, int(stream.ts[i]), float(stream.values[i]), pairs[i - 20 : i]
        )
        t0 = time.perf_counter()
        scorer.score(req)
        out.append((time.perf_counter() - t0) * 1000)
    return out


def percentile(values: list[float], p: float) -> float:
    """Rounded percentile helper."""
    return round(float(np.percentile(values, p)), 4) if values else 0.0


def evaluate(per_type: int = 15, seeds: tuple[int, ...] = TEST_SEEDS, val_per_type: int = 5):
    """Run tuning plus all test seeds; return a JSON-serialisable result dict."""
    started = time.time()
    validation = make_dataset(VALIDATION_SEED, val_per_type, "val")
    chosen = tune(validation)
    runs = {}
    for seed in seeds:
        streams = make_dataset(seed, per_type, f"s{seed}")
        r = run_streams(streams, chosen["k"], chosen["quantile"])
        runs[seed] = {
            "overall": {d: aggregate(r["per"][d]) for d in DETECTORS},
            "groups": by_group(r["per"]),
            "latency_c_ms": {
                "mean": round(statistics.fmean(r["latency_c"]), 4),
                "p95": percentile(r["latency_c"], 95),
                "max": round(max(r["latency_c"]), 4),
                "calls": len(r["latency_c"]),
            },
            "review_items": r["review_items"],
            "errors": r["errors"],
            "streams": len(streams),
            "readings": int(sum(s.ts.size for s in streams)),
        }
    first = make_dataset(seeds[0], 1, "probe")[0]
    lat_d = forest_call_latency(first)
    variation = {
        d: {
            metric: {
                "mean": round(statistics.fmean(runs[s]["overall"][d][metric] for s in seeds), 3),
                "sd": round(statistics.pstdev(runs[s]["overall"][d][metric] for s in seeds), 3),
            }
            for metric in ("f1", "event_recall", "false_alerts_per_day")
        }
        for d in DETECTORS
    }
    return {
        "config": {
            "validation_seed": VALIDATION_SEED,
            "test_seeds": list(seeds),
            "streams_per_type": per_type,
            "validation_streams_per_type": val_per_type,
            "sensor_types": list(SENSOR_TYPES),
            "chosen": {"k": chosen["k"], "quantile": chosen["quantile"]},
            "tuning_table": chosen["table"],
            "confidence_threshold": CONFIDENCE_THRESHOLD,
            "python": platform.python_version(),
            "numpy": np.__version__,
            "scikit_learn": sklearn.__version__,
            "machine": platform.machine(),
        },
        "runs": {str(k): v for k, v in runs.items()},
        "variation": variation,
        "latency_d_ms": {"mean": round(statistics.fmean(lat_d), 4), "p95": percentile(lat_d, 95)},
        "memory": memory_probe(first, chosen["k"]),
        "elapsed_s": round(time.time() - started, 1),
    }


def write_outputs(result: dict[str, Any], out_dir: Path) -> None:
    """Save JSON, a Markdown summary and the error cases CSV."""
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "evaluation_results.json").write_text(json.dumps(result, indent=2, default=str))
    seed = str(result["config"]["test_seeds"][0])
    run = result["runs"][seed]
    lines = [
        f"# Evaluation summary (seed {seed}, chosen {result['config']['chosen']})",
        "",
        "| Detector | Precision | Recall | F1 | Event recall | False alerts/day "
        "| Median delay (min) |",
        "|---|---|---|---|---|---|---|",
    ]
    for d in DETECTORS:
        o = run["overall"][d]
        lines.append(
            f"| {NAMES[d]} | {o['precision']} | {o['recall']} | {o['f1']} | {o['event_recall']} | "
            f"{o['false_alerts_per_day']} | {o['median_delay_min']} |"
        )
    (out_dir / "evaluation_summary.md").write_text("\n".join(lines) + "\n")
    keys = [
        "kind",
        "stream",
        "sensor",
        "fault",
        "start_hour",
        "duration_h",
        "value",
        "confidence",
        "after_gap",
    ]
    rows = [",".join(keys)] + [",".join(str(e.get(k, "")) for k in keys) for e in run["errors"]]
    (out_dir / "error_cases.csv").write_text("\n".join(rows) + "\n")


def main() -> None:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--quick", action="store_true", help="small run (2 streams/type, 1 seed)")
    parser.add_argument("--out", default="results")
    args = parser.parse_args()
    if args.quick:
        result = evaluate(per_type=2, seeds=(TEST_SEEDS[0],), val_per_type=1)
    else:
        result = evaluate()
    write_outputs(result, Path(args.out))
    print((Path(args.out) / "evaluation_summary.md").read_text())
    print(f"elapsed {result['elapsed_s']} s")


if __name__ == "__main__":
    main()
