from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .common import D


PRIORITY_RANK = {
    "HIGH": 1,
    "P1": 1,
    "高": 1,
    "MEDIUM": 2,
    "P2": 2,
    "中": 2,
    "LOW": 3,
    "P3": 3,
    "低": 3,
}

PRIORITY_LABEL = {1: "HIGH", 2: "MEDIUM", 3: "LOW"}


@dataclass(frozen=True)
class Cabin:
    cabin_id: str
    cabin_name: str
    cargo_category: str = ""
    capacity_teu: int | None = None
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "Cabin":
        cabin_id = str(row.get("cabin_id") or row.get("id") or "").strip()
        if not cabin_id:
            raise ValueError("cabin missing cabin_id")
        capacity = row.get("capacity_teu", row.get("capacity"))
        return cls(
            cabin_id=cabin_id,
            cabin_name=str(row.get("cabin_name") or cabin_id),
            cargo_category=str(row.get("cargo_category") or ""),
            capacity_teu=int(capacity) if capacity is not None else None,
            raw=row,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "cabin_id": self.cabin_id,
            "cabin_name": self.cabin_name,
            "cargo_category": self.cargo_category,
            "capacity_teu": self.capacity_teu,
        }


@dataclass(frozen=True)
class LinkConfigVersion:
    config_version: str
    effective_at: Decimal
    token_refill_rate: Decimal
    burst_capacity: Decimal
    token_cost_per_event: Decimal
    window_seconds: Decimal
    window_step_seconds: Decimal
    queue_capacity: int
    one_way_delay_seconds: Decimal
    freshness_seconds: Decimal
    contract_rate: Decimal
    token_shortage_shed_min_queue: int = 3
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @classmethod
    def from_dict(cls, row: dict[str, Any]) -> "LinkConfigVersion":
        version = str(row.get("config_version") or row.get("version") or "").strip()
        if not version:
            raise ValueError("link config missing config_version")
        window_seconds = D(row["window_seconds"])
        window_step = D(row.get("window_step_seconds", window_seconds))
        if window_seconds <= 0 or window_step <= 0:
            raise ValueError("window lengths must be positive")
        rate = D(row["token_refill_rate"])
        burst = D(row["burst_capacity"])
        if rate <= 0 or burst <= 0:
            raise ValueError("token rate and burst capacity must be positive")
        queue_capacity = int(row["queue_capacity"])
        if queue_capacity <= 0:
            raise ValueError("queue_capacity must be positive")
        owd = D(row.get("one_way_delay_seconds", "0"))
        freshness = D(row.get("freshness_seconds", "0"))
        if owd < 0 or freshness <= 0:
            raise ValueError("link delay and freshness parameters are invalid")
        contract_rate = D(row.get("contract_average_rate", rate))
        if contract_rate <= 0:
            raise ValueError("contract_average_rate must be positive")
        return cls(
            config_version=version,
            effective_at=D(row.get("effective_at", "0")),
            token_refill_rate=rate,
            burst_capacity=burst,
            token_cost_per_event=D(row.get("token_cost_per_event", "1")),
            window_seconds=window_seconds,
            window_step_seconds=window_step,
            queue_capacity=queue_capacity,
            one_way_delay_seconds=owd,
            freshness_seconds=freshness,
            contract_rate=contract_rate,
            token_shortage_shed_min_queue=int(
                row.get("token_shortage_shed_min_queue", 3)
            ),
            raw=row,
        )

    def deadline_for(self, collected_at: Decimal) -> Decimal:
        """Latest dequeue/send time that keeps estimated shore arrival fresh."""
        return collected_at + self.freshness_seconds - self.one_way_delay_seconds

    def to_dict(self) -> dict[str, Any]:
        return {
            "config_version": self.config_version,
            "effective_at": format(self.effective_at, "f"),
            "token_refill_rate": format(self.token_refill_rate, "f"),
            "burst_capacity": format(self.burst_capacity, "f"),
            "token_cost_per_event": format(self.token_cost_per_event, "f"),
            "window_seconds": format(self.window_seconds, "f"),
            "window_step_seconds": format(self.window_step_seconds, "f"),
            "queue_capacity": self.queue_capacity,
            "one_way_delay_seconds": format(self.one_way_delay_seconds, "f"),
            "freshness_seconds": format(self.freshness_seconds, "f"),
            "contract_average_rate": format(self.contract_rate, "f"),
            "token_shortage_shed_min_queue": self.token_shortage_shed_min_queue,
        }


@dataclass
class CargoEvent:
    event_id: str
    cargo_key: str
    cabin_id: str
    sequence_no: int
    collected_at: Decimal
    sent_at: Decimal
    priority: str
    priority_rank: int
    input_index: int
    token_cost: Decimal
    clock_skew: bool = False
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def priority_label(self) -> str:
        return PRIORITY_LABEL[self.priority_rank]

    def queue_key(self) -> tuple[int, Decimal, int, str]:
        """Required dequeue order: priority, collection time, sequence, id."""
        return (self.priority_rank, self.collected_at, self.sequence_no, self.event_id)

    def deadline_at(self, config: LinkConfigVersion | None) -> Decimal:
        if config is None:
            return self.collected_at
        return config.deadline_for(self.collected_at)

    def to_input_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "cargo_key": self.cargo_key,
            "cabin_id": self.cabin_id,
            "sequence_no": self.sequence_no,
            "collected_at": format(self.collected_at, "f"),
            "sent_at": format(self.sent_at, "f"),
            "priority": self.priority,
            "token_cost": format(self.token_cost, "f"),
            "clock_skew": self.clock_skew,
        }


@dataclass
class Rejection:
    event_id: str
    sequence_no: int | None
    cabin_id: str | None
    input_index: int
    reason_code: str
    reason: str
    reasons: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "sequence_no": self.sequence_no,
            "cabin_id": self.cabin_id,
            "input_index": self.input_index,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "reasons": self.reasons,
            "raw": self.raw,
        }
