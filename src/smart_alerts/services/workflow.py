"""End-to-end sensor alert workflow (existing farmOS steps plus the AI condition).

post_reading(): key check -> validation -> store -> fixed rule -> AI condition
-> hysteresis -> delivery. review(): human decision saved as feedback.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from smart_alerts.ai.factory import build_scorer
from smart_alerts.ai.interface import FLAG_UNUSUAL, VALID_FLAGS, Scorer
from smart_alerts.config.settings import Settings
from smart_alerts.data.repository import Repository, hash_key
from smart_alerts.rules.decision import SOURCE_AI, STATUS_ALERT
from smart_alerts.rules.notification import Notification, process_notifications
from smart_alerts.rules.validation import (
    Reading,
    StreamSpec,
    ValidationError,
    check_private_key,
    validate_payload,
)
from smart_alerts.services.anomaly_check import AnomalyCheck, CheckOutcome
from smart_alerts.services.logging_setup import configure_logging, log_event

REVIEW_ROLES = frozenset({"farm_manager", "farm_worker"})
ADMIN_ROLES = frozenset({"farm_manager"})
REVIEW_ACTIONS = ("accept", "edit", "reject")


class AccessDeniedError(PermissionError):
    """The user's role does not allow this action."""


@dataclass
class PostResult:
    """HTTP-like answer to a sensor POST."""

    status_code: int
    body: dict[str, Any] = field(default_factory=dict)


class AlertWorkflow:
    """Wires repository, rules, AI condition and delivery together."""

    def __init__(
        self,
        settings: Settings,
        repo: Repository | None = None,
        scorer: Scorer | None = None,
        shadow_scorer: Scorer | None = None,
        logger: logging.Logger | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.repo = repo or Repository(settings.db_path)
        self.logger = logger or configure_logging(settings.log_path, [settings.scorer_api_key])
        self.clock = clock
        self.notifications: list[Notification] = []
        if scorer is None:
            scorer = build_scorer(settings.scorer, settings)
        if shadow_scorer is None:
            shadow_scorer = build_scorer(settings.shadow_scorer, settings)
        self.check = AnomalyCheck(settings, self.repo, scorer, self.logger, shadow_scorer, clock)

    # ----------------------------------------------------------- sensor path
    def post_reading(
        self, stream_name: str, payload: Any, private_key: str | None, raw_size: int | None = None
    ) -> PostResult:
        """Handle ``POST /api/data_stream/{name}/data``."""
        stream = self.repo.stream(stream_name)
        if stream is None:
            return PostResult(404, {"error": "unknown data stream"})
        if not check_private_key(hash_key(private_key or ""), stream.key_hash) or not private_key:
            log_event(self.logger, "access_denied", stream=stream_name, reason="bad private key")
            return PostResult(403, {"error": "invalid private key"})
        spec = StreamSpec(stream.name, stream.min_valid, stream.max_valid)
        try:
            reading = validate_payload(payload, spec, now=int(self.clock()), raw_size=raw_size)
        except ValidationError as exc:
            log_event(self.logger, "validation_failed", stream=stream_name, error=str(exc))
            return PostResult(400, {"error": str(exc), "field": exc.field})
        reading_id = self.repo.insert_reading(stream.id, reading.timestamp, reading.value)
        outcome = self._evaluate(stream.id, stream.name, reading_id, reading)
        return PostResult(201, {"stored": 1, "reading_id": reading_id, **self._summary(outcome)})

    def _evaluate(
        self, stream_id: int, stream_name: str, reading_id: int, reading: Reading
    ) -> CheckOutcome | None:
        mine = [n for n in self.notifications if n.stream == stream_name and n.enabled]
        rule_hits = {n.id: n.rule_fired(reading.value) for n in mine}
        ai_notes = [n for n in mine if n.use_ai]
        outcome = None
        if ai_notes:
            stream = self.repo.stream(stream_name)
            assert stream is not None
            outcome = self.check.check(
                stream,
                reading_id,
                reading,
                rule_fired=any(rule_hits.values()),
                shadow_mode=all(n.shadow_mode for n in ai_notes),
            )
        ai_alert = (
            outcome is not None
            and outcome.decision.status == STATUS_ALERT
            and outcome.decision.source == SOURCE_AI
        )
        met = {n.id: rule_hits[n.id] or (n.use_ai and not n.shadow_mode and ai_alert) for n in mine}
        for nid in process_notifications(mine, stream_name, met):
            note = next(n for n in mine if n.id == nid)
            self._deliver(note, stream_id, reading_id, reading, outcome, rule_hits[nid])
        return outcome

    def _deliver(
        self,
        note: Notification,
        stream_id: int,
        reading_id: int,
        reading: Reading,
        outcome: CheckOutcome | None,
        rule_hit: bool,
    ) -> None:
        if rule_hit or outcome is None or outcome.ai is None:
            label = "Rule"
            summary = " ".join(c.summary() for c in note.conditions if c.evaluate(reading.value))
            body = f"Data stream: {reading.stream} Actual value: {reading.value:g}. {summary}"
            if outcome is not None and outcome.event not in ("scored", "ai_disabled"):
                body += " Note: AI scoring was unavailable; the standard rule was used."
        else:
            label = "AI"
            ai = outcome.ai
            body = (
                f"Unusual reading (AI) on {reading.stream}: {reading.value:g}. "
                f"Score {ai.score:.2f} (cut-off {ai.cutoff:.2f}), confidence {ai.confidence:.0%}. "
                f"Reasons: {'; '.join(ai.reasons)}. "
                f"Model {ai.model_version}. Review: /review/{outcome.result_id}"
            )
        subject = f"[{label}] {note.id} notification for data stream: {reading.stream}"
        self.repo.add_outbox(
            {
                "notification_id": note.id,
                "stream_id": stream_id,
                "reading_id": reading_id,
                "label": label,
                "subject": subject,
                "body": body,
                "created": int(self.clock()),
            }
        )
        log_event(self.logger, "alert_delivered", notification=note.id, label=label)

    @staticmethod
    def _summary(outcome: CheckOutcome | None) -> dict[str, Any]:
        if outcome is None:
            return {"check": "rule_only"}
        ai = outcome.ai
        return {
            "check": {
                "result_id": outcome.result_id,
                "status": outcome.decision.status,
                "source": outcome.decision.source,
                "event": outcome.event,
                "flag": ai.flag if ai else "not_scored",
                "confidence": ai.confidence if ai else None,
                "model_version": ai.model_version if ai else None,
                "label": "AI" if outcome.decision.source == SOURCE_AI else "Rule",
            }
        }

    # ------------------------------------------------------------ human path
    def _require(self, uid: int, roles: frozenset[str], action: str) -> dict[str, Any]:
        user = self.repo.user(uid)
        if user is None or user["role"] not in roles:
            log_event(self.logger, "access_denied", uid=uid, action=action)
            self.repo.log_event(
                {
                    "event": "access_denied",
                    "message": f"uid {uid} tried {action}",
                    "created": int(self.clock()),
                }
            )
            raise AccessDeniedError(f"user {uid} may not {action}")
        return user

    def require_reviewer(self, uid: int, action: str) -> None:
        """Raise ``AccessDeniedError`` unless the user may review AI results."""
        self._require(uid, REVIEW_ROLES, action)

    def review(
        self,
        result_id: int,
        uid: int,
        action: str,
        corrected_flag: str | None = None,
        note: str = "",
    ) -> dict[str, Any]:
        """Accept, edit (correct) or reject one AI result; store it as Review Feedback."""
        self._require(uid, REVIEW_ROLES, "review")
        result = self.repo.result(result_id)
        if result is None:
            raise KeyError(f"no anomaly result {result_id}")
        if action not in REVIEW_ACTIONS:
            raise ValueError(f"action must be one of {REVIEW_ACTIONS}")
        if action == "edit" and corrected_flag not in VALID_FLAGS:
            raise ValueError(f"corrected_flag must be one of {VALID_FLAGS}")
        final_flag = corrected_flag if action == "edit" else result["flag"]
        log_id = None
        if action != "reject" and final_flag == FLAG_UNUSUAL:
            log_id = self.repo.insert_observation(
                result["stream_id"],
                "Confirmed sensor problem",
                note or "; ".join(result["reasons"]),
                result["reading_timestamp"],
            )
        status = {"accept": "accepted", "edit": "corrected", "reject": "rejected"}[action]
        self.repo.set_review_status(result_id, status)
        feedback_id = self.repo.insert_feedback(
            {
                "anomaly_result_id": result_id,
                "uid": uid,
                "action": action,
                "corrected_flag": corrected_flag,
                "note": note,
                "log_id": log_id,
                "created": int(self.clock()),
            }
        )
        log_event(self.logger, "review_saved", result_id=result_id, uid=uid, action=action)
        return {"feedback_id": feedback_id, "status": status, "log_id": log_id}

    def regenerate(self, result_id: int, uid: int) -> CheckOutcome:
        """Score the same reading again with the current model (keeps the old row)."""
        self._require(uid, REVIEW_ROLES, "regenerate")
        result = self.repo.result(result_id)
        if result is None:
            raise KeyError(f"no anomaly result {result_id}")
        stream = next(s for s in self.repo.streams() if s.id == result["stream_id"])
        reading = Reading(stream.name, result["reading_timestamp"], result["value"])
        notes = [n for n in self.notifications if n.stream == stream.name and n.use_ai]
        rule_fired = any(n.rule_fired(reading.value) for n in notes)
        return self.check.check(stream, result["reading_id"], reading, rule_fired)

    def view_logs(self, uid: int) -> list[dict[str, Any]]:
        """AI scoring logs; managers only."""
        self._require(uid, ADMIN_ROLES, "view AI logs")
        return self.repo.events()
