from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .errors import ShardTooLargeError
from .scoring import ShardView


@dataclass
class CacheEntry:
    view: ShardView
    cache_key: str
    version: int
    length_bytes: int
    admitted_seq: int
    admitted_time_ms: int
    last_access_seq: int
    last_access_time_ms: int
    last_access_order: int
    origin: str

    @property
    def shard_id(self) -> str:
        return self.view.shard_id


class EdgeCache:
    def __init__(self, capacity_bytes: int):
        self.capacity_bytes = int(capacity_bytes)
        self.entries: dict[str, CacheEntry] = {}
        self.used_bytes = 0
        self.access_order_counter = 0

    def get(self, shard_id: str) -> CacheEntry | None:
        return self.entries.get(shard_id)

    def touch(self, entry: CacheEntry, seq: int, logical_time_ms: int) -> None:
        self.access_order_counter += 1
        entry.last_access_seq = int(seq)
        entry.last_access_time_ms = int(logical_time_ms)
        entry.last_access_order = self.access_order_counter

    def has_room(self, length_bytes: int) -> bool:
        return self.used_bytes + int(length_bytes) <= self.capacity_bytes

    def add(
        self,
        view: ShardView,
        seq: int,
        logical_time_ms: int,
        origin: str,
    ) -> CacheEntry:
        if view.length_bytes > self.capacity_bytes:
            raise ShardTooLargeError(
                f"Shard {view.shard_id} is {view.length_bytes} bytes, larger than capacity {self.capacity_bytes}"
            )
        if view.shard_id in self.entries:
            return self.entries[view.shard_id]
        self.access_order_counter += 1
        entry = CacheEntry(
            view=view,
            cache_key=view.cache_key,
            version=view.version,
            length_bytes=view.length_bytes,
            admitted_seq=int(seq),
            admitted_time_ms=int(logical_time_ms),
            last_access_seq=int(seq),
            last_access_time_ms=int(logical_time_ms),
            last_access_order=self.access_order_counter,
            origin=origin,
        )
        self.entries[view.shard_id] = entry
        self.used_bytes += view.length_bytes
        return entry

    def remove(self, shard_id: str) -> CacheEntry:
        entry = self.entries.pop(shard_id)
        self.used_bytes -= entry.length_bytes
        if self.used_bytes < 0:
            raise RuntimeError("Cache byte accounting became negative")
        return entry

    def choose_victim(
        self,
        score_by_shard: dict[str, dict[str, Any]],
    ) -> CacheEntry:
        if not self.entries:
            raise RuntimeError("Cannot choose eviction victim from empty cache")

        def sort_key(entry: CacheEntry) -> tuple[int, int, str]:
            score = score_by_shard.get(entry.shard_id)
            tier_rank = int(score["tier_rank"]) if score else 0
            return (tier_rank, entry.last_access_order, entry.shard_id)

        return min(self.entries.values(), key=sort_key)

    def budget(self) -> dict[str, int]:
        free_bytes = self.capacity_bytes - self.used_bytes
        return {
            "cache_capacity_bytes": self.capacity_bytes,
            "resident_bytes": self.used_bytes,
            "free_bytes": free_bytes,
            "resident_count": len(self.entries),
            "budget_identity_ok": int(self.capacity_bytes == self.used_bytes + free_bytes),
        }

    def assert_budget_consistency(self) -> None:
        if self.capacity_bytes != self.used_bytes + (self.capacity_bytes - self.used_bytes):
            raise RuntimeError("Cache capacity budget identity failed")
        if self.used_bytes != sum(entry.length_bytes for entry in self.entries.values()):
            raise RuntimeError("Resident byte sum does not match cache accounting")
