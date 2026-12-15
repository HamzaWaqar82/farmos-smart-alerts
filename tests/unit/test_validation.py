"""Group A: input validation (deterministic)."""

import pytest

from smart_alerts.rules.validation import (
    MAX_PAYLOAD_BYTES,
    StreamSpec,
    ValidationError,
    check_private_key,
    validate_payload,
)
from tests.conftest import NOW, SENSOR_KEY, STREAM, post

SPEC = StreamSpec(STREAM, -40.0, 70.0)


def test_tc01_valid_input_accepted_and_forwarded(make_workflow):
    reading = validate_payload({STREAM: 21.5, "timestamp": NOW}, SPEC, now=NOW)
    assert (reading.stream, reading.timestamp, reading.value) == (STREAM, NOW, 21.5)
    wf = make_workflow()
    res = post(wf, 21.5)
    assert res.status_code == 201 and res.body["stored"] == 1
    assert res.body["check"]["event"] == "scored"  # reached the rules and the AI condition


def test_tc02_missing_required_field_rejected_ai_not_called(make_workflow):
    from smart_alerts.ai.mock_scorer import MockScorer

    mock = MockScorer()
    wf = make_workflow(scorer=mock)
    res = wf.post_reading(STREAM, {"humidity": 50, "timestamp": NOW}, SENSOR_KEY)
    assert res.status_code == 400
    assert STREAM in res.body["error"] and res.body["field"] == STREAM
    assert mock.calls == []


@pytest.mark.parametrize("bad", ["warm", "", None, [1], {"v": 1}, True])
def test_tc03_wrong_type_rejected_with_message(bad):
    with pytest.raises(ValidationError) as err:
        validate_payload({STREAM: bad}, SPEC, now=NOW)
    assert "must be a number" in str(err.value)


def test_tc03_wrong_type_never_raises_to_user(make_workflow):
    res = post(make_workflow(), "twenty")
    assert res.status_code == 400 and "number" in res.body["error"]


@pytest.mark.parametrize(("value", "ok"), [(-40.0, True), (70.0, True), (-40.01, False),
                                           (70.01, False), (float("nan"), False)])
def test_tc04_range_boundaries(value, ok):
    if ok:
        assert validate_payload({STREAM: value}, SPEC, now=NOW).value == value
    else:
        with pytest.raises(ValidationError):
            validate_payload({STREAM: value}, SPEC, now=NOW)


def test_tc04_timestamp_range():
    with pytest.raises(ValidationError):
        validate_payload({STREAM: 20, "timestamp": 12}, SPEC, now=NOW)
    with pytest.raises(ValidationError):
        validate_payload({STREAM: 20, "timestamp": 1.5e9 + 0.5}, SPEC, now=NOW)


def test_tc05_unsafe_or_oversized_input_rejected(make_workflow):
    from smart_alerts.ai.mock_scorer import MockScorer

    with pytest.raises(ValidationError):
        validate_payload({STREAM: "<script>alert(1)</script>"}, SPEC, now=NOW)
    with pytest.raises(ValidationError):
        validate_payload({STREAM: 20}, SPEC, now=NOW, raw_size=MAX_PAYLOAD_BYTES + 1)
    with pytest.raises(ValidationError):
        validate_payload({f"k{i}": i for i in range(30)} | {STREAM: 1}, SPEC, now=NOW)
    mock = MockScorer()
    wf = make_workflow(scorer=mock)
    before = len(wf.repo.all_readings_snapshot())
    assert post(wf, "<script>").status_code == 400
    assert len(wf.repo.all_readings_snapshot()) == before and mock.calls == []


def test_private_key_constant_time_check():
    assert check_private_key("abc", "abc")
    assert not check_private_key("abd", "abc")
    assert not check_private_key("", "abc")
    assert not check_private_key(None, "abc")


def test_wrong_private_key_returns_403(make_workflow):
    wf = make_workflow()
    assert wf.post_reading(STREAM, {STREAM: 20}, "wrong").status_code == 403
    assert wf.post_reading(STREAM, {STREAM: 20}, None).status_code == 403
    assert wf.post_reading("nope", {STREAM: 20}, "x").status_code == 404
