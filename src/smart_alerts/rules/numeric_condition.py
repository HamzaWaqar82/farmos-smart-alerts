"""The existing farmOS fixed rule ("value < X" or "value > X"), unchanged in behaviour.

Port of ``NumericCondition::evaluate()`` from farmOS 4.x.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class NumericCondition:
    """Compare a value with a constant threshold."""

    condition: str  # "<" or ">"
    threshold: float
    negate: bool = False

    def __post_init__(self) -> None:
        if self.condition not in ("<", ">"):
            raise ValueError("condition must be '<' or '>'")

    def evaluate(self, value: float) -> bool:
        result = value < self.threshold if self.condition == "<" else value > self.threshold
        return not result if self.negate else result

    def summary(self) -> str:
        word = {"<": "less than", ">": "greater than"}[self.condition]
        neg = "not " if self.negate else ""
        return f"The value is {neg}{word} {self.threshold:g}."


def evaluate_all(conditions: list[NumericCondition], value: float, operator: str = "or") -> bool:
    """Combine several conditions with 'or' / 'and' (farmOS condition_operator)."""
    if not conditions:
        return False
    results = [c.evaluate(value) for c in conditions]
    return all(results) if operator == "and" else any(results)
