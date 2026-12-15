"""Group E: failure injection. Each test causes the fault for real."""

import time

from smart_alerts.ai.http_scorer import HttpScorer
from smart_alerts.ai.interface import ScoreRequest, ScoreResult
from smart_alerts.ai.mock_scorer import MockScorer
from smart_alerts.ai.seasonal import SeasonalBaselineScorer
from smart_alerts.ai.service import start_service
from smart_alerts.rules.validation import Reading
from tests.conftest import API_KEY, NOW, SENSOR_KEY, STREAM, expected_value, post, read_log, series


class SlowScorer(SeasonalBaselineScorer):
    """Real model behind the real service, but slower than the time limit."""

    def score(self, request: ScoreRequest) -> ScoreResult:
        time.sleep(0.5)
        return super().score(request)


def _service(model, key=API_KEY):
    model.fit(STREAM, series())
    return start_service(model, key)


def test_tc20_model_service_unavailable(make_workflow, settings):
    server = _service(SeasonalBaselineScorer())
    url = f"http://127.0.0.1:{server.server_port}"
    wf = make_workflow(scorer=HttpScorer(url, API_KEY, timeout_s=1.0))
    first = post(wf, expected_value(NOW)).body["check"]  # normal reading, no alert yet
    assert first["event"] == "scored" and first["status"] == "ok"  # works while running
    server.shutdown()
    server.server_close()  # stop the model service
    hot = post(wf, 38.0, ts=NOW + 900)
    later = post(wf, 21.0, ts=NOW + 1800)
    assert hot.status_code == later.status_code == 201  # system stays usable
    assert hot.body["check"]["event"] == "unavailable"
    assert hot.body["check"]["source"] == "rule"  # rule fired, so rule decides
    assert later.body["check"]["source"] == "rule_fallback"
    mail = wf.repo.outbox()[-1]
    assert mail["label"] == "Rule" and "AI scoring was unavailable" in mail["body"]
    assert "greater than 35" in mail["body"] and "less than 5" not in mail["body"]  # D-04
    assert '"outcome": "unavailable"' in read_log(settings)


def test_tc21_response_exceeds_allowed_latency(make_workflow, settings):
    server = _service(SlowScorer())
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        wf = make_workflow(scorer=HttpScorer(url, API_KEY, timeout_s=settings.timeout_s))
        t0 = time.perf_counter()
        body = post(wf, 21.0).body["check"]
        elapsed = time.perf_counter() - t0
    finally:
        server.shutdown()
    assert body["event"] == "timeout" and body["source"] == "rule_fallback"
    assert elapsed < 0.5
    events = [e for e in wf.repo.events() if e["event"] == "timeout"]
    assert events and events[0]["latency_ms"] >= settings.timeout_s * 1000 * 0.9


def test_tc22_bad_input_reaches_ai_layer_directly(make_workflow, settings):
    mock = MockScorer()
    wf = make_workflow(scorer=mock)
    stream = wf.repo.stream(STREAM)
    for bad in (
        Reading(STREAM, NOW, float("nan")),
        Reading(STREAM, NOW, 999.0),
        {"value": 20},
        Reading(STREAM, 5, 20.0),
    ):
        outcome = wf.check.check(stream, 0, bad, rule_fired=False)  # type: ignore[arg-type]
        assert outcome.event == "invalid_input"
    assert mock.calls == []
    assert read_log(settings).count('"outcome": "invalid_input"') == 4


def test_tc23_output_violates_business_rule(make_workflow):
    wf = make_workflow(scorer=MockScorer(result=ScoreResult("broken", 9, 4, 3.0, (), "m")))
    body = post(wf, 21.0).body["check"]
    assert body["event"] == "rule_violation" and body["source"] == "rule_fallback"
    queue = wf.repo.review_queue()
    assert [q["id"] for q in queue] == [body["result_id"]]  # flagged for review
    assert wf.repo.outbox() == []


def test_tc24_sensitive_data_never_sent_to_ai(make_workflow, settings):
    mock = MockScorer()
    wf = make_workflow(scorer=mock)
    post(wf, 21.0, private_key=SENSOR_KEY, owner="Ali Khan", phone="03001234567")
    sent = mock.calls[0]
    assert set(vars(sent)) == {"stream", "timestamp", "value", "history"}
    flat = repr(sent)
    assert SENSOR_KEY not in flat and "Ali Khan" not in flat and "03001234567" not in flat
    log = read_log(settings)
    assert SENSOR_KEY not in log and "Ali Khan" not in log


def test_tc25_invalid_api_credentials(make_workflow, settings):
    server = _service(SeasonalBaselineScorer(), key="the-real-service-key")
    try:
        url = f"http://127.0.0.1:{server.server_port}"
        wf = make_workflow(scorer=HttpScorer(url, settings.scorer_api_key, timeout_s=1.0))
        body = post(wf, 21.0).body["check"]
    finally:
        server.shutdown()
    assert body["event"] == "auth_error" and body["source"] == "rule_fallback"
    log = read_log(settings)
    assert settings.scorer_api_key not in log and "the-real-service-key" not in log
    assert '"outcome": "auth_error"' in log
