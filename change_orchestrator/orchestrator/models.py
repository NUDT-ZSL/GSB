"""核心数据模型与领域常量。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class ConflictType(str, Enum):
    """三类冲突（业务要求 2）。"""

    UPSTREAM_DOWNSTREAM = "upstream_downstream"
    SHARED_RESOURCE = "shared_resource"
    SAME_SERVICE = "same_service"


CONFLICT_TYPE_LABELS = {
    ConflictType.UPSTREAM_DOWNSTREAM.value: "上下游同时变更",
    ConflictType.SHARED_RESOURCE.value: "共享资源同时变更",
    ConflictType.SAME_SERVICE.value: "同服务多变更",
}

# 主冲突类型归因优先级：数据链路正确性 > 共享状态 > 同服务互斥。
# 复盘案例中同一对变更同时命中前两类，主类型取优先级最高者，
# 但全部命中类型都会保留在 conflict_types 中，避免漏检归因。
PRIMARY_PRIORITY = {
    ConflictType.UPSTREAM_DOWNSTREAM.value: 0,
    ConflictType.SHARED_RESOURCE.value: 1,
    ConflictType.SAME_SERVICE.value: 2,
}


class Verdict(str, Enum):
    SCHEDULED = "scheduled"
    UNSCHEDULED = "unscheduled"


class AdviceAction(str, Enum):
    DEFER = "defer"          # 延后到下一维护窗口
    SPLIT = "split"          # 拆分变更为多个可容纳的子变更
    RESCHEDULE = "reschedule"  # 改期并消解次序/循环矛盾


ADVICE_ACTION_LABELS = {
    AdviceAction.DEFER.value: "延后",
    AdviceAction.SPLIT.value: "拆分",
    AdviceAction.RESCHEDULE.value: "改期",
}


@dataclass
class WindowSpec:
    window_id: str
    start_iso: str
    minutes: int
    rules: dict[str, Any] = field(default_factory=dict)
    source: str = "window.json"

    @property
    def end_minute(self) -> int:
        return int(self.minutes)

    def rule(self, key: str, default: Any = None) -> Any:
        return self.rules.get(key, default)


@dataclass
class FieldIssue:
    code: str
    field: str
    message: str
    source: str = ""
    value: Any = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "field": self.field,
            "message": self.message,
            "source": self.source,
            "value": self.value,
        }


@dataclass
class Change:
    """归一后的统一变更表行。"""

    change_id: str
    window_id: str
    team: str = ""
    title: str = ""
    change_type: str = ""
    affected_services: list[str] = field(default_factory=list)
    planned_start_minute: int | None = None
    duration_minutes: int | None = None
    planned_end_minute: int | None = None
    shared_resources: list[str] = field(default_factory=list)
    order_after: list[str] = field(default_factory=list)
    valid: bool = True
    issues: list[FieldIssue] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def service_id(self) -> str | None:
        return self.affected_services[0] if self.affected_services else None

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "window_id": self.window_id,
            "team": self.team,
            "title": self.title,
            "change_type": self.change_type,
            "affected_services": list(self.affected_services),
            "service_id": self.service_id,
            "planned_start_minute": self.planned_start_minute,
            "duration_minutes": self.duration_minutes,
            "planned_end_minute": self.planned_end_minute,
            "shared_resources": list(self.shared_resources),
            "order_after": list(self.order_after),
            "valid": self.valid,
            "issues": [i.to_dict() for i in self.issues],
            "field_sources": dict(self.sources),
        }


@dataclass
class InvalidApplication:
    """无效申请清单行（保留原始定位信息与字段来源）。"""

    ref: str
    change_id: str | None
    index: int
    issues: list[FieldIssue] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ref": self.ref,
            "change_id": self.change_id,
            "source_index": self.index,
            "invalid_reasons": [
                {"code": i.code, "field": i.field, "message": i.message,
                 "source": i.source, "value": i.value}
                for i in self.issues
            ],
            "raw": self.raw,
        }


@dataclass
class ConflictPair:
    pair_key: str
    change_a: str
    change_b: str
    conflict_types: list[str]
    primary_type: str
    basis: dict[str, Any]
    same_window: bool = True
    time_overlap: bool = False
    overlap_minutes: int = 0

    @staticmethod
    def key(a: str, b: str) -> str:
        return "|".join(sorted((a, b)))

    def to_dict(self) -> dict[str, Any]:
        return {
            "pair_key": self.pair_key,
            "change_a": self.change_a,
            "change_b": self.change_b,
            "conflict_types": list(self.conflict_types),
            "conflict_type_labels": [CONFLICT_TYPE_LABELS[t] for t in self.conflict_types],
            "primary_type": self.primary_type,
            "primary_type_label": CONFLICT_TYPE_LABELS[self.primary_type],
            "basis": self.basis,
            "same_window": self.same_window,
            "time_overlap": self.time_overlap,
            "overlap_minutes": self.overlap_minutes,
        }


@dataclass
class PrecedenceEdge:
    before: str
    after: str
    kind: str  # service_dependency | explicit_order
    basis: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"before": self.before, "after": self.after,
                "kind": self.kind, "basis": self.basis}


@dataclass
class Batch:
    batch_uid: str
    batch_index: int
    change_ids: list[str]
    ordered_change_ids: list[str]
    duration_minutes: int
    span_minutes: int
    capacity_ok: bool
    capacity_split: bool = False
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_uid": self.batch_uid,
            "batch_index": self.batch_index,
            "change_ids": list(self.change_ids),
            "ordered_change_ids": list(self.ordered_change_ids),
            "duration_minutes_serial": self.duration_minutes,
            "span_minutes_parallel": self.span_minutes,
            "capacity_ok": self.capacity_ok,
            "capacity_split": self.capacity_split,
            "notes": list(self.notes),
        }


@dataclass
class AdviceItem:
    change_id: str
    action: str
    action_label: str
    conflict_degree: int
    reason_code: str
    reason: str
    targets: list[dict[str, Any]] = field(default_factory=list)
    basis_entries: list[dict[str, Any]] = field(default_factory=list)
    alternative_actions: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "change_id": self.change_id,
            "recommended_action": self.action,
            "recommended_action_label": self.action_label,
            "conflict_degree": self.conflict_degree,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "conflict_targets": self.targets,
            "basis_entries": self.basis_entries,
            "alternative_actions": list(self.alternative_actions),
        }
