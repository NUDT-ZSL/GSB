from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class DeviceSpec:
    device_id: str
    time_slice_capacity: int
    memory_capacity_mb: int
    time_slice_seconds: int = 30


@dataclass(frozen=True)
class ReplicaSpec:
    replica_id: str
    scanner_group: str
    memory_required_mb: int
    estimated_slices: int
    retention_weight: float


@dataclass
class Lease:
    lease_id: str
    replica_id: str
    device_id: str
    start_tick: int
    end_tick: int
    time_slices: int
    memory_mb: int
    retention_weight: float
    status: str = "active"
    renewal_count: int = 0
    actual_end_tick: int | None = None
    expired_at_tick: int | None = None

    @property
    def planned_interval(self) -> list[int]:
        return [self.start_tick, self.end_tick]


@dataclass
class ReplicaRuntime:
    spec: ReplicaSpec
    state: str = "idle"
    lease_id: str | None = None
    request_tick: int | None = None
    queued_since_tick: int | None = None
    cumulative_wait_ticks: int = 0
    total_wait_ticks: int = 0
    max_wait_ticks: int = 0
    request_count: int = 0
    grant_count: int = 0
    eviction_count: int = 0
    completion_count: int = 0
    last_grant_tick: int | None = None
    last_completion_tick: int | None = None
    last_eviction_tick: int | None = None
    regrant_after_evicted_lease_id: str | None = None
    cooldown_until_tick: int = 0

    def waited_ticks_at(self, tick: int) -> int:
        waited = self.total_wait_ticks
        if self.state == "waiting" and self.queued_since_tick is not None:
            waited += max(0, tick - self.queued_since_tick)
        return waited


@dataclass
class EventRecord:
    seq: int
    event_id: str
    tick: int
    event_type: str
    device_id: str
    replica_id: str | None
    reason: str
    payload: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "event_id": self.event_id,
            "tick": self.tick,
            "type": self.event_type,
            "device_id": self.device_id,
            "replica_id": self.replica_id,
            "reason": self.reason,
            **self.payload,
        }


@dataclass
class KernelResult:
    version: str
    device_id: str
    simulation_end_tick: int
    initial_states: list[dict[str, Any]]
    events: list[EventRecord]
    leases: list[Lease]
    utilization: list[dict[str, Any]]
    capacity_audit: dict[str, Any]
    summary: dict[str, Any]

