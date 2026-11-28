"""Immutable domain records used by the kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Mapping

from .util import tensor_bytes


@dataclass(frozen=True)
class Request:
    request_id: str
    service_ids: tuple[str, ...]
    deadline_ms: float
    arrival_ms: float = 0.0


@dataclass(frozen=True)
class Service:
    service_id: str
    request_id: str
    display_name: str
    rack_affinity: str | None = None


@dataclass(frozen=True)
class Shard:
    shard_id: str
    service_id: str
    predecessors: tuple[str, ...]
    param_bytes: int
    compute: float
    input_shape: tuple[int, ...]
    output_shape: tuple[int, ...]
    dtype_bytes: int
    compatible_device_types: tuple[str, ...]

    @property
    def output_tensor_bytes(self) -> int:
        return tensor_bytes(self.output_shape, self.dtype_bytes)

    @property
    def input_tensor_bytes(self) -> int:
        return tensor_bytes(self.input_shape, self.dtype_bytes)


@dataclass(frozen=True)
class Project:
    project_id: str
    requests: tuple[Request, ...]
    services: tuple[Service, ...]
    shards: tuple[Shard, ...]
    requests_by_id: Mapping[str, Request] = field(default_factory=dict)
    services_by_id: Mapping[str, Service] = field(default_factory=dict)
    shards_by_id: Mapping[str, Shard] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.requests_by_id:
            object.__setattr__(
                self, "requests_by_id", MappingProxyType({r.request_id: r for r in self.requests})
            )
        if not self.services_by_id:
            object.__setattr__(
                self, "services_by_id", MappingProxyType({s.service_id: s for s in self.services})
            )
        if not self.shards_by_id:
            object.__setattr__(
                self, "shards_by_id", MappingProxyType({s.shard_id: s for s in self.shards})
            )


@dataclass(frozen=True)
class Rack:
    rack_id: str
    inter_rack_bandwidth_bytes_per_second: int


@dataclass(frozen=True)
class Device:
    device_id: str
    rack_id: str
    device_type: str
    memory_bytes: int
    compute_weight: float
    compute_capacity: float | None
    bandwidth_bytes_per_second: int
    active: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class DeviceLedger:
    racks: tuple[Rack, ...]
    devices: tuple[Device, ...]
    racks_by_id: Mapping[str, Rack] = field(default_factory=dict)
    devices_by_id: Mapping[str, Device] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.racks_by_id:
            object.__setattr__(
                self, "racks_by_id", MappingProxyType({r.rack_id: r for r in self.racks})
            )
        if not self.devices_by_id:
            object.__setattr__(
                self, "devices_by_id", MappingProxyType({d.device_id: d for d in self.devices})
            )


@dataclass(frozen=True)
class GraphEdge:
    edge_id: str
    source_shard: str
    target_shard: str
    service_id: str
    request_id: str
    tensor_shape: tuple[int, ...]
    dtype_bytes: int
    tensor_bytes: int


@dataclass
class PlacementResult:
    project_id: str
    placement: dict[str, str]
    shard_rationales: dict[str, dict[str, Any]]
    device_usage: dict[str, dict[str, Any]]
    method: str
    fallback_used: bool
    fallback_order: list[str]
    candidate_counts: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_id": self.project_id,
            "method": self.method,
            "fallback_used": self.fallback_used,
            "fallback_order": list(self.fallback_order),
            "placement": dict(self.placement),
            "shard_count": len(self.placement),
            "device_usage": self.device_usage,
            "shard_rationales": self.shard_rationales,
            "candidate_counts": dict(self.candidate_counts),
        }
