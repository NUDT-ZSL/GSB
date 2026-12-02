from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Shard:
    shard_id: str
    size_bytes: int
    dependencies: tuple[str, ...]
    tensor: str
    version_id: str


@dataclass(frozen=True)
class BatchRequest:
    batch_id: str
    arrival_time: int
    max_latency_ticks: int
    photo_count: int
    workspace_bytes: int


@dataclass(frozen=True)
class ReleaseEvent:
    time: int
    bytes: int
    reason: str


@dataclass(frozen=True)
class MemoryLease:
    capacity_bytes: int
    old_version_bytes: int
    old_version_id: str
    load_bytes_per_tick: int
    inference_photos_per_tick: int
    workspace_bytes_per_photo: int
    accounting_scope: str
    preexisting_transient_bytes: int
    release_events: tuple[ReleaseEvent, ...]


@dataclass(frozen=True)
class CaseInput:
    seed: int | None
    schema: str
    lease: MemoryLease
    shards: tuple[Shard, ...]
    requests: tuple[BatchRequest, ...]
    injection: dict[str, Any] = field(default_factory=dict)
    raw: dict[str, Any] = field(default_factory=dict, compare=False)

    @property
    def new_version_id(self) -> str:
        return self.shards[0].version_id if self.shards else "wildlife-v2-new"

    def shard_map(self) -> dict[str, Shard]:
        return {shard.shard_id: shard for shard in self.shards}
