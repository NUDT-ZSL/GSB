"""Unified normalized scaling model plus field provenance."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class FieldSource:
    """Provenance of one normalized field."""

    source_version: str
    field_path: str
    raw_value: Any

    def to_dict(self) -> Dict[str, Any]:
        return {
            "source_version": self.source_version,
            "field_path": self.field_path,
            "raw_value": self.raw_value,
        }


@dataclass
class ScalingPolicy:
    """Normalized scaling declaration for one service."""

    service: str
    namespace: str
    min_replicas: int
    max_replicas: int
    metric_name: str
    threshold: float
    rounding: str  # ceil | floor | round
    cooldown_up_ticks: int
    cooldown_down_ticks: int
    max_step_up: int
    max_step_down: int
    protected: bool
    min_alive: int
    source_file: str
    schema_version: str
    provenance: Dict[str, FieldSource] = field(default_factory=dict)

    def desired_replicas(self, metric_value: float) -> int:
        """Desired replicas from a metric value, clamped into [min, max]."""
        raw = metric_value / self.threshold
        if self.rounding == "ceil":
            n = math.ceil(raw - 1e-9)
        elif self.rounding == "floor":
            n = math.floor(raw + 1e-9)
        elif self.rounding == "round":
            n = math.floor(raw + 0.5)
        else:  # pragma: no cover - guarded at normalization time
            raise ValueError(f"unknown rounding rule: {self.rounding}")
        return max(self.min_replicas, min(self.max_replicas, n))

    def raw_ratio(self, metric_value: float) -> float:
        return metric_value / self.threshold

    def provenance_dict(self) -> Dict[str, Any]:
        return {k: v.to_dict() for k, v in self.provenance.items()}


@dataclass
class FilledMetric:
    """Metric value after missing-probe inheritance."""

    tick: int
    value: float
    inherited: bool
    inherited_from: Optional[int]  # tick the value was inherited from
    chain: List[int]  # inheritance chain of source ticks


@dataclass
class Decision:
    """One tick scaling decision for one service."""

    tick: int
    service: str
    metric_value: float
    metric_inherited: bool
    desired: int
    before: int
    after: int
    direction: str  # up | down | none
    suppressed: bool
    suppress_reason: Optional[str]
    protection_applied: bool
    trigger: Dict[str, Any]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tick": self.tick,
            "service": self.service,
            "metric_value": self.metric_value,
            "metric_inherited": self.metric_inherited,
            "desired": self.desired,
            "before": self.before,
            "after": self.after,
            "direction": self.direction,
            "suppressed": self.suppressed,
            "suppress_reason": self.suppress_reason,
            "protection_applied": self.protection_applied,
            "trigger": self.trigger,
        }


@dataclass
class ProtectionRecord:
    """Per-tick inventory-deduction replica protection entry."""

    tick: int
    service: str
    replicas: int
    min_alive: int
    protected_ok: bool
    capacity: float
    demand: float
    capacity_satisfied: bool
    capacity_gap: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "tick": self.tick,
            "service": self.service,
            "replicas": self.replicas,
            "min_alive": self.min_alive,
            "protected_ok": self.protected_ok,
            "capacity": self.capacity,
            "demand": self.demand,
            "capacity_satisfied": self.capacity_satisfied,
            "capacity_gap": self.capacity_gap,
        }
