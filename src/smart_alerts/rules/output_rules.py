"""Output validation: deterministic checks applied to every AI answer.

An answer that fails any check is treated as an AI failure: it is not used,
the fixed rule decides, and the result is flagged for human review.
"""

from __future__ import annotations

import math
from collections.abc import Callable

from smart_alerts.ai.interface import FLAG_UNUSUAL, VALID_FLAGS, ScoreResult

MAX_REASONS = 5
MAX_REASON_LENGTH = 200


class OutputRuleViolationError(ValueError):
    """The AI output breaks a business rule."""


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and math.isfinite(value)


def _flag_matches_score(r: ScoreResult) -> bool:
    return (r.flag == FLAG_UNUSUAL) == (r.score >= r.cutoff)


# Each rule: (check that must be True, message if it is False). Order matters:
# later checks may assume earlier ones passed (e.g. numbers are finite).
RULES: tuple[tuple[Callable[[ScoreResult], bool], str], ...] = (
    (lambda r: r.flag in VALID_FLAGS, "invalid category"),
    (
        lambda r: all(_is_number(getattr(r, f)) for f in ("score", "cutoff", "confidence")),
        "score, cutoff and confidence must be finite numbers",
    ),
    (lambda r: 0.0 <= r.confidence <= 1.0, "confidence outside [0, 1]"),
    (lambda r: r.score >= 0 and r.cutoff > 0, "score must be >= 0 and cut-off > 0"),
    (_flag_matches_score, "flag contradicts score and cut-off"),
    (lambda r: bool(r.model_version), "model_version is empty"),
    (
        lambda r: (
            len(r.reasons) <= MAX_REASONS and all(len(x) <= MAX_REASON_LENGTH for x in r.reasons)
        ),
        "reasons too many or too long",
    ),
)


def check_output(result: object) -> ScoreResult:
    """Return the result if it obeys every rule, else raise ``OutputRuleViolationError``."""
    if not isinstance(result, ScoreResult):
        raise OutputRuleViolationError("adapter did not return a ScoreResult")
    for rule, message in RULES:
        if not rule(result):
            raise OutputRuleViolationError(f"{message} (flag={result.flag!r})")
    return result
