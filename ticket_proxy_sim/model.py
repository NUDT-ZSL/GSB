"""Shared data model and deterministic time helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


TICKS_PER_SECOND = 1_000_000
INF_TICK = 10**18

REQUEST_TYPE_PRIORITY = {
    "scan": 3,
    "reentry": 2,
    "refund": 1,
}

REQUEST_TYPE_LABELS = {
    "scan": "扫码核验",
    "reentry": "重复入场复核",
    "refund": "退票查询",
}


def seconds_to_ticks(value: float) -> int:
    return int(round(float(value) * TICKS_PER_SECOND))


def ticks_to_seconds(value: int | float | None, digits: int = 6) -> float | None:
    if value is None:
        return None
    return round(float(value) / TICKS_PER_SECOND, digits)


@dataclass(frozen=True)
class Instance:
    id: str
    name: str
    weight: int
    healthy: bool = True


@dataclass(frozen=True)
class Gate:
    id: str
    entrance_id: str
    instance_id: str


@dataclass(frozen=True)
class Entrance:
    id: str
    name: str
    gate_ids: tuple[str, ...]


@dataclass(frozen=True)
class RequestSpec:
    id: str
    arrival_tick: int
    arrival_order: int
    entrance_id: str
    gate_id: str
    request_type: str
    delay_samples: dict[str, int]
    input_index: int


@dataclass(frozen=True)
class OutageWindow:
    id: str
    instance_id: str
    start_tick: int
    end_tick: int
    reason: str = "transient_disconnect"


@dataclass(frozen=True)
class PoolConfig:
    max_idle_connections: int
    max_concurrent_per_connection: int
    idle_timeout_tick: int
    verify_deadline_tick: int
    reroute_penalty_tick: int

    def as_dict(self) -> dict[str, float | int]:
        return {
            "max_idle_connections": self.max_idle_connections,
            "max_concurrent_per_connection": self.max_concurrent_per_connection,
            "idle_timeout_seconds": ticks_to_seconds(self.idle_timeout_tick),
            "verify_deadline_seconds": ticks_to_seconds(self.verify_deadline_tick),
            "reroute_penalty_seconds": ticks_to_seconds(self.reroute_penalty_tick),
        }


@dataclass(frozen=True)
class ConfigTimeline:
    """Pool configuration, optionally replaced at one logical instant."""

    before: PoolConfig
    after: PoolConfig | None = None
    change_tick: int | None = None

    def at(self, tick: int) -> PoolConfig:
        if self.after is None or self.change_tick is None:
            return self.before
        return self.after if tick >= self.change_tick else self.before

    def is_changed(self) -> bool:
        return self.after is not None and self.after != self.before


@dataclass(frozen=True)
class Project:
    schema_version: int
    name: str
    seed: int | None
    entrances: tuple[Entrance, ...]
    gates: tuple[Gate, ...]
    instances: tuple[Instance, ...]
    requests: tuple[RequestSpec, ...]
    outages: tuple[OutageWindow, ...]
    policy: PoolConfig
    request_type_priorities: dict[str, int] = field(
        default_factory=lambda: dict(REQUEST_TYPE_PRIORITY)
    )

    @property
    def entrance_by_id(self) -> dict[str, Entrance]:
        return {item.id: item for item in self.entrances}

    @property
    def gate_by_id(self) -> dict[str, Gate]:
        return {item.id: item for item in self.gates}

    @property
    def instance_by_id(self) -> dict[str, Instance]:
        return {item.id: item for item in self.instances}


def canonical_request_sort_key(request: RequestSpec) -> tuple[int, int, str]:
    return (request.arrival_tick, request.arrival_order, request.id)


def request_priority(request_type: str, priorities: dict[str, int] | None = None) -> int:
    table = priorities or REQUEST_TYPE_PRIORITY
    return int(table.get(request_type, 0))


def default_rejected_result(
    request_id: str,
    input_index: int,
    entry_id: str | None,
    errors: list[dict[str, Any]],
) -> dict[str, Any]:
    relevant = [
        item
        for item in errors
        if item.get("entry_id") in (None, entry_id, "*")
        or item.get("request_id") == request_id
    ]
    return {
        "request_id": request_id,
        "input_index": input_index,
        "arrival_time": None,
        "arrival_order": None,
        "entrance_id": entry_id,
        "gate_id": None,
        "request_type": None,
        "status": "rejected",
        "status_reason": "project_load_error",
        "connection_id": None,
        "connection_reused": None,
        "new_connection": None,
        "connection_reuse_count": None,
        "active_requests_on_connection": None,
        "queue_position": None,
        "queue_position_kind": None,
        "arrival_batch_rank": None,
        "pool_queue_position": None,
        "connection_queue_position": None,
        "allocation_order": None,
        "pool_wait_seconds": None,
        "connection_wait_seconds": None,
        "total_wait_seconds": None,
        "initial_instance_id": None,
        "instance_id": None,
        "reroutes": [],
        "reroute_count": 0,
        "reroute_delay_seconds": None,
        "processing_delay_seconds": None,
        "start_time_seconds": None,
        "finish_time_seconds": None,
        "total_latency_seconds": None,
        "deadline_seconds": None,
        "timed_out": None,
        "deadline_met": None,
        "dominant_delay_component": None,
        "timeout_attribution": None,
        "unreachable": False,
        "unreachable_reason": None,
        "delay_breakdown_seconds": {
            "pool_wait": None,
            "connection_wait": None,
            "instance_processing": None,
            "outage_reroute": None,
        },
        "load_error_codes": sorted({item["code"] for item in relevant}),
    }

