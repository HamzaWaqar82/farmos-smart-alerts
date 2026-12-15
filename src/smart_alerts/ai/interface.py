"""The AI component's contract.

Business modules depend only on this file: ``Scorer`` (the adapter interface),
``ScoreRequest`` (what the AI is allowed to see) and ``ScoreResult`` (the
standard result object). Any model or provider that implements ``Scorer`` can
be swapped in through configuration without changing business code.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field

FLAG_NORMAL = "normal"
FLAG_UNUSUAL = "unusual"
VALID_FLAGS = (FLAG_NORMAL, FLAG_UNUSUAL)


class ScorerError(Exception):
    """Base class for every handled AI failure."""

    event = "error"


class ScorerUnavailableError(ScorerError):
    """The model or service cannot be reached."""

    event = "unavailable"


class ScorerTimeoutError(ScorerError):
    """The model did not answer within the configured time limit."""

    event = "timeout"


class ScorerAuthError(ScorerError):
    """The provider rejected the credentials."""

    event = "auth_error"


class MalformedResponseError(ScorerError):
    """The provider answered, but not with a valid result object."""

    event = "invalid_output"


class NotEnoughDataError(ScorerError):
    """The stream does not have enough history to fit a model."""

    event = "no_model"


@dataclass(frozen=True)
class ScoreRequest:
    """Sanitised input for the AI: only the stream name, time and numbers.

    ``history`` holds recent ``(timestamp, value)`` pairs before ``timestamp``.
    No keys, user data or free text are ever placed in a request.
    """

    stream: str
    timestamp: int
    value: float
    history: Sequence[tuple[int, float]] = field(default_factory=tuple)


@dataclass(frozen=True)
class ScoreResult:
    """Standard result object returned by every adapter (not validated here)."""

    flag: str
    score: float
    cutoff: float
    confidence: float
    reasons: tuple[str, ...]
    model_version: str
    latency_ms: float = 0.0


def confidence_from_score(score: float, cutoff: float) -> float:
    """Map distance from the cut-off to a 0.5-1.0 confidence value.

    A score exactly at the cut-off is maximally uncertain (0.5); a score twice
    the cut-off (or zero) is fully confident (1.0).
    """
    if cutoff <= 0:
        return 0.5
    distance = abs(score - cutoff) / cutoff
    return round(0.5 + 0.5 * min(1.0, distance), 4)


class Scorer(ABC):
    """Adapter interface for an anomaly-scoring model or provider."""

    name: str = "abstract"

    @abstractmethod
    def score(self, request: ScoreRequest) -> ScoreResult:
        """Score one reading. Raise a ``ScorerError`` subclass on handled failure."""

    def fit(self, stream: str, history: Sequence[tuple[int, float]]) -> str:
        """Train (or retrain) a model for one stream and return its version string."""
        raise NotImplementedError(f"{self.name} does not support training")

    def model_version(self, stream: str) -> str | None:
        """Return the active model version for a stream, if one exists."""
        return None
