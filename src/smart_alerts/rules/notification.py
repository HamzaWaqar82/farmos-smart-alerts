"""Data Stream Notification with hysteresis (port of farmOS DataStreamEventSubscriber).

Assignment 1 defect L4 is fixed here: the farmOS loop used ``return`` and so
skipped every later notification on the same stream; this port uses ``continue``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from smart_alerts.rules.numeric_condition import NumericCondition, evaluate_all


@dataclass
class NotificationState:
    """Hysteresis counters (farmOS stores these in the Drupal State API)."""

    active: bool = False
    activate_count: int = 0
    deactivate_count: int = 0


@dataclass
class Notification:
    """An alert rule on one stream; ``use_ai`` adds the Unusual reading (AI) condition."""

    id: str
    stream: str
    conditions: list[NumericCondition] = field(default_factory=list)
    operator: str = "or"
    activation_threshold: int = 1
    deactivation_threshold: int = 1
    emails: list[str] = field(default_factory=list)
    enabled: bool = True
    use_ai: bool = False
    shadow_mode: bool = False
    state: NotificationState = field(default_factory=NotificationState)

    def rule_fired(self, value: float) -> bool:
        """Result of the fixed numeric conditions only."""
        return evaluate_all(self.conditions, value, self.operator)


def apply_hysteresis(notification: Notification, condition_met: bool) -> bool:
    """Update counters; return True when the notification becomes active (deliver)."""
    state = notification.state
    if condition_met:
        state.deactivate_count = 0
        state.activate_count += 1
        if not state.active and state.activate_count >= notification.activation_threshold:
            state.active = True
            return True
        return False
    state.activate_count = 0
    state.deactivate_count += 1
    if state.active and state.deactivate_count >= notification.deactivation_threshold:
        state.active = False
    return False


def process_notifications(
    notifications: list[Notification], stream: str, condition_results: dict[str, bool]
) -> list[str]:
    """Run hysteresis for every enabled notification of a stream; return ids to deliver."""
    to_deliver: list[str] = []
    for n in notifications:
        if not n.enabled or n.stream != stream:
            continue  # farmOS used `return` here (defect L4)
        if apply_hysteresis(n, condition_results.get(n.id, False)):
            to_deliver.append(n.id)
    return to_deliver
