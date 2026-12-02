"""缓存内核：命中判定、LRU 容量驱逐、TTL 到期驱逐、版本失效。

顺序约束（业务要求 3）：对每个请求先做纯读的命中/未命中判定，之后才执行
任何驱逐动作（TTL 清扫、容量 LRU）。命中判定本身不删除任何条目。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any, Protocol

from . import spec


class EntryStore(Protocol):
    def upsert_entry(self, row: dict[str, Any]) -> None: ...

    def delete_entry(self, cache_key: str) -> None: ...


@dataclass
class CacheEntry:
    cache_key: str
    region_code: str
    model_version: str
    level: int
    score: float
    feature_version: str
    entry_seq: int
    created_at: float
    last_access_at: float
    expires_at: float
    last_access_clock: int
    last_hit_at: float | None = None
    hit_count: int = 0
    first_request_id: str = ""
    first_terminal_id: str = ""
    first_seen_at: float = 0.0

    def to_row(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_row(cls, row: dict[str, Any]) -> "CacheEntry":
        return cls(**{field: row[field] for field in cls.__dataclass_fields__})

    def is_expired(self, now: float) -> bool:
        return now >= self.expires_at


class CacheKernel:
    """单进程缓存内核；可选注入 SQLite 存储做写穿持久化。"""

    def __init__(self, capacity: int, ttl_seconds: float, store: EntryStore | None = None):
        self.capacity = int(capacity)
        self.ttl_seconds = float(ttl_seconds)
        self.store = store
        self._entries: dict[str, CacheEntry] = {}
        self._clock = 0
        self._entry_seq = 0
        self._eviction_seq = 0
        self._invalidation_seq = 0

    # ---- 基础状态 -------------------------------------------------------

    def __len__(self) -> int:
        return len(self._entries)

    def resident_keys(self) -> list[str]:
        return list(self._entries.keys())

    def snapshot(self) -> list[CacheEntry]:
        return list(self._entries.values())

    def get_fresh(self, cache_key: str, now: float) -> CacheEntry | None:
        """纯读判定：存在且未过期才返回条目；不触碰 LRU 顺序、不删除。"""
        entry = self._entries.get(cache_key)
        if entry is None:
            return None
        if entry.is_expired(now):
            return None
        return entry

    def touch(self, cache_key: str, now: float, request_id: str, terminal_id: str) -> CacheEntry:
        """命中后更新 LRU 最近使用位置与命中统计。"""
        entry = self._entries[cache_key]
        self._clock += 1
        entry.last_access_clock = self._clock
        entry.last_access_at = float(now)
        entry.last_hit_at = float(now)
        entry.hit_count += 1
        if not entry.first_request_id:
            entry.first_request_id = request_id
            entry.first_terminal_id = terminal_id
        if self.store is not None:
            self.store.upsert_entry(entry.to_row())
        return entry

    # ---- 驱逐 -----------------------------------------------------------

    def _next_eviction_seq(self) -> int:
        self._eviction_seq += 1
        return self._eviction_seq

    def _removal_record(
        self,
        entry: CacheEntry,
        reason: str,
        now: float,
        trigger_request_id: str,
        eviction_seq: int | None,
    ) -> dict[str, Any]:
        return {
            "eviction_seq": eviction_seq,
            "timestamp": float(now),
            "time_iso": spec.time_iso(now),
            "reason": reason,
            "cache_key": entry.cache_key,
            "key_hash": spec.key_hash(entry.cache_key),
            "region_code": entry.region_code,
            "model_version": entry.model_version,
            "entry_seq": entry.entry_seq,
            "created_at": entry.created_at,
            "created_at_iso": spec.time_iso(entry.created_at),
            "last_access_at": entry.last_access_at,
            "last_access_iso": spec.time_iso(entry.last_access_at),
            "hit_count": entry.hit_count,
            "expires_at": entry.expires_at,
            "cache_size_before": len(self._entries),
            "cache_capacity": self.capacity,
            "trigger_request_id": trigger_request_id,
        }

    def _remove(self, cache_key: str) -> CacheEntry:
        entry = self._entries.pop(cache_key)
        if self.store is not None:
            self.store.delete_entry(cache_key)
        return entry

    def evict_expired(self, now: float, trigger_request_id: str = "") -> list[dict[str, Any]]:
        """TTL 到期清扫：移除所有 now >= expires_at 的条目，按键名稳定顺序输出。"""
        records: list[dict[str, Any]] = []
        expired_keys = sorted(
            (key for key, entry in self._entries.items() if entry.is_expired(now)),
            key=lambda key: self._entries[key].entry_seq,
        )
        for key in expired_keys:
            entry = self._remove(key)
            seq = self._next_eviction_seq()
            records.append(self._removal_record(
                entry, spec.REASON_TTL, now, trigger_request_id, seq))
        return records

    def _lru_victim(self) -> CacheEntry:
        return min(
            self._entries.values(),
            key=lambda entry: (entry.last_access_clock, entry.entry_seq),
        )

    def insert(
        self,
        cache_key: str,
        region_code: str,
        model_version: str,
        level: int,
        score: float,
        feature_version: str,
        now: float,
        first_request_id: str,
        first_terminal_id: str,
        first_seen_at: float,
        trigger_request_id: str = "",
    ) -> tuple[CacheEntry, list[dict[str, Any]]]:
        """未命中后写入新条目，并在超容量时按 LRU 逐出。"""
        if cache_key in self._entries:
            raise KeyError(f"键已存在，不应重复插入: {cache_key}")
        self._entry_seq += 1
        self._clock += 1
        entry = CacheEntry(
            cache_key=cache_key,
            region_code=region_code,
            model_version=model_version,
            level=int(level),
            score=float(score),
            feature_version=feature_version,
            entry_seq=self._entry_seq,
            created_at=float(now),
            last_access_at=float(now),
            expires_at=float(now) + self.ttl_seconds,
            last_access_clock=self._clock,
            last_hit_at=None,
            hit_count=0,
            first_request_id=first_request_id,
            first_terminal_id=first_terminal_id,
            first_seen_at=float(first_seen_at),
        )
        self._entries[cache_key] = entry
        if self.store is not None:
            self.store.upsert_entry(entry.to_row())

        evictions: list[dict[str, Any]] = []
        while len(self._entries) > self.capacity:
            victim = self._lru_victim()
            removed = self._remove(victim.cache_key)
            seq = self._next_eviction_seq()
            evictions.append(self._removal_record(
                removed, spec.REASON_CAPACITY, now, trigger_request_id, seq))
        return entry, evictions

    def invalidate_region(
        self,
        region_code: str,
        replacement_version: str,
        event: dict[str, Any],
    ) -> list[dict[str, Any]]:
        """版本事件到达：失效该区域所有不属于新版本的旧版本条目。"""
        records: list[dict[str, Any]] = []
        stale_keys = sorted(
            (key for key, entry in self._entries.items()
             if entry.region_code == region_code and entry.model_version != replacement_version),
            key=lambda key: self._entries[key].entry_seq,
        )
        for key in stale_keys:
            entry = self._remove(key)
            self._invalidation_seq += 1
            records.append({
                "invalidation_seq": self._invalidation_seq,
                "event_id": event["event_id"],
                "timestamp": float(event["timestamp"]),
                "time_iso": event.get("time_iso", spec.time_iso(event["timestamp"])),
                "event_type": event["event_type"],
                "region_code": region_code,
                "cache_key": entry.cache_key,
                "key_hash": spec.key_hash(entry.cache_key),
                "removed_model_version": entry.model_version,
                "replacement_model_version": replacement_version,
                "entry_seq": entry.entry_seq,
                "cached_level": entry.level,
                "cached_score": entry.score,
                "created_at": entry.created_at,
                "created_at_iso": spec.time_iso(entry.created_at),
                "last_access_at": entry.last_access_at,
                "last_access_iso": spec.time_iso(entry.last_access_at),
                "last_hit_at": entry.last_hit_at,
                "hit_count": entry.hit_count,
                "cache_size_after": len(self._entries),
            })
        return records

    # ---- 持久化恢复 -----------------------------------------------------

    def restore(self, rows: list[dict[str, Any]]) -> int:
        """从 SQLite 行恢复条目与 LRU 次序；调用方须先校验事件序列指纹。"""
        for row in rows:
            entry = CacheEntry.from_row(row)
            self._entries[entry.cache_key] = entry
            self._entry_seq = max(self._entry_seq, entry.entry_seq)
            self._clock = max(self._clock, entry.last_access_clock)
        return len(rows)
