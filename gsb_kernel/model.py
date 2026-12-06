"""领域模型：事件、清册、班组配置、订阅规则、回执、订阅变更。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

WILDCARD = "*"


@dataclass(frozen=True)
class EventTypeSpec:
    type_code: str
    name: str
    base_weight: float
    priority: int  # 1(最低) .. 4(最高)
    preempt: bool  # 是否为触发插队重排的最高优先级类型

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_type": self.type_code,
            "name": self.name,
            "base_weight": self.base_weight,
            "priority": self.priority,
            "preempt": self.preempt,
        }


@dataclass
class Catalog:
    event_types: dict[str, EventTypeSpec]
    stands: list[str]
    flights: dict[str, dict[str, Any]]

    def release_time(self, flight_id: str) -> int | None:
        flight = self.flights.get(flight_id)
        if not flight:
            return None
        value = flight.get("release_time")
        return int(value) if value is not None else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_types": {code: spec.to_dict() for code, spec in self.event_types.items()},
            "stands": list(self.stands),
            "flights": dict(self.flights),
        }


@dataclass
class AppConfig:
    seed: int = 20261206
    window_origin: int = 360          # 第一个窗口开始的逻辑时刻（06:00）
    cadence_minutes: int = 15          # 全局窗口长度/投递周期
    horizon_time: int = 540            # 推演覆盖到的最后逻辑时刻（09:00）
    ack_timeout_minutes: int = 20     # 默认回执期限（投递后多少逻辑分钟）
    resend_max: int = 1                # 超时重发上限（记账用冗余尝试次数）
    approach_window_minutes: int = 120 # 紧急度“临近放行”趋近区间
    urgency_boost: float = 2.0         # 临近因子最大加成（time_factor <= 1+boost）

    @property
    def window_count(self) -> int:
        return max(1, (self.horizon_time - self.window_origin) // self.cadence_minutes)

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "time_unit": "minute",
            "window_origin": self.window_origin,
            "cadence_minutes": self.cadence_minutes,
            "horizon_time": self.horizon_time,
            "window_count": self.window_count,
            "ack_timeout_minutes": self.ack_timeout_minutes,
            "resend_max": self.resend_max,
            "urgency": {
                "approach_window_minutes": self.approach_window_minutes,
                "urgency_boost": self.urgency_boost,
            },
        }


@dataclass
class TeamConfig:
    team_id: str
    name: str
    capacity: int
    ack_timeout_minutes: int | None = None

    def ack_timeout(self, default: int) -> int:
        return self.ack_timeout_minutes if self.ack_timeout_minutes is not None else default

    def to_dict(self) -> dict[str, Any]:
        return {
            "team_id": self.team_id,
            "name": self.name,
            "capacity": self.capacity,
            "ack_timeout_minutes": self.ack_timeout_minutes,
        }


@dataclass
class Rule:
    rule_id: str
    team_id: str
    stands: list[str]
    event_types: list[str]
    min_priority: int
    enabled: bool = True
    source_file: str = ""
    source_line: int = 0

    def stand_hit(self, stand: str) -> bool:
        return WILDCARD in self.stands or stand in self.stands

    def type_priority_hit(self, type_code: str, spec: EventTypeSpec) -> bool:
        """类型过滤与优先级下界同时满足才命中。"""
        if spec.priority < self.min_priority:
            return False
        if WILDCARD in self.event_types:
            return True
        return type_code in self.event_types

    def matches(self, stand: str, type_code: str, spec: EventTypeSpec) -> bool:
        return self.enabled and self.stand_hit(stand) and self.type_priority_hit(type_code, spec)

    def specificity(self) -> tuple[int, int]:
        """用于挑选主命中规则：优先级下界越高、显式机位/类型越具体越优先。"""
        explicit_stands = 0 if WILDCARD in self.stands else len(self.stands)
        explicit_types = 0 if WILDCARD in self.event_types else len(self.event_types)
        return (self.min_priority, explicit_stands + explicit_types)

    def to_dict(self) -> dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "team_id": self.team_id,
            "stands": list(self.stands),
            "event_types": list(self.event_types),
            "min_priority": self.min_priority,
            "enabled": self.enabled,
            "source_file": self.source_file,
            "source_line": self.source_line,
        }


@dataclass
class Event:
    event_id: str
    flight_id: str
    stand: str
    event_type: str
    occur_time: int
    report_team: str | None
    source_file: str
    source_line: int
    release_time: int | None = None

    def to_ref(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "flight_id": self.flight_id,
            "stand": self.stand,
            "event_type": self.event_type,
            "occur_time": self.occur_time,
            "report_team": self.report_team,
            "source_file": self.source_file,
            "source_line": self.source_line,
        }


@dataclass
class Rejection:
    event_id: str | None
    source_file: str
    source_line: int
    reason_code: str
    reason: str
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "source_file": self.source_file,
            "source_line": self.source_line,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "raw_record": self.raw,
        }


@dataclass
class Receipt:
    receipt_id: str
    team_id: str
    event_id: str
    ack_time: int
    source_file: str
    source_line: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "team_id": self.team_id,
            "event_id": self.event_id,
            "ack_time": self.ack_time,
            "source_file": self.source_file,
            "confirm_site": f"{self.source_file}:{self.source_line}",
            "source_line": self.source_line,
        }


@dataclass
class SubscriptionChange:
    change_id: str
    change_time: int
    team_id: str
    action: str
    source_file: str
    source_line: int
    rule: Rule | None = None
    rules: list[Rule] = field(default_factory=list)
    rule_id: str | None = None
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "change_time": self.change_time,
            "team_id": self.team_id,
            "action": self.action,
            "rule_id": self.rule_id or (self.rule.rule_id if self.rule else None),
            "rule": self.rule.to_dict() if self.rule else None,
            "rules": [r.to_dict() for r in self.rules],
            "note": self.note,
            "source_file": self.source_file,
            "source_line": self.source_line,
        }


@dataclass
class Scenario:
    base_dir: str
    config: AppConfig
    catalog: Catalog
    teams: dict[str, TeamConfig]
    rules: list[Rule]
    events: list[Event]
    rejections: list[Rejection]
    receipts: list[Receipt]
    changes: list[SubscriptionChange]
    input_paths: dict[str, str] = field(default_factory=dict)
