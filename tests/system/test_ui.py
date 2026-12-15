"""Group H and TC-15: system tests through the web UI (Flask test client)."""

import pytest

from smart_alerts.ai.interface import ScorerUnavailableError
from smart_alerts.ai.mock_scorer import MockScorer
from smart_alerts.web.app import create_app
from tests.conftest import MANAGER, NOW, SENSOR_KEY, STREAM, VIEWER, WORKER, result


@pytest.fixture
def client_for(make_workflow):
    def build(**kwargs):
        wf = make_workflow(**kwargs)
        return wf, create_app(wf).test_client()

    return build


def _post(client, value, ts=NOW, key=SENSOR_KEY):
    return client.post(
        f"/api/data_stream/{STREAM}/data",
        json={STREAM: value, "timestamp": ts},
        headers={"X-Private-Key": key},
    )


def test_tc15_complete_operation_through_ui(client_for):
    wf, client = client_for()
    resp = _post(client, 31.0)  # in range for the rule, far from normal at 00:00
    assert resp.status_code == 201
    check = resp.get_json()["check"]
    assert check["label"] == "AI" and check["flag"] == "unusual"
    page = client.get(f"/data_stream/{STREAM}?uid={MANAGER}").get_data(as_text=True)
    assert 'class="badge ai"' in page and "unusual" in page and "sigma" in page
    mail = wf.repo.outbox()[0]
    assert mail["label"] == "AI"
    assert all(word in mail["body"] for word in ("Score", "cut-off", "confidence", "Reasons"))


def test_tc35_ai_and_rule_results_labelled(client_for):
    _, client = client_for(scorer=MockScorer(result=result(0.9, "normal")))
    _post(client, 21.0)
    _post(client, 38.0, ts=NOW + 900)
    page = client.get(f"/data_stream/{STREAM}").get_data(as_text=True)
    assert page.count('class="badge ai"') == 1 and page.count('class="badge rule"') == 1
    assert "90%" in page


def test_tc36_fallback_state_shown(client_for):
    _, client = client_for(scorer=MockScorer(error=ScorerUnavailableError("service stopped")))
    assert _post(client, 21.0).status_code == 201
    page = client.get(f"/data_stream/{STREAM}").get_data(as_text=True)
    assert "AI scoring is unavailable" in page and "Fixed rules are still checking" in page


def test_tc37_accept_edit_reject_regenerate(client_for):
    wf, client = client_for(scorer=MockScorer(result=result(0.5)))
    ids = [_post(client, 21.0, ts=NOW + i).get_json()["check"]["result_id"] for i in range(4)]
    queue = client.get(f"/review-queue?uid={WORKER}").get_data(as_text=True)
    assert "Review Queue (4)" in queue
    r = client.post(f"/review/{ids[0]}?uid={WORKER}", json={"action": "accept"})
    assert r.get_json()["status"] == "accepted" and r.get_json()["log_id"]
    r = client.post(
        f"/review/{ids[1]}?uid={WORKER}",
        json={"action": "edit", "corrected_flag": "normal", "note": "gate open"},
    )
    assert r.get_json()["status"] == "corrected"
    r = client.post(f"/review/{ids[2]}?uid={WORKER}", data={"action": "reject"})
    assert r.status_code == 302
    r = client.post(f"/review/{ids[3]}?uid={WORKER}", json={"action": "regenerate"})
    assert r.get_json()["new_result_id"] > ids[3]
    assert [f["action"] for f in wf.repo.feedback()] == ["accept", "edit", "reject"]
    assert wf.repo.result(ids[2])["review_status"] == "rejected"
    assert wf.repo.outbox() == []  # rejected / low-confidence results never applied


def test_viewer_cannot_open_model_status_or_queue(client_for):
    _, client = client_for()
    assert client.get(f"/model-status?uid={VIEWER}").status_code == 403
    assert client.get(f"/review-queue?uid={VIEWER}").status_code == 403
    assert client.get(f"/model-status?uid={MANAGER}").status_code == 200
    assert client.get("/data_stream/unknown").status_code == 404
    assert "greenhouse_temp" in client.get("/").get_data(as_text=True)
    bad = client.post(
        f"/api/data_stream/{STREAM}/data", data="not json", headers={"X-Private-Key": SENSOR_KEY}
    )
    assert bad.status_code == 400
