"""Input validation: runs before anything is stored or sent to the AI.

Port of the farmOS ``Basic::storageSave()`` checks plus the Assignment 1 fixes:
a payload that stores nothing is an error (L3), the private key is compared in
constant time and only taken from a header (L5).
"""

from __future__ import annotations

import hmac
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

MAX_PAYLOAD_BYTES = 4_096
MAX_FIELDS = 20
MIN_TIMESTAMP = 946_684_800  # 2000-01-01
MAX_TIMESTAMP = 4_102_444_800  # 2100-01-01


class ValidationError(ValueError):
    """Input was rejected. ``field`` names the offending field for the user."""

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.field = field


@dataclass(frozen=True)
class StreamSpec:
    """The parts of a Data Stream that validation needs."""

    name: str
    min_valid: float
    max_valid: float


@dataclass(frozen=True)
class Reading:
    """A validated reading: only a stream name, a timestamp and a finite number."""

    stream: str
    timestamp: int
    value: float


def check_private_key(supplied: str | None, expected: str) -> bool:
    """Constant-time comparison of the sensor's key (fixes A1 L5 ``==``)."""
    if not supplied or not expected:
        return False
    return hmac.compare_digest(supplied.encode(), expected.encode())


def _as_number(raw: Any, field: str) -> float:
    if isinstance(raw, bool) or not isinstance(raw, int | float | str):
        raise ValidationError(f"'{field}' must be a number", field)
    try:
        value = float(raw)
    except ValueError:
        raise ValidationError(f"'{field}' must be a number, got text", field) from None
    if not math.isfinite(value):
        raise ValidationError(f"'{field}' must be a finite number", field)
    return value


def _timestamp(raw: Any, now: int) -> int:
    if raw is None:
        return now
    ts = _as_number(raw, "timestamp")
    if not ts.is_integer():
        raise ValidationError("'timestamp' must be a whole number of seconds", "timestamp")
    if not MIN_TIMESTAMP <= ts <= MAX_TIMESTAMP:
        raise ValidationError("'timestamp' is outside 2000-2100", "timestamp")
    return int(ts)


def validate_payload(
    payload: Any, spec: StreamSpec, now: int, raw_size: int | None = None
) -> Reading:
    """Validate a sensor POST body and return a clean ``Reading``.

    Raises ``ValidationError`` with a message that names the field.
    """
    if raw_size is not None and raw_size > MAX_PAYLOAD_BYTES:
        raise ValidationError(f"payload larger than {MAX_PAYLOAD_BYTES} bytes")
    if not isinstance(payload, Mapping):
        raise ValidationError("payload must be a JSON object")
    if len(payload) > MAX_FIELDS:
        raise ValidationError(f"payload has more than {MAX_FIELDS} fields")
    if spec.name not in payload:
        raise ValidationError(f"missing required field '{spec.name}'", spec.name)
    value = _as_number(payload[spec.name], spec.name)
    if not spec.min_valid <= value <= spec.max_valid:
        raise ValidationError(
            f"'{spec.name}' = {value} is outside the valid range "
            f"[{spec.min_valid}, {spec.max_valid}]",
            spec.name,
        )
    return Reading(spec.name, _timestamp(payload.get("timestamp"), now), value)


def revalidate(reading: Any, spec: StreamSpec) -> Reading:
    """Second validation layer used right before the AI call (defence in depth)."""
    if not isinstance(reading, Reading):
        raise ValidationError("AI layer received an object that is not a Reading")
    return validate_payload(
        {spec.name: reading.value, "timestamp": reading.timestamp}, spec, now=reading.timestamp
    )
