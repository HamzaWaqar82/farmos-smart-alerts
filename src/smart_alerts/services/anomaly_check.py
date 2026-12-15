"""The Unusual reading (AI) condition: validation -> AI with timeout -> output checks -> decision.

This is the Python equivalent of the planned farmOS ``AnomalyCondition`` plugin.
It depends on the ``Scorer`` interface only; it never imports a concrete model.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass

from smart_alerts.ai.features import SECONDS_PER_DAY
from smart_alerts.ai.interface import (
    NotEnoughDataError,
    Scorer,
    ScoreRequest,
    ScorerError,
    ScoreResult,
)
from smart_alerts.config.settings import Settings
from smart_alerts.data.repository import Repository, StreamRow
from smart_alerts.rules.decision import (
    SOURCE_RULE,
    STATUS_OK,
    Decision,
    decide,
    in_warm_up,
    missing_ratio,
)
from smart_alerts.rules.output_rules import OutputRuleViolationError, check_output
from smart_alerts.rules.validation import Reading, StreamSpec, ValidationError, revalidate
from smart_alerts.services.logging_setup import log_event

REQUEST_HISTORY_DAYS = 3
NOT_SCORED = "not_scored"


@dataclass(frozen=True)
class CheckOutcome:
    """What happened for one reading."""

    decision: Decision
    result_id: int
    event: str
    ai: ScoreResult | None
    request_id: str


@dataclass(frozen=True)
class _AiAttempt:
    result: ScoreResult | None
    event: str
    message: str
    latency_ms: float
    violation: bool = False


class AnomalyCheck:
    """Runs the AI condition for one stored reading and records the outcome."""

    def __init__(
        self,
        settings: Settings,
        repo: Repository,
        scorer: Scorer | None,
        logger: logging.Logger,
        shadow_scorer: Scorer | None = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self.repo = repo
        self.scorer = scorer
        self.shadow_scorer = shadow_scorer
        self.logger = logger
        self.clock = clock
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="scorer")

    # ------------------------------------------------------------------ public
    def check(
        self,
        stream: StreamRow,
        reading_id: int,
        reading: Reading,
        rule_fired: bool,
        shadow_mode: bool = False,
    ) -> CheckOutcome:
        """Score one reading (or fall back) and store an Anomaly Result row."""
        request_id = uuid.uuid4().hex[:12]
        if self.settings.ai_enabled and self.scorer is not None:
            spec = StreamSpec(stream.name, stream.min_valid, stream.max_valid)
            try:
                reading = revalidate(reading, spec)
            except ValidationError as exc:
                return self._reject_input(stream, request_id, rule_fired, str(exc))
        attempt = self._attempt(stream, reading)
        ai_used = attempt.result if attempt.event == "scored" else None
        ai_failed = attempt.event not in ("scored", "ai_disabled", "warming_up")
        decision = decide(
            rule_fired,
            ai_used,
            self.settings.confidence_threshold,
            shadow_mode=shadow_mode,
            ai_failed=ai_failed,
            flag_for_review=attempt.violation,
        )
        result_id = self._store(stream, reading_id, reading, decision, ai_used, attempt, request_id)
        self.repo.log_event(
            {
                "stream_id": stream.id,
                "request_id": request_id,
                "event": attempt.event,
                "model_version": ai_used.model_version if ai_used else None,
                "latency_ms": attempt.latency_ms,
                "message": attempt.message,
                "created": int(self.clock()),
            }
        )
        log_event(
            self.logger,
            "ai_check",
            request_id=request_id,
            stream=stream.name,
            reading_timestamp=reading.timestamp,
            outcome=attempt.event,
            flag=ai_used.flag if ai_used else NOT_SCORED,
            score=ai_used.score if ai_used else None,
            confidence=ai_used.confidence if ai_used else None,
            model_version=ai_used.model_version if ai_used else None,
            latency_ms=attempt.latency_ms,
            status=decision.status,
            source=decision.source,
            message=attempt.message,
        )
        if ai_used is not None and self.shadow_scorer is not None:
            self._run_shadow(stream, reading_id, reading, request_id)
        return CheckOutcome(decision, result_id, attempt.event, ai_used, request_id)

    # ----------------------------------------------------------------- helpers
    def _reject_input(
        self, stream: StreamRow, request_id: str, rule_fired: bool, message: str
    ) -> CheckOutcome:
        """Second validation layer failed: no model call, nothing stored, event logged."""
        decision = decide(rule_fired, None, self.settings.confidence_threshold, ai_failed=True)
        self.repo.log_event(
            {
                "stream_id": stream.id,
                "request_id": request_id,
                "event": "invalid_input",
                "message": message,
                "created": int(self.clock()),
            }
        )
        log_event(
            self.logger,
            "ai_check",
            request_id=request_id,
            stream=stream.name,
            outcome="invalid_input",
            status=decision.status,
            source=decision.source,
            message=message,
        )
        return CheckOutcome(decision, 0, "invalid_input", None, request_id)

    def _attempt(self, stream: StreamRow, reading: Reading) -> _AiAttempt:
        if not self.settings.ai_enabled or self.scorer is None:
            return _AiAttempt(None, "ai_disabled", "AI feature flag is off", 0.0)
        full = self.repo.history(
            stream.id,
            before=reading.timestamp,
            since=reading.timestamp - (self.settings.warm_up_days + 1) * SECONDS_PER_DAY,
        )
        timestamps = [t for t, _ in full]
        if self.scorer.model_version(stream.name) is None:
            if in_warm_up(timestamps, self.settings.warm_up_days):
                return _AiAttempt(None, "warming_up", "not enough history yet (BR-5)", 0.0)
            self._train(self.scorer, stream, full)
        if missing_ratio(timestamps, reading.timestamp) > self.settings.max_missing_ratio:
            return _AiAttempt(None, "incomplete_window", "too many missing readings (BR-6)", 0.0)
        cut = reading.timestamp - REQUEST_HISTORY_DAYS * SECONDS_PER_DAY
        request = ScoreRequest(
            stream.name, reading.timestamp, reading.value, tuple(p for p in full if p[0] >= cut)
        )
        return self._call(self.scorer, request)

    def _train(self, scorer: Scorer, stream: StreamRow, history: list[tuple[int, float]]) -> None:
        try:
            version = scorer.fit(stream.name, history)
        except (NotEnoughDataError, NotImplementedError):
            return
        self.repo.add_model_version(
            {
                "stream_id": stream.id,
                "version": version,
                "algorithm": scorer.name,
                "trained_from": history[0][0],
                "trained_to": history[-1][0],
                "points": len(history),
                "status": "active",
                "created": int(self.clock()),
            }
        )
        log_event(self.logger, "model_trained", stream=stream.name, model_version=version)

    def _call(self, scorer: Scorer, request: ScoreRequest) -> _AiAttempt:
        started = time.perf_counter()
        future = self._pool.submit(scorer.score, request)
        try:
            raw = future.result(timeout=self.settings.timeout_s)
        except FutureTimeout:
            future.cancel()
            elapsed = round((time.perf_counter() - started) * 1000, 3)
            return _AiAttempt(None, "timeout", f"no answer in {self.settings.timeout_s}s", elapsed)
        except ScorerError as exc:
            elapsed = round((time.perf_counter() - started) * 1000, 3)
            return _AiAttempt(None, exc.event, str(exc), elapsed)
        except Exception as exc:  # noqa: BLE001 - any adapter crash must not reach the user
            elapsed = round((time.perf_counter() - started) * 1000, 3)
            return _AiAttempt(None, "error", f"{type(exc).__name__}: {exc}", elapsed)
        elapsed = round((time.perf_counter() - started) * 1000, 3)
        try:
            result = check_output(raw)
        except OutputRuleViolationError as exc:
            return _AiAttempt(None, "rule_violation", str(exc), elapsed, violation=True)
        return _AiAttempt(result, "scored", "ok", elapsed)

    def _store(
        self,
        stream: StreamRow,
        reading_id: int,
        reading: Reading,
        decision: Decision,
        ai: ScoreResult | None,
        attempt: _AiAttempt,
        request_id: str,
        shadow: bool = False,
    ) -> int:
        reasons = ai.reasons if ai else (attempt.message,)
        return self.repo.insert_result(
            {
                "reading_id": reading_id,
                "stream_id": stream.id,
                "reading_timestamp": reading.timestamp,
                "value": reading.value,
                "flag": ai.flag if ai else NOT_SCORED,
                "score": ai.score if ai else None,
                "cutoff": ai.cutoff if ai else None,
                "confidence": ai.confidence if ai else None,
                "reasons": reasons,
                "model_version": ai.model_version if ai else None,
                "source": decision.source,
                "status": decision.status,
                "shadow": int(shadow),
                "needs_review": int(decision.needs_review),
                "review_status": "pending" if decision.needs_review else "none",
                "latency_ms": attempt.latency_ms,
                "request_id": request_id,
                "created": int(self.clock()),
            }
        )

    def _run_shadow(
        self, stream: StreamRow, reading_id: int, reading: Reading, request_id: str
    ) -> None:
        scorer = self.shadow_scorer
        assert scorer is not None
        full = self.repo.history(
            stream.id,
            before=reading.timestamp,
            since=reading.timestamp - (self.settings.warm_up_days + 1) * SECONDS_PER_DAY,
        )
        if scorer.model_version(stream.name) is None:
            self._train(scorer, stream, full)
        cut = reading.timestamp - REQUEST_HISTORY_DAYS * SECONDS_PER_DAY
        request = ScoreRequest(
            stream.name, reading.timestamp, reading.value, tuple(p for p in full if p[0] >= cut)
        )
        attempt = self._call(scorer, request)
        if attempt.result is None:
            return
        shadow_decision = Decision(STATUS_OK, SOURCE_RULE, False, "shadow (BR-4)")
        self._store(
            stream,
            reading_id,
            reading,
            shadow_decision,
            attempt.result,
            attempt,
            request_id,
            shadow=True,
        )
