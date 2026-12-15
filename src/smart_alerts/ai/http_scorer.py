"""Adapter for the local scoring service (``smart_alerts.ai.service``).

The HTTP call has a hard timeout; connection, authentication and parsing
problems are mapped to handled ``ScorerError`` types so the caller can fall
back to the fixed rule. The API key is sent in a header and never logged.
"""

from __future__ import annotations

import json
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import Any

from smart_alerts.ai.interface import (
    VALID_FLAGS,
    MalformedResponseError,
    NotEnoughDataError,
    Scorer,
    ScorerAuthError,
    ScoreRequest,
    ScoreResult,
    ScorerTimeoutError,
    ScorerUnavailableError,
)
from smart_alerts.config.settings import ConfigError, is_local_url

REQUIRED_FIELDS = ("flag", "score", "cutoff", "confidence", "reasons", "model_version")


def parse_result(payload: Any, latency_ms: float) -> ScoreResult:
    """Turn the service's JSON into a ``ScoreResult`` or raise ``MalformedResponseError``."""
    if not isinstance(payload, Mapping):
        raise MalformedResponseError("response is not a JSON object")
    missing = [f for f in REQUIRED_FIELDS if f not in payload]
    if missing:
        raise MalformedResponseError(f"response missing fields: {', '.join(missing)}")
    if payload["flag"] not in VALID_FLAGS:
        raise MalformedResponseError(f"unknown flag {payload['flag']!r}")
    reasons = payload["reasons"]
    if not isinstance(reasons, list) or not all(isinstance(r, str) for r in reasons):
        raise MalformedResponseError("reasons must be a list of strings")
    try:
        return ScoreResult(
            flag=str(payload["flag"]),
            score=float(payload["score"]),
            cutoff=float(payload["cutoff"]),
            confidence=float(payload["confidence"]),
            reasons=tuple(reasons),
            model_version=str(payload["model_version"]),
            latency_ms=latency_ms,
        )
    except (TypeError, ValueError) as exc:
        raise MalformedResponseError(f"non-numeric field: {exc}") from exc


class HttpScorer(Scorer):
    """Calls ``POST {base_url}/score`` on the local scoring service."""

    name = "http"

    def __init__(self, base_url: str, api_key: str, timeout_s: float = 0.2) -> None:
        if not is_local_url(base_url):
            raise ConfigError("HttpScorer only talks to local or private addresses")
        self.base_url = base_url.rstrip("/")
        self._api_key = api_key
        self.timeout_s = timeout_s

    def __repr__(self) -> str:
        return f"HttpScorer(base_url={self.base_url!r}, api_key=***)"

    def score(self, request: ScoreRequest) -> ScoreResult:
        body = json.dumps(
            {
                "stream": request.stream,
                "timestamp": request.timestamp,
                "value": request.value,
                "history": [list(p) for p in request.history],
            }
        ).encode()
        req = urllib.request.Request(
            f"{self.base_url}/score",
            data=body,
            method="POST",
            headers={"Content-Type": "application/json", "X-Api-Key": self._api_key},
        )
        started = time.perf_counter()
        raw = self._send(req)
        latency = round((time.perf_counter() - started) * 1000, 3)
        try:
            payload = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise MalformedResponseError("response is not valid JSON") from exc
        if isinstance(payload, dict) and payload.get("error") == "no_model":
            raise NotEnoughDataError(str(payload.get("detail", "no model")))
        return parse_result(payload, latency)

    def _send(self, req: urllib.request.Request) -> bytes:
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_s) as resp:  # noqa: S310
                return resp.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise ScorerAuthError(
                    f"scoring service rejected credentials ({exc.code})"
                ) from None
            if exc.code == 422:
                return exc.read()
            raise ScorerUnavailableError(f"scoring service returned HTTP {exc.code}") from None
        except TimeoutError as exc:
            raise ScorerTimeoutError(f"no answer within {self.timeout_s}s") from exc
        except urllib.error.URLError as exc:
            if isinstance(exc.reason, TimeoutError | socket.timeout):
                raise ScorerTimeoutError(f"no answer within {self.timeout_s}s") from exc
            raise ScorerUnavailableError(f"scoring service unreachable: {exc.reason}") from exc
