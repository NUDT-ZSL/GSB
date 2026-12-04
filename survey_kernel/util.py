from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any, Iterable


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def stable_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def json_loads(value: str | None, default: Any = None) -> Any:
    if value is None:
        return default
    return json.loads(value)


@dataclass(frozen=True)
class PartitionKey:
    table: str
    community: int
    time_start: str
    time_end: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "table": self.table,
            "community": self.community,
            "time_start": self.time_start,
            "time_end": self.time_end,
        }


@dataclass
class RunAccumulator:
    """Mutable counters kept while one CLI invocation is executing."""

    community_stats: dict[int, dict[str, int]] = field(default_factory=dict)
    query_results: list[dict[str, Any]] = field(default_factory=list)
    invalidated_entries: list[dict[str, Any]] = field(default_factory=list)
    evictions: list[dict[str, Any]] = field(default_factory=list)
    writes: list[dict[str, Any]] = field(default_factory=list)

    def touch_community(self, community: int) -> dict[str, int]:
        stats = self.community_stats.setdefault(
            community,
            {"hits": 0, "fallbacks": 0, "misses": 0, "invalidated_entries": 0},
        )
        return stats

    def add_communities(self, communities: Iterable[int], field: str, amount: int = 1) -> None:
        for community in sorted(set(communities)):
            self.touch_community(community)[field] += amount
