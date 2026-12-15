"""Human-review load of the deployed hybrid (E) per sensor type, test seed 101.

Usage:  PYTHONPATH=src:. python -m evaluation.review_load
Counts readings that the seasonal model flags with confidence below the
threshold (these go to the Review Queue instead of an e-mail).
"""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path

import numpy as np

from evaluation.dataset import make_dataset
from evaluation.evaluate import CONFIDENCE_THRESHOLD, _split, not_scored_mask, seasonal_scores


def main() -> None:
    """Print and save review items per stream-day for each sensor type."""
    chosen = json.loads(Path("results/evaluation_results.json").read_text())["config"]["chosen"]
    items: dict[str, int] = defaultdict(int)
    days: dict[str, float] = defaultdict(float)
    for s in make_dataset(101, 15, "s101"):
        c = seasonal_scores(s, chosen["k"])
        low = c["flags"] & (c["confidence"] < CONFIDENCE_THRESHOLD) & ~not_scored_mask(s)
        items[s.sensor.name] += int(np.sum(low))
        cut = _split(s)
        days[s.sensor.name] += (s.ts[-1] - s.ts[cut]) / 86_400
    out = {k: {"items": items[k], "per_stream_day": round(items[k] / days[k], 2)} for k in items}
    Path("results/review_load.json").write_text(json.dumps(out, indent=2))
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
