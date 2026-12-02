from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .canonical import byte_max, byte_sum


@dataclass
class Allocation:
    owner: str
    kind: str
    bytes: int
    shard_id: str | None = None
    batch_id: str | None = None
    released_at: int | None = None


@dataclass
class MemoryLedger:
    capacity_bytes: int
    old_version_bytes: int
    accounting_scope: str = "full_gpu"
    allocations: dict[str, Allocation] = field(default_factory=dict)
    used_bytes: int = 0
    peak_bytes: int = 0
    peak_time: int | None = None
    snapshots: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.accounting_scope == "full_gpu" and self.old_version_bytes > 0:
            self.allocations["old_version"] = Allocation(
                owner="old_version",
                kind="old_version",
                bytes=self.old_version_bytes,
            )
            self.used_bytes = self.old_version_bytes
            self.peak_bytes = self.used_bytes
            self.peak_time = 0

    @property
    def free_bytes(self) -> int:
        return self.capacity_bytes - self.used_bytes

    def can_reserve(self, amount: int) -> bool:
        return self.used_bytes + amount <= self.capacity_bytes

    def reserve(
        self,
        owner: str,
        amount: int,
        kind: str,
        time: int,
        shard_id: str | None = None,
        batch_id: str | None = None,
    ) -> bool:
        if amount < 0 or not self.can_reserve(amount):
            return False
        if owner in self.allocations and self.allocations[owner].released_at is None:
            raise ValueError(f"duplicate active allocation owner: {owner}")
        self.allocations[owner] = Allocation(
            owner=owner,
            kind=kind,
            bytes=amount,
            shard_id=shard_id,
            batch_id=batch_id,
        )
        self.used_bytes += amount
        if self.used_bytes > self.peak_bytes:
            self.peak_bytes = self.used_bytes
            self.peak_time = time
        return True

    def release(self, owner: str, time: int) -> int:
        allocation = self.allocations.get(owner)
        if allocation is None or allocation.released_at is not None:
            return 0
        allocation.released_at = time
        self.used_bytes -= allocation.bytes
        return allocation.bytes

    def release_amount(self, owner: str, amount: int, time: int) -> int:
        allocation = self.allocations.get(owner)
        if allocation is None or allocation.released_at is not None or amount <= 0:
            return 0
        released = min(amount, allocation.bytes)
        allocation.bytes -= released
        self.used_bytes -= released
        if allocation.bytes == 0:
            allocation.released_at = time
        return released

    def active_shard_ids(self) -> list[str]:
        return sorted(
            allocation.shard_id
            for allocation in self.allocations.values()
            if allocation.kind == "shadow_shard" and allocation.released_at is None and allocation.shard_id
        )

    def active_workspace_bytes(self) -> int:
        return byte_sum(
            allocation.bytes
            for allocation in self.allocations.values()
            if allocation.kind == "inference_workspace" and allocation.released_at is None
        )

    def parameter_used_bytes(self) -> int:
        return byte_sum(
            allocation.bytes
            for allocation in self.allocations.values()
            if allocation.kind in ("old_version", "shadow_shard") and allocation.released_at is None
        )

    def snapshot(self, time: int, pointer_version_id: str, extra_events: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        active_objects = [
            allocation
            for allocation in sorted(self.allocations.values(), key=lambda item: item.owner)
            if allocation.released_at is None
        ]
        active = [
            {
                "owner": allocation.owner,
                "kind": allocation.kind,
                "bytes": allocation.bytes,
                "shard_id": allocation.shard_id,
                "batch_id": allocation.batch_id,
            }
            for allocation in active_objects
        ]
        shard_ids = [
            allocation.shard_id
            for allocation in active_objects
            if allocation.kind == "shadow_shard" and allocation.shard_id
        ]
        workspace_bytes = self.active_workspace_bytes()
        snapshot = {
            "time": time,
            "pointer_version_id": pointer_version_id,
            "accounting_scope": self.accounting_scope,
            "resident_shard_ids": sorted(shard_ids),
            "active_allocations": active,
            "old_version_bytes": self.old_version_bytes if self.accounting_scope == "full_gpu" else 0,
            "shadow_bytes": byte_sum(
                allocation.bytes
                for allocation in active_objects
                if allocation.kind == "shadow_shard"
            ),
            "inference_workspace_bytes": workspace_bytes,
            "used_bytes": self.used_bytes,
            "parameter_bytes": self.parameter_used_bytes(),
            "capacity_bytes": self.capacity_bytes,
            "free_bytes": self.free_bytes,
            "peak_bytes": self.peak_bytes,
            "peak_time": self.peak_time,
            "events": list(extra_events or []),
        }
        self.snapshots.append(snapshot)
        return snapshot

    def recompute_peak_from_snapshots(self) -> int:
        return byte_max((item["used_bytes"] for item in self.snapshots), default=0)
