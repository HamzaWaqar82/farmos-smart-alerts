"""Group C: AI component and adapter."""

import json
import time
from dataclasses import fields

import pytest

from smart_alerts.ai.factory import build_scorer
from smart_alerts.ai.http_scorer import HttpScorer, parse_result
from smart_alerts.ai.iforest import IsolationForestScorer
from smart_alerts.ai.interface import (
    MalformedResponseError,
    NotEnoughDataError,
    ScoreRequest,
    ScoreResult,
)
from smart_alerts.ai.mock_scorer import MockScorer
from smart_alerts.ai.null_scorer import NullScorer
from smart_alerts.ai.seasonal import SeasonalBaselineScorer
from smart_alerts.ai.service import start_service
from smart_alerts.config.settings import ConfigError
from tests.conftest import API_KEY, NOW, STREAM, expected_value, post, read_log, result, series

HISTORY = series()


def _request(value=None, ts=NOW):
    value = expected_value(ts) if value is None else value
    return ScoreRequest(STREAM, ts, value, tuple(p for p in HISTORY if p[0] >= ts - 3 * 86_400))


@pytest.mark.parametrize(
    "scorer", [SeasonalBaselineScorer(), IsolationForestScorer(), MockScorer()]
)
def test_tc09_adapter_returns_standard_result(scorer):
    if not isinstance(scorer, MockScorer):
        scorer.fit(STREAM, HISTORY)
    out = scorer.score(_request(21.0))
    assert isinstance(out, ScoreResult)
    names = {f.name for f in fields(out)}
    assert {"flag", "confidence", "model_version", "latency_ms", "score", "reasons"} <= names
    assert out.model_version and 0 <= out.confidence <= 1 and out.latency_ms >= 0


def test_tc10_provider_swapped_by_configuration_only(make_workflow, settings):
    versions = {}
    for name in ("seasonal", "iforest", "null"):
        scorer = build_scorer(name, settings)
        wf = make_workflow(scorer=scorer)
        body = post(wf, 21.0).body
        assert body["stored"] == 1
        versions[name] = body["check"]["model_version"]
        log = read_log(settings)
        assert body["check"]["event"] in log
    assert versions["seasonal"].startswith("seasonal-")
    assert versions["iforest"].startswith("iforest-")
    assert versions["null"] is None  # NullScorer -> fixed rule fallback
    assert isinstance(build_scorer("http", settings), HttpScorer)
    assert build_scorer(None, settings) is None


@pytest.mark.parametrize(
    "payload",
    [
        [],
        "x",
        {},
        {"flag": "unusual"},
        {
            "flag": "odd",
            "score": 1,
            "cutoff": 1,
            "confidence": 1,
            "reasons": [],
            "model_version": "v",
        },
        {
            "flag": "unusual",
            "score": "high",
            "cutoff": 1,
            "confidence": 1,
            "reasons": [],
            "model_version": "v",
        },
        {
            "flag": "unusual",
            "score": 1,
            "cutoff": 1,
            "confidence": 1,
            "reasons": "r",
            "model_version": "v",
        },
    ],
)
def test_tc11_malformed_response_raises_handled_error(payload):
    with pytest.raises(MalformedResponseError):
        parse_result(payload, 1.0)


def test_tc11_malformed_response_uses_fallback_without_crash(make_workflow):
    wf = make_workflow(scorer=MockScorer(error=MalformedResponseError("invalid JSON")))
    res = post(wf, 21.0)
    assert res.status_code == 201
    assert res.body["check"]["source"] == "rule_fallback"
    assert res.body["check"]["event"] == "invalid_output"
    wf2 = make_workflow(scorer=MockScorer(factory=lambda r: {"not": "a result"}))  # type: ignore
    assert post(wf2, 21.0).body["check"]["event"] == "rule_violation"


def test_tc12_high_confidence_accepted_automatically(make_workflow, settings):
    conf = settings.confidence_threshold + 0.05
    wf = make_workflow(scorer=MockScorer(result=result(conf)))
    body = post(wf, 21.0).body["check"]
    assert body["status"] == "alert" and body["source"] == "ai"
    assert wf.repo.review_queue() == []
    assert wf.repo.result(body["result_id"])["review_status"] == "none"
    assert [o["label"] for o in wf.repo.outbox()] == ["AI"]


def test_tc13_low_confidence_goes_to_review_queue(make_workflow, settings):
    conf = settings.confidence_threshold - 0.05
    wf = make_workflow(scorer=MockScorer(result=result(conf)))
    body = post(wf, 21.0).body["check"]
    assert body["status"] == "pending_review"
    assert [r["id"] for r in wf.repo.review_queue()] == [body["result_id"]]
    assert wf.repo.outbox() == []  # not applied automatically


def test_tc14_timeout_triggers_fallback(make_workflow, settings):
    wf = make_workflow(scorer=MockScorer(result=result(0.9), delay_s=0.6))
    t0 = time.perf_counter()
    body = post(wf, 21.0).body["check"]
    elapsed = time.perf_counter() - t0
    assert body["event"] == "timeout" and body["source"] == "rule_fallback"
    assert elapsed < settings.timeout_s + 0.25  # cancelled at the timeout, not after 0.6 s
    assert '"outcome": "timeout"' in read_log(settings)


def test_seasonal_needs_history():
    with pytest.raises(NotEnoughDataError):
        SeasonalBaselineScorer().fit(STREAM, HISTORY[:10])
    with pytest.raises(NotEnoughDataError):
        IsolationForestScorer().fit(STREAM, HISTORY[:50])
    with pytest.raises(NotEnoughDataError):
        NullScorer().score(_request())


def test_http_scorer_against_real_service():
    model = SeasonalBaselineScorer()
    model.fit(STREAM, HISTORY)
    server = start_service(model, API_KEY)
    try:
        scorer = HttpScorer(f"http://127.0.0.1:{server.server_port}", API_KEY, timeout_s=2)
        out = scorer.score(_request(21.0))
        assert out.model_version == model.model_version(STREAM)
        assert "***" in repr(scorer) and API_KEY not in repr(scorer)
    finally:
        server.shutdown()


def test_http_scorer_refuses_external_url():
    with pytest.raises(ConfigError):
        HttpScorer("https://api.example.com", API_KEY)


def test_service_rejects_bad_body():
    import urllib.error
    import urllib.request

    server = start_service(SeasonalBaselineScorer(), API_KEY)
    try:
        req = urllib.request.Request(
            f"http://127.0.0.1:{server.server_port}/score",
            data=b"{}",
            method="POST",
            headers={"X-Api-Key": API_KEY},
        )
        with pytest.raises(urllib.error.HTTPError) as err:
            urllib.request.urlopen(req, timeout=2)
        assert err.value.code == 400
        assert json.loads(err.value.read())["error"] == "bad_request"
    finally:
        server.shutdown()
