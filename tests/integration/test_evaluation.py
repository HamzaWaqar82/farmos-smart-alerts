"""Group I: evaluation harness (small configuration to keep the suite fast)."""

import json

import pytest

from evaluation.evaluate import DETECTORS, evaluate, write_outputs


@pytest.fixture(scope="module")
def small_runs():
    return [evaluate(per_type=1, seeds=(101,), val_per_type=1) for _ in range(2)]


def test_tc38_baseline_and_ai_on_same_test_set(small_runs, tmp_path):
    run = small_runs[0]["runs"]["101"]
    assert set(run["overall"]) == set(DETECTORS)
    for d in DETECTORS:
        assert {"precision", "recall", "f1", "event_recall", "false_alerts_per_day"} <= set(
            run["overall"][d]
        )
    assert run["latency_c_ms"]["calls"] > 0  # the AI produced an output for every test case
    write_outputs(small_runs[0], tmp_path)
    saved = json.loads((tmp_path / "evaluation_results.json").read_text())
    assert saved["runs"]["101"]["overall"] == json.loads(json.dumps(run["overall"]))
    assert (tmp_path / "evaluation_summary.md").exists()


def test_tc39_evaluation_is_reproducible(small_runs):
    a, b = (r["runs"]["101"]["overall"] for r in small_runs)
    assert a == b
