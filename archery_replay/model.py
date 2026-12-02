from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional


@dataclass
class LoadIssue:
    code: str
    source: str
    row: int
    message: str
    raw: Any = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "source": self.source,
            "row": self.row,
            "message": self.message,
            "raw": self.raw,
        }


@dataclass(frozen=True)
class Member:
    member_id: str
    prep_duration: int
    aim_duration: int
    recovery_amount: int
    initial_action_value: int
    priority: int = 1000
    overflow_threshold: int = 12

    def as_dict(self) -> dict[str, Any]:
        return {
            "member_id": self.member_id,
            "prep_duration": self.prep_duration,
            "aim_duration": self.aim_duration,
            "recovery_amount": self.recovery_amount,
            "initial_action_value": self.initial_action_value,
            "priority": self.priority,
            "overflow_threshold": self.overflow_threshold,
        }


@dataclass(frozen=True)
class ActionDeclaration:
    action_id: str
    member_id: str
    declared_at: int
    required_action_value: int
    prerequisite: Optional[str]
    interruptible: bool
    rush_priority: Optional[int] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "action_id": self.action_id,
            "member_id": self.member_id,
            "declared_at": self.declared_at,
            "required_action_value": self.required_action_value,
            "prerequisite": self.prerequisite,
            "interruptible": self.interruptible,
            "rush_priority": self.rush_priority,
        }


@dataclass(frozen=True)
class TrainingEvent:
    event_id: str
    event_type: str
    time: int
    member_id: Optional[str] = None
    note: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "type": self.event_type,
            "time": self.time,
            "member_id": self.member_id,
            "note": self.note,
        }


@dataclass
class Scenario:
    seed: int
    default_overflow_threshold: int
    members: dict[str, Member]
    actions: list[ActionDeclaration]
    events: list[TrainingEvent]
    issues: list[LoadIssue] = field(default_factory=list)
    source_files: dict[str, str] = field(default_factory=dict)
    version: int = 1

    def members_payload(self) -> list[dict[str, Any]]:
        return [self.members[mid].as_dict() for mid in sorted(self.members)]

    def actions_payload(self) -> list[dict[str, Any]]:
        return [action.as_dict() for action in self.actions]

    def events_payload(self) -> list[dict[str, Any]]:
        return [event.as_dict() for event in self.events]

    def parameter_payload(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "default_overflow_threshold": self.default_overflow_threshold,
            "members": self.members_payload(),
            "actions": self.actions_payload(),
            "events": self.events_payload(),
        }


def is_strict_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def canonical_event_order(event: TrainingEvent) -> tuple[Any, ...]:
    type_order = {"rush": 0, "coach_stop": 1}
    return (event.time, type_order.get(event.event_type, 9), event.event_id)
