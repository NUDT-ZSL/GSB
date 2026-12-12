from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class Replica:
    replica_id: str
    resource_pool: str = "default"
    vram_budget_mb: float = 0.0
    max_concurrency: int = 1


@dataclass(slots=True)
class Artifact:
    artifact_id: str
    version: str
    size_bytes: int = 0
    vram_mb: float = 0.0
    load_p50_ms: float = 0.0
    load_p95_ms: float = 0.0
    expected_shards: int = 0
    available_shards: int = 0
    checksum_expected: str = ""
    checksum_actual: str = ""
    serviceable: bool = True
    reason_code: str = ""
    reason_detail: str = ""
    initial: bool = False
    rank: int = 0
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ParseRequest:
    request_id: str
    segment_id: str
    terminal_id: str
    size_bytes: int
    arrival_s: float
    deadline_s: float
    deadline_at_s: float
    source_index: int = 0
    conclusion: str = ""
    old_conclusion: str = ""
    new_conclusion: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ReplicaEvent:
    replica_id: str
    event_type: str
    time_s: float
    start_s: float | None = None
    end_s: float | None = None
    old_artifact_id: str = ""
    new_artifact_id: str = ""
    artifact_id: str = ""
    status: str = ""
    reason: str = ""
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ServiceLane:
    lane_id: str
    replica: Replica
    artifact: Artifact
    start_s: float
    end_s: float
    swap_id: str = ""
    materialized_at_s: float | None = None
    first_request_at_s: float | None = None
    first_request_id: str = ""
    next_slots: list[float] = field(default_factory=list)

    @property
    def footprint_mb(self) -> float:
        return max(0.0, self.artifact.vram_mb)


@dataclass(slots=True)
class SwapRecord:
    swap_id: str
    replica_id: str
    old_artifact_id: str
    new_artifact_id: str
    start_s: float
    end_s: float
    declared_status: str = ""
    declared_reason: str = ""
    serviceable: bool = True
    reason_code: str = ""
    reason_detail: str = ""
    lane_id: str = ""
    first_request_at_s: float | None = None
    first_request_id: str = ""
    requests_during_window: int = 0
    requests_after_activation: int = 0
    retry_recovered: bool = False


@dataclass(slots=True)
class NormalizedInputs:
    replicas: list[Replica]
    artifacts: list[Artifact]
    requests: list[ParseRequest]
    events: list[ReplicaEvent]
    warnings: list[str] = field(default_factory=list)
    duplicate_request_ids: int = 0
    source_files: list[str] = field(default_factory=list)
