from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .util import canonical_json


GROUP_KEY_ALIASES = {
    "community": "community",
    "communityid": "community",
    "communityno": "community",
    "commid": "community",
    "agegroup": "age_group",
    "ageband": "age_group",
    "agerange": "age_group",
    "agebucket": "age_group",
    "submitbatch": "submit_batch",
    "submissionbatch": "submit_batch",
    "batchid": "submit_batch",
    "batch": "submit_batch",
}


def token(value: str) -> str:
    return "".join(ch for ch in str(value).strip().lower() if ch.isalnum())


def canonical_group_key(value: str) -> str:
    normalized = token(value)
    return GROUP_KEY_ALIASES.get(normalized, str(value).strip())


@dataclass(frozen=True)
class PartitionPredicate:
    communities: tuple[int, ...]
    time_start: str
    time_end: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "community_ids": list(self.communities),
            "time_range": {
                "start": self.time_start,
                "end": self.time_end,
            },
        }

    def canonical(self) -> str:
        return canonical_json(self.as_dict())

    def covers(self, other: "PartitionPredicate") -> bool:
        return (
            set(other.communities).issubset(set(self.communities))
            and self.time_start <= other.time_start
            and self.time_end >= other.time_end
        )

    def intersects_partition(self, community: int, time_start: str, time_end: str) -> bool:
        return (
            community in self.communities
            and max(time_start, self.time_start) < min(time_end, self.time_end)
        )


@dataclass(frozen=True)
class AggregateSpec:
    function: str
    column: str
    alias: str

    def as_dict(self) -> dict[str, str]:
        return {
            "function": self.function,
            "column": self.column,
            "alias": self.alias,
        }


@dataclass(frozen=True)
class ScanNode:
    path: str
    table: str
    predicate: PartitionPredicate
    output_columns: tuple[str, ...] = ()

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_path": self.path,
            "table": self.table,
            "partition_predicate": self.predicate.as_dict(),
            "output_columns": list(self.output_columns),
        }


@dataclass(frozen=True)
class AggregateNode:
    path: str
    scan_path: str
    table: str
    predicate: PartitionPredicate
    aggregate_keys: tuple[str, ...]
    canonical_aggregate_keys: tuple[str, ...]
    aggregates: tuple[AggregateSpec, ...]
    output_columns: tuple[str, ...]
    materializable: bool = True

    def as_dict(self) -> dict[str, Any]:
        return {
            "node_path": self.path,
            "scan_node_path": self.scan_path,
            "table": self.table,
            "partition_predicate": self.predicate.as_dict(),
            "aggregate_keys": list(self.aggregate_keys),
            "canonical_aggregate_keys": list(self.canonical_aggregate_keys),
            "aggregates": [item.as_dict() for item in self.aggregates],
            "output_columns": list(self.output_columns),
            "materializable": self.materializable,
        }


@dataclass(frozen=True)
class PlanInfo:
    source_path: str
    declared_tables: tuple[str, ...]
    scans: tuple[ScanNode, ...]
    aggregates: tuple[AggregateNode, ...]
    raw: Mapping[str, Any] = field(repr=False, compare=False)

    def as_dict(self) -> dict[str, Any]:
        return {
            "source_path": self.source_path,
            "declared_tables": list(self.declared_tables),
            "scan_nodes": [node.as_dict() for node in self.scans],
            "aggregate_nodes": [node.as_dict() for node in self.aggregates],
        }
