"""Group F: AI-specific behaviour, using the real seasonal adapter."""

import pytest

from smart_alerts.ai.interface import ScoreRequest
from smart_alerts.ai.seasonal import SeasonalBaselineScorer
from tests.conftest import DAY, NOW, STREAM, expected_value, post, result, series

HISTORY = series()


def _model():
    m = SeasonalBaselineScorer()
    m.fit(STREAM, HISTORY)
    return m


def _req(value, ts=NOW, history=None):
    hist = history if history is not None else [p for p in HISTORY if p[0] >= ts - 3 * DAY]
    return ScoreRequest(STREAM, ts, value, tuple(hist))


def test_tc26_consistency_across_repeated_runs():
    model = _model()
    for value in (expected_value(NOW), expected_value(NOW) + 6):
        outs = {
            (r.flag, r.score, r.confidence) for r in (model.score(_req(value)) for _ in range(10))
        }
        assert len(outs) == 1  # number of different outputs recorded: 1


def test_tc27_small_input_changes_do_not_flip_result():
    model = _model()
    base = expected_value(NOW)
    hist = [p for p in HISTORY if p[0] >= NOW - 3 * DAY]
    flags = {
        model.score(_req(base)).flag,
        model.score(_req(base + 0.01)).flag,  # tiny value change
        model.score(_req(base, history=list(reversed(hist)))).flag,  # order change
        model.score(_req(round(base, 1))).flag,  # rounding/format change
    }
    assert flags == {"normal"}
    spike = {model.score(_req(base + 8)).flag, model.score(_req(base + 8.01)).flag}
    assert spike == {"unusual"}


def test_tc28_boundary_and_rare_inputs(make_workflow):
    model = _model()
    assert model.score(_req(-40.0)).flag == "unusual"  # valid boundary, far from normal
    assert model.score(_req(70.0)).flag == "unusual"
    short = model.score(_req(expected_value(NOW), history=HISTORY[-2:]))  # very short window
    assert short.flag in ("normal", "unusual") and 0.5 <= short.confidence <= 1
    empty = model.score(_req(expected_value(NOW), history=[]))
    assert empty.flag in ("normal", "unusual")
    wf = make_workflow()
    assert post(wf, 70.0).status_code == 201


def test_tc29_confidence_exactly_at_threshold(make_workflow, settings):
    from smart_alerts.ai.mock_scorer import MockScorer

    statuses = set()
    for i in range(5):
        wf = make_workflow(scorer=MockScorer(result=result(settings.confidence_threshold)))
        statuses.add(post(wf, 21.0, ts=NOW + i).body["check"]["status"])
    assert statuses == {"alert"}  # documented rule: confidence >= threshold is automatic


def test_tc30_not_enough_data_uses_rule(make_workflow):
    wf = make_workflow(history=False)
    body = post(wf, 21.0).body["check"]
    assert body["event"] == "warming_up" and body["flag"] == "not_scored"
    assert body["confidence"] is None and body["label"] == "Rule"
    assert post(wf, 38.0, ts=NOW + 900).body["check"]["status"] == "alert"


@pytest.mark.parametrize("hour", [0, 6, 12, 18])
def test_normal_values_not_flagged_at_any_hour(hour):
    model = _model()
    ts = NOW + hour * 3600
    assert model.score(_req(expected_value(ts), ts=ts)).flag == "normal"


def test_stuck_sensor_detected_although_in_range():
    model = _model()
    hist = [p for p in HISTORY if p[0] >= NOW - 3 * DAY][:-8]
    frozen = hist[-1][1]
    stuck = hist + [(hist[-1][0] + 900 * i, frozen) for i in range(1, 8)]
    ts = stuck[-1][0] + 900
    out = model.score(ScoreRequest(STREAM, ts, frozen, tuple(stuck)))
    assert out.flag == "unusual" and any("stuck" in r for r in out.reasons)
