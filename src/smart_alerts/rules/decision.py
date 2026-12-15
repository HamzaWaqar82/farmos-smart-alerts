"""Deterministic business rules that turn rule and AI outputs into one decision.

BR-1  The fixed physical-range rule always runs first and always wins.
BR-2  An invalid or failed AI answer is never used; the fixed rule decides.
BR-3  Confidence at or above the threshold -> automatic; below -> human review.
BR-4  Shadow-mode AI results are stored but never raise alerts.
BR-5  Streams in warm-up (too little history) are not scored.
BR-6  Windows with too many missing readings are not scored.
BR-7  The AI never edits stored readings (enforced by the data layer API).
"""

from __future__ import annotations

from dataclasses import dataclass

from smart_alerts.ai.features import SECONDS_PER_DAY
from smart_alerts.ai.interface import FLAG_UNUSUAL, ScoreResult

STATUS_OK = "ok"
STATUS_ALERT = "alert"
STATUS_PENDING_REVIEW = "pending_review"

SOURCE_AI = "ai"
SOURCE_RULE = "rule"
SOURCE_FALLBACK = "rule_fallback"


@dataclass(frozen=True)
class Decision:
    """Final, deterministic outcome for one reading."""

    status: str
    source: str
    needs_review: bool
    reason: str


def decide(
    rule_fired: bool,
    ai: ScoreResult | None,
    confidence_threshold: float,
    shadow_mode: bool = False,
    ai_failed: bool = False,
    flag_for_review: bool = False,
) -> Decision:
    """Apply BR-1 to BR-4. ``ai`` is None when the AI was not used or failed.

    ``flag_for_review`` marks fallbacks caused by an AI answer that broke a
    business rule, so a person looks at them even though the rule decided.
    """
    if rule_fired:
        return Decision(STATUS_ALERT, SOURCE_RULE, flag_for_review, "fixed rule fired (BR-1)")
    if ai is None:
        source = SOURCE_FALLBACK if ai_failed else SOURCE_RULE
        status = STATUS_PENDING_REVIEW if flag_for_review else STATUS_OK
        return Decision(status, source, flag_for_review, "fixed rule only (BR-2)")
    if shadow_mode or ai.flag != FLAG_UNUSUAL:
        return Decision(STATUS_OK, SOURCE_AI, False, "AI normal or shadow mode (BR-4)")
    if ai.confidence >= confidence_threshold:
        return Decision(STATUS_ALERT, SOURCE_AI, False, "AI unusual, confident (BR-3)")
    return Decision(STATUS_PENDING_REVIEW, SOURCE_AI, True, "AI unusual, low confidence (BR-3)")


def history_span_days(timestamps: list[int]) -> float:
    """Days covered by a list of timestamps (0 for fewer than two)."""
    if len(timestamps) < 2:
        return 0.0
    return (max(timestamps) - min(timestamps)) / SECONDS_PER_DAY


def in_warm_up(timestamps: list[int], warm_up_days: int) -> bool:
    """BR-5: True while the stream has less history than the warm-up period."""
    return history_span_days(timestamps) < warm_up_days


def missing_ratio(timestamps: list[int], now: int, window_s: int = SECONDS_PER_DAY) -> float:
    """BR-6: share of expected readings missing in the last ``window_s`` seconds."""
    if len(timestamps) < 3:
        return 1.0
    ordered = sorted(timestamps)
    gaps = [b - a for a, b in zip(ordered, ordered[1:], strict=False) if b > a]
    if not gaps:
        return 1.0
    interval = sorted(gaps)[len(gaps) // 2]
    expected = window_s / interval
    actual = sum(1 for t in ordered if now - window_s <= t < now)
    return max(0.0, 1.0 - actual / expected)
