"""Immutable input models and mutable simulation state."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Deque


@dataclass(frozen=True)
class DeviceConfig:
    name: str
    queue_depth: int
    block_size_kb: float
    service_iops: float
    service_bandwidth_mbps: float
    priority_min: int
    priority_max: int


@dataclass(frozen=True)
class TenantConfig:
    tenant_id: str
    iops_limit: float
    bandwidth_limit_mbps: float
    weight: float
    priority: int
    burst_window_ms: int


@dataclass(frozen=True)
class SimulationConfig:
    stats_window_ms: int
    overlimit_windows: int
    recovery_windows: int
    recovery_usage_ratio: float
    starvation_threshold_ms: int
    max_pending_requests: int
    max_queue_wait_ms: int


@dataclass(frozen=True)
class ScenarioConfig:
    schema_version: int
    device: DeviceConfig
    simulation: SimulationConfig
    tenants: tuple[TenantConfig, ...]


@dataclass(frozen=True)
class Request:
    request_id: str
    tenant_id: str
    arrival_ms: int
    blocks: int
    op: str
    input_order: int


@dataclass(frozen=True)
class ConfigChange:
    at_ms: int
    tenant_id: str
    field: str
    value: float | int
    change_order: int


@dataclass
class WorkItem:
    request: Request
    arrived_during_suppression: bool = False
    stage: str = "quota"
    decision: str = "pending"
    final_disposition: str = "pending"
    token_reason: str = "not_evaluated"
    last_shortfall: str = "none"
    quota_entered_ms: float = 0.0
    admitted_ms: float | None = None
    ready_entered_ms: float | None = None
    blocked_entered_ms: float | None = None
    dispatch_ms: float | None = None
    service_end_ms: float | None = None
    rejected_ms: float | None = None
    token_wait_ms: float = 0.0
    device_wait_ms: float = 0.0
    device_blocked_ms: float = 0.0
    blocking_reason: str | None = None
    blocking_evidence: dict | None = None
    wfq_evidence: dict | None = None
    vfinish_before: float | None = None
    vfinish_after: float | None = None
    reject_reason: str | None = None
    reject_detail: str | None = None
    dispatch_sequence: int | None = None
    token_wait_attempts: int = 0
    shortfall_history: list[str] = field(default_factory=list)


@dataclass
class TenantState:
    cfg: TenantConfig
    order: int
    iops_tokens: float
    bandwidth_tokens: float
    last_refill_ms: float = 0.0
    vfinish: float = 0.0
    suppressed: bool = False
    overlimit_streak: int = 0
    low_usage_streak: int = 0
    quota_queue: Deque[WorkItem] = field(default_factory=deque)
    ready_queue: Deque[WorkItem] = field(default_factory=deque)
    blocked_queue: Deque[WorkItem] = field(default_factory=deque)
    suppression_count: int = 0
    recovery_count: int = 0
    overlimit_windows: int = 0
    last_dispatch_ms: float | None = None
    tokens_consumed_iops: float = 0.0
    tokens_consumed_bandwidth_bytes: float = 0.0
    received: int = 0
    immediate: int = 0
    quota_queued: int = 0
    granted_after_wait: int = 0
    rejected: int = 0
    dispatched: int = 0
    blocks_dispatched: int = 0
    bytes_dispatched: float = 0.0
    device_blocked_count: int = 0

    @property
    def iops_capacity(self) -> float:
        return self.cfg.iops_limit * self.cfg.burst_window_ms / 1000.0

    @property
    def bandwidth_capacity_bytes(self) -> float:
        return (
            self.cfg.bandwidth_limit_mbps
            * 1_000_000.0
            / 8.0
            * self.cfg.burst_window_ms
            / 1000.0
        )
