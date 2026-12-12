from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

from .contract import QueryRequest


@dataclass
class RetentionAccountant:
    requests: dict[str, QueryRequest]
    global_overcommit_factor: float = 1.05
    compact_target_factor: float | None = None
    _shard_bytes: dict[tuple[str, int], int] = field(default_factory=dict)
    _active_requests: set[str] = field(default_factory=set)
    peak_global_bytes: int = 0
    peak_by_request: dict[str, int] = field(default_factory=dict)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    def __post_init__(self) -> None:
        self.caps = {request.request_id: int(request.memory_limit_bytes) for request in self.requests.values()}
        self.cap_sum = sum(self.caps.values())
        self.global_limit = int(self.cap_sum * self.global_overcommit_factor)
        if self.compact_target_factor is not None:
            self.compact_budget = int(self.cap_sum * self.compact_target_factor)
        else:
            self.compact_budget = None

    def register(self, request_id: str) -> None:
        with self._lock:
            self._active_requests.add(request_id)

    def update_cap(self, request_id: str, cap_bytes: int) -> None:
        with self._lock:
            self.caps[request_id] = max(1, int(cap_bytes))
            self.cap_sum = sum(self.caps.values())
            self.global_limit = int(self.cap_sum * self.global_overcommit_factor)
            if self.compact_target_factor is not None:
                self.compact_budget = int(self.cap_sum * self.compact_target_factor)

    def retain(self, request_id: str, shard_index: int, byte_count: int) -> None:
        key = (request_id, shard_index)
        with self._lock:
            self._shard_bytes[key] = int(byte_count)
            total = self.request_bytes(request_id)
            self.peak_by_request[request_id] = max(self.peak_by_request.get(request_id, 0), total)
            self.peak_global_bytes = max(self.peak_global_bytes, self.global_bytes())

    def release_shard(self, request_id: str, shard_index: int) -> int:
        with self._lock:
            return self._shard_bytes.pop((request_id, shard_index), 0)

    def release_request(self, request_id: str) -> tuple[int, int]:
        with self._lock:
            keys = [key for key in self._shard_bytes if key[0] == request_id]
            bytes_released = sum(self._shard_bytes.pop(key) for key in keys)
            shards_released = len(keys)
            self._active_requests.discard(request_id)
            return bytes_released, shards_released

    def request_bytes(self, request_id: str) -> int:
        return sum(size for (rid, _), size in self._shard_bytes.items() if rid == request_id)

    def request_shard_count(self, request_id: str) -> int:
        return sum(1 for rid, _ in self._shard_bytes if rid == request_id)

    def global_bytes(self) -> int:
        return sum(self._shard_bytes.values())

    def active_request_count(self) -> int:
        with self._lock:
            return len(self._active_requests)

    def retained_shards_by_request(self) -> dict[str, int]:
        result: dict[str, int] = {}
        for request_id, shard_index in self._shard_bytes:
            result[request_id] = result.get(request_id, 0) + 1
        return result

    def eviction_order(self, request_id: str) -> list[int]:
        items = [(shard_index, size) for (rid, shard_index), size in self._shard_bytes.items() if rid == request_id]
        items.sort(key=lambda item: (item[1], item[0]), reverse=True)
        return [shard_index for shard_index, _ in items]

    def occupancy_row(self, logical_time: int, event_id: str = "") -> dict[str, Any]:
        with self._lock:
            per_request_bytes = {rid: self.request_bytes(rid) for rid in self.caps}
            per_request_shards = {rid: self.request_shard_count(rid) for rid in self.caps}
            return {
                "logical_time": logical_time,
                "event_id": event_id,
                "global_retained_bytes": self.global_bytes(),
                "global_retained_shards": len(self._shard_bytes),
                "declared_cap_sum_bytes": self.cap_sum,
                "overcommit_limit_bytes": self.global_limit,
                "compact_budget_bytes": self.compact_budget,
                "ratio_to_cap_sum": round(self.global_bytes() / max(1, self.cap_sum), 6),
                "active_request_count": len(self._active_requests),
                "peak_global_bytes": self.peak_global_bytes,
                "per_request_retained_bytes": per_request_bytes,
                "per_request_retained_shards": per_request_shards,
            }
