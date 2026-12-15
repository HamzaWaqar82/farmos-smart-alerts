"""Group B (integration part) and Group D: integration and data."""

from smart_alerts.ai.interface import ScoreResult
from smart_alerts.ai.mock_scorer import MockScorer
from tests.conftest import MANAGER, NOW, SENSOR_KEY, STREAM, WORKER, post, read_log, result


def test_tc07_ai_output_breaking_business_rule_is_blocked(make_workflow, settings):
    bad = ScoreResult("unusual", 1.0, 4.0, 0.95, ("x",), "mock-1.0")  # unusual below cut-off
    wf = make_workflow(scorer=MockScorer(result=bad))
    body = post(wf, 21.0).body["check"]
    assert body["event"] == "rule_violation"
    assert body["source"] == "rule_fallback" and body["flag"] == "not_scored"
    assert wf.repo.outbox() == []
    assert any(e["event"] == "rule_violation" for e in wf.repo.events())
    assert "rule_violation" in read_log(settings)


def test_tc08_core_workflow_runs_with_ai_flag_off(make_workflow):
    mock = MockScorer(result=result(0.99))
    wf = make_workflow(scorer=mock, ai_enabled=False)
    normal = post(wf, 21.0)
    hot = post(wf, 38.0, ts=NOW + 900)
    assert normal.status_code == hot.status_code == 201
    assert mock.calls == []
    assert normal.body["check"]["status"] == "ok" and normal.body["check"]["label"] == "Rule"
    assert hot.body["check"]["status"] == "alert" and hot.body["check"]["source"] == "rule"
    assert [o["label"] for o in wf.repo.outbox()] == ["Rule"]


def test_tc16_ai_result_stored_with_metadata(make_workflow):
    wf = make_workflow()
    body = post(wf, 21.0).body
    row = wf.repo.result(body["check"]["result_id"])
    assert row["reading_id"] == body["reading_id"]
    assert row["flag"] in ("normal", "unusual")
    assert row["confidence"] is not None and row["model_version"].startswith("seasonal-")
    assert row["created"] == NOW and row["reading_timestamp"] == NOW
    assert row["latency_ms"] is not None and row["request_id"]


def test_tc17_logging_complete_and_safe(make_workflow, settings):
    wf = make_workflow()
    body = post(wf, 21.0, private_key=SENSOR_KEY, farmer_email="ali@farm.pk").body
    log = read_log(settings)
    line = next(line for line in log.splitlines() if '"event": "ai_check"' in line)
    for key in ("request_id", "flag", "confidence", "latency_ms", "model_version"):
        assert f'"{key}"' in line
    assert body["check"]["model_version"] in line
    assert SENSOR_KEY not in log and settings.scorer_api_key not in log
    assert "ali@farm.pk" not in log


def test_tc18_review_decisions_saved_as_feedback(make_workflow):
    wf = make_workflow(scorer=MockScorer(result=result(0.5)))
    r1 = post(wf, 21.0).body["check"]["result_id"]
    r2 = post(wf, 21.5, ts=NOW + 900).body["check"]["result_id"]
    wf.review(r1, MANAGER, "accept", note="heater failed")
    wf.review(r2, WORKER, "edit", corrected_flag="normal", note="door was open")
    fb = wf.repo.feedback()
    assert [(f["uid"], f["action"]) for f in fb] == [(MANAGER, "accept"), (WORKER, "edit")]
    assert fb[1]["corrected_flag"] == "normal" and all(f["created"] == NOW for f in fb)
    assert fb[0]["log_id"] is not None and fb[1]["log_id"] is None
    assert wf.repo.result(r2)["review_status"] == "corrected"
    assert wf.repo.review_queue() == []


def test_tc19_existing_records_unchanged_by_ai(make_workflow):
    wf = make_workflow(shadow=None)
    before = wf.repo.all_readings_snapshot()
    post(wf, 21.0)
    post(wf, 60.0, ts=NOW + 900)  # unusual reading
    after = wf.repo.all_readings_snapshot()
    assert after[: len(before)] == before
    assert len(after) == len(before) + 2


def test_shadow_scorer_never_changes_decision(make_workflow):
    shadow = MockScorer(result=result(0.99))
    wf = make_workflow(scorer=MockScorer(result=result(0.9, "normal")), shadow=shadow)
    body = post(wf, 21.0).body["check"]
    assert body["status"] == "ok" and len(shadow.calls) == 1
    assert wf.repo.outbox() == []


def test_stream_key_wrong_stream_name(make_workflow):
    wf = make_workflow()
    assert wf.post_reading(STREAM, None, SENSOR_KEY).status_code == 400
