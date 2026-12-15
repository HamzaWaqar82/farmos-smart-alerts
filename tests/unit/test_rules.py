"""Group B (unit part): deterministic business rules, decision table and hysteresis."""

import pytest

from smart_alerts.ai.interface import FLAG_NORMAL, ScoreResult
from smart_alerts.rules.decision import (
    STATUS_ALERT,
    STATUS_OK,
    STATUS_PENDING_REVIEW,
    decide,
    in_warm_up,
    missing_ratio,
)
from smart_alerts.rules.notification import Notification, process_notifications
from smart_alerts.rules.numeric_condition import NumericCondition, evaluate_all
from smart_alerts.rules.output_rules import OutputRuleViolationError, check_output
from tests.conftest import NOW, post, result


def test_tc06_rules_same_output_for_same_input(make_workflow):
    conds = [NumericCondition("<", 5), NumericCondition(">", 35)]
    assert {evaluate_all(conds, 36.0) for _ in range(10)} == {True}
    outcomes = {decide(False, result(0.9), 0.6) for _ in range(10)}
    assert len(outcomes) == 1
    wf = make_workflow()
    bodies = []
    for _ in range(10):
        b = post(wf, 21.0).body["check"]
        bodies.append((b["status"], b["flag"], b["confidence"], b["model_version"]))
    assert len(set(bodies)) == 1


def test_numeric_condition_matches_farmos_semantics():
    assert NumericCondition(">", 35).evaluate(35.1)
    assert not NumericCondition(">", 35).evaluate(35.0)
    assert NumericCondition("<", 5, negate=True).evaluate(6)
    assert NumericCondition(">", 35).summary() == "The value is greater than 35."
    assert evaluate_all([NumericCondition("<", 5), NumericCondition(">", 1)], 3, "and")
    assert not evaluate_all([], 3)
    with pytest.raises(ValueError):
        NumericCondition("=", 1)


@pytest.mark.parametrize(
    ("rule", "ai", "shadow", "failed", "expected"),
    [
        (True, None, False, False, STATUS_ALERT),
        (True, result(0.2), False, False, STATUS_ALERT),
        (False, result(0.9), False, False, STATUS_ALERT),
        (False, result(0.59), False, False, STATUS_PENDING_REVIEW),
        (False, result(0.9), True, False, STATUS_OK),
        (False, result(0.9, FLAG_NORMAL), False, False, STATUS_OK),
        (False, None, False, True, STATUS_OK),
    ],
)
def test_decision_table(rule, ai, shadow, failed, expected):
    assert decide(rule, ai, 0.6, shadow_mode=shadow, ai_failed=failed).status == expected


@pytest.mark.parametrize(
    "bad",
    [
        ScoreResult("maybe", 8, 4, 0.9, (), "v1"),
        ScoreResult("unusual", 2, 4, 0.9, (), "v1"),
        ScoreResult("normal", 9, 4, 0.9, (), "v1"),
        ScoreResult("unusual", 8, 4, 1.7, (), "v1"),
        ScoreResult("unusual", float("nan"), 4, 0.9, (), "v1"),
        ScoreResult("unusual", 8, 4, 0.9, (), ""),
        ScoreResult("unusual", 8, 0, 0.9, (), "v1"),
        ScoreResult("unusual", 8, 4, 0.9, ("x" * 500,), "v1"),
        {"flag": "unusual"},
    ],
)
def test_output_rules_reject_inconsistent_answers(bad):
    with pytest.raises(OutputRuleViolationError):
        check_output(bad)


def test_warm_up_and_missing_ratio():
    day = 86_400
    assert in_warm_up([0, 5 * day], 10)
    assert not in_warm_up([0, 10 * day], 10)
    full = list(range(NOW - day, NOW, 900))
    assert missing_ratio(full, NOW) == pytest.approx(0.0)
    half = full[: len(full) // 2]
    assert missing_ratio(half + [half[-1] + 900], NOW) > 0.4
    assert missing_ratio([], NOW) == 1.0


def test_tc40_l4_regression_all_notifications_evaluated():
    """A1 defect L4: an inactive 'too cold' rule must not block the 'too hot' rule."""
    cold = Notification("too_cold", "s", [NumericCondition("<", 5)])
    hot = Notification("too_hot", "s", [NumericCondition(">", 35)])
    delivered = []
    for value in (20, 22, 38, 40, 39, 21):
        results = {n.id: n.rule_fired(value) for n in (cold, hot)}
        delivered += process_notifications([cold, hot], "s", results)
    assert delivered == ["too_hot"]
    assert hot.state.active is False  # deactivated again after 21


def test_hysteresis_activation_threshold():
    n = Notification("n", "s", [NumericCondition(">", 1)], activation_threshold=2)
    assert process_notifications([n], "s", {"n": True}) == []
    assert process_notifications([n], "s", {"n": True}) == ["n"]
    assert process_notifications([n], "s", {"n": True}) == []  # already active
