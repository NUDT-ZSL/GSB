from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class GpuDevice:
    gpu_id: str
    model: str
    memory_mb: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class JobProfile:
    job_id: str
    batch_id: str
    arrival_time: float
    priority: int
    cpu_cores: float
    memory_mb: float
    storage_mb: float
    duration_seconds: float
    max_retries: int
    failure_count: int
    gpu_count: int = 0
    gpu_models: list[str] = field(default_factory=list)
    gpu_memory_mb: float = 0.0
    name: str | None = None
    molecule_file: str | None = None
    label_file: str | None = None
    experiment_batch: str | None = None
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def gpu_memory_total_mb(self) -> float:
        return self.gpu_count * self.gpu_memory_mb

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["gpu_memory_total_mb"] = self.gpu_memory_total_mb
        return data


@dataclass
class NodeProfile:
    node_id: str
    cpu_cores: float
    memory_mb: float
    storage_mb: float
    gpu_devices: list[GpuDevice] = field(default_factory=list)
    name: str | None = None
    tags: list[str] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def gpu_count(self) -> int:
        return len(self.gpu_devices)

    @property
    def gpu_memory_mb(self) -> float:
        return sum(device.memory_mb for device in self.gpu_devices)

    def to_dict(self) -> dict[str, Any]:
        return {
            "node_id": self.node_id,
            "name": self.name,
            "cpu_cores": self.cpu_cores,
            "memory_mb": self.memory_mb,
            "storage_mb": self.storage_mb,
            "gpu_count": self.gpu_count,
            "gpu_memory_mb": self.gpu_memory_mb,
            "gpu_devices": [device.to_dict() for device in self.gpu_devices],
            "tags": self.tags,
            "raw": self.raw,
        }


@dataclass
class EventSpec:
    seq: int
    time: float
    event_type: str
    job_id: str | None = None
    node_id: str | None = None
    priority: int | None = None
    duration_seconds: float | None = None
    end_time: float | None = None
    reason: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Assignment:
    assignment_id: str
    job_id: str
    batch_id: str
    attempt_no: int
    node_id: str
    start_time: float
    end_time: float
    duration_seconds: float
    priority: int
    cpu_cores: float
    memory_mb: float
    storage_mb: float
    gpu_count: int
    gpu_memory_mb: float
    gpu_ids: list[str] = field(default_factory=list)
    status: str = "scheduled"
    reason_code: str = "EARLIEST_FEASIBLE_BEST_FIT"
    reason_detail: dict[str, Any] = field(default_factory=dict)
    preempted_by: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class EventRecord:
    seq: int
    time: float
    event_type: str
    message: str
    job_id: str | None = None
    node_id: str | None = None
    state_before: str | None = None
    state_after: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class CapacityRejection:
    job_id: str
    node_id: str | None
    capacity_item: str
    requested: float
    capacity: float
    time: float
    reason_code: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
