from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Any


STATE_NORMAL = "正常"
STATE_DEFECT = "缺陷待处理"
STATE_REPAIR = "维修中"
STATE_RECHECK = "复检待定"
STATE_RECOVERED = "已恢复"

KNOWN_STATES = (
    STATE_NORMAL,
    STATE_DEFECT,
    STATE_REPAIR,
    STATE_RECHECK,
    STATE_RECOVERED,
)

STATE_SORT_RANK = {
    STATE_NORMAL: 0,
    STATE_DEFECT: 1,
    STATE_REPAIR: 2,
    STATE_RECHECK: 3,
    STATE_RECOVERED: 4,
}

DEFECT_LEVELS = {
    "一": 1,
    "二": 2,
    "三": 3,
    "1": 1,
    "2": 2,
    "3": 3,
    "I": 1,
    "II": 2,
    "III": 3,
}


@dataclass
class NormalizedTime:
    date_value: date | None
    precision: str
    source: str
    expression: str | None = None
    reason: str | None = None
    sequence: int = 0
    phase: str | None = None

    @property
    def known(self) -> bool:
        return self.date_value is not None

    @property
    def iso_date(self) -> str | None:
        return self.date_value.isoformat() if self.date_value else None

    @property
    def timestamp(self) -> str | None:
        if self.date_value is None:
            return None
        return f"{self.date_value.isoformat()}T00:00:00+08:00"

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.iso_date,
            "timestamp": self.timestamp,
            "precision": self.precision,
            "known": self.known,
            "source": self.source,
            "expression": self.expression,
            "phase": self.phase,
            "sequence": self.sequence,
            "reason": self.reason,
        }


@dataclass
class WorkOrder:
    path: str
    work_order_id: str
    wheel_ids: tuple[str, ...]
    inspection_date: date | None
    narrative: str
    raw_text: str
    narrative_start: int
    metadata: dict[str, str] = field(default_factory=dict)

    @property
    def primary_wheel_id(self) -> str | None:
        return self.wheel_ids[0] if self.wheel_ids else None


@dataclass
class Sentence:
    text: str
    start: int
    end: int


@dataclass
class AxleMention:
    raw: str
    canonical: str
    start: int
    end: int


@dataclass
class DefectEvent:
    event_id: str
    work_order_id: str
    wheel_id: str | None
    defect_type: str
    axle: str | None
    axle_normalized: str | None
    dimensions_mm: dict[str, float]
    level: int | None
    evidence: str
    evidence_start: int
    evidence_end: int
    type_start: int
    type_end: int
    time: NormalizedTime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "work_order_id": self.work_order_id,
            "wheel_id": self.wheel_id,
            "type": self.defect_type,
            "axle": self.axle,
            "axle_normalized": self.axle_normalized,
            "dimensions_mm": self.dimensions_mm,
            "level": self.level,
            "time": self.time.to_dict() if self.time else None,
            "evidence": self.evidence,
            "evidence_start": self.evidence_start,
            "evidence_end": self.evidence_end,
        }


@dataclass
class ActionEvent:
    event_id: str
    work_order_id: str
    wheel_id: str | None
    kind: str
    action: str
    state: str
    evidence: str
    evidence_start: int
    evidence_end: int
    action_start: int
    action_end: int
    detail: dict[str, Any] = field(default_factory=dict)
    time: NormalizedTime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "work_order_id": self.work_order_id,
            "wheel_id": self.wheel_id,
            "kind": self.kind,
            "action": self.action,
            "state": self.state,
            "time": self.time.to_dict() if self.time else None,
            "evidence": self.evidence,
            "evidence_start": self.evidence_start,
            "evidence_end": self.evidence_end,
            "detail": self.detail,
        }


@dataclass
class UnrecognizedItem:
    work_order_id: str
    wheel_id: str | None
    reason: str
    evidence: str
    evidence_start: int
    evidence_end: int
    candidate_type: str | None = None
    candidate_axle: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "work_order_id": self.work_order_id,
            "wheel_id": self.wheel_id,
            "reason": self.reason,
            "candidate_type": self.candidate_type,
            "candidate_axle": self.candidate_axle,
            "evidence": self.evidence,
            "evidence_start": self.evidence_start,
            "evidence_end": self.evidence_end,
        }


@dataclass
class TimelineEvent:
    event_id: str
    work_order_id: str
    wheel_id: str
    state: str
    kind: str
    description: str
    evidence: str
    evidence_start: int
    evidence_end: int
    source_index: int
    time: NormalizedTime
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def sort_key(self) -> tuple[Any, ...]:
        if self.time.date_value is None:
            return (1, date.max, self.source_index, self.time.sequence)
        return (
            0,
            self.time.date_value,
            self.source_index,
            self.time.sequence,
        )

    def to_dict(self) -> dict[str, Any]:
        result = {
            "event_id": self.event_id,
            "work_order_id": self.work_order_id,
            "state": self.state,
            "kind": self.kind,
            "description": self.description,
            "time": self.time.to_dict(),
            "evidence": self.evidence,
            "evidence_start": self.evidence_start,
            "evidence_end": self.evidence_end,
        }
        result.update(self.details)
        return result


@dataclass
class TransitionCheck:
    wheel_id: str
    source_event: TimelineEvent
    target_event: TimelineEvent
    compliant: bool
    rule_id: str | None
    rule_line: int | None
    allowed: bool | None
    reason: str | None = None
    missing_states: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "wheel_id": self.wheel_id,
            "source": self.source_event.state,
            "target": self.target_event.state,
            "compliant": self.compliant,
            "rule_id": self.rule_id,
            "rule_line": self.rule_line,
            "allowed_flag": self.allowed,
            "reason": self.reason,
            "missing_states": self.missing_states,
            "source_event_id": self.source_event.event_id,
            "target_event_id": self.target_event.event_id,
            "source_work_order_id": self.source_event.work_order_id,
            "target_work_order_id": self.target_event.work_order_id,
            "evidence": self.target_event.evidence,
        }


@dataclass
class Warning:
    warning_id: str
    wheel_id: str
    work_order_id: str
    rule_id: str
    rule_line: int | None
    source_state: str
    target_state: str
    warning_type: str
    message: str
    evidence: str
    source_evidence: str | None = None
    missing_states: list[str] = field(default_factory=list)
    source_event_id: str | None = None
    target_event_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "warning_id": self.warning_id,
            "wheel_id": self.wheel_id,
            "work_order_id": self.work_order_id,
            "rule_id": self.rule_id,
            "rule_line": self.rule_line,
            "source_state": self.source_state,
            "target_state": self.target_state,
            "type": self.warning_type,
            "message": self.message,
            "evidence": self.evidence,
            "source_evidence": self.source_evidence,
            "missing_states": self.missing_states,
            "source_event_id": self.source_event_id,
            "target_event_id": self.target_event_id,
        }


@dataclass
class TimeConflict:
    wheel_id: str
    work_order_id: str
    conflict_type: str
    message: str
    evidence: str
    evidence_start: int
    evidence_end: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "wheel_id": self.wheel_id,
            "work_order_id": self.work_order_id,
            "type": self.conflict_type,
            "message": self.message,
            "evidence": self.evidence,
            "evidence_start": self.evidence_start,
            "evidence_end": self.evidence_end,
        }
