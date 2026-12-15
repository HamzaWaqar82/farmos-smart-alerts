"""Output validation: deterministic checks applied to every AI answer.

An answer that fails any check is treated as an AI failure: it is not used,
the fixed rule decides, and the result is flagged for human review.
"""

from __future__ import annotations

import math

from smart_alerts.ai.interface import FLAG_NORMAL, FLAG_UNUSUAL, VALID_FLAGS, ScoreResult

MAX_REASONS = 5
MAX_REASON_LENGTH = 200


class OutputRuleViolation(ValueError):
    """The AI output breaks a business rule."""


def check_output(result: object) -> ScoreResult:
    """Return the result if it obeys every rule, else raise ``OutputRuleViolation``."""
    if not isinstance(result, ScoreResult):
        raise OutputRuleViolation("adapter did not return a ScoreResult")
    if result.flag not in VALID_FLAGS:
        raise OutputRuleViolation(f"invalid category {result.flag!r}")
    for name in ("score", "cutoff", "confidence"):
        value = getattr(result, name)
        if not isinstance(value, int | float) or not math.isfinite(value):
            raise OutputRuleViolation(f"{name} is not a finite number")
    if not 0.0 <= result.confidence <= 1.0:
        raise OutputRuleViolation(f"confidence {result.confidence} outside [0, 1]")
    if result.score < 0 or result.cutoff <= 0:
        raise OutputRuleViolation("score must be >= 0 and cut-off > 0")
    if result.flag == FLAG_UNUSUAL and result.score < result.cutoff:
        raise OutputRuleViolation("flag 'unusual' contradicts score below cut-off")
    if result.flag == FLAG_NORMAL and result.score >= result.cutoff:
        raise OutputRuleViolation("flag 'normal' contradicts score at/above cut-off")
    if not result.model_version:
        raise OutputRuleViolation("model_version is empty")
    if len(result.reasons) > MAX_REASONS or any(
        len(r) > MAX_REASON_LENGTH for r in result.reasons
    ):
        raise OutputRuleViolation("reasons too many or too long")
    return result
