from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

import numpy as np

from .errors import StateConflictError
from .generator import (
    BatchEvent,
    event_public_view,
    generate_batch_records,
)
from .model import AggregateNode, PlanInfo, PartitionPredicate
from .planner import fingerprint_for_aggregate
from .storage import Storage
from .util import RunAccumulator, canonical_json, json_loads, stable_hash


VERSION_MISMATCH = "VERSION_MISMATCH"
VERSION_MISMATCH_LABEL = "版本不一致"
PREDICATE_NOT_COVERED = "PREDICATE_NOT_COVERED"
PREDICATE_NOT_COVERED_LABEL = "谓词不覆盖"


@dataclass(frozen=True)
class CacheKeyMaterial:
    cache_key: str
    query_fingerprint: str
    table_version_vector: tuple[dict[str, Any], ...]
    dependencies: tuple[dict[str, Any], ...]


@dataclass
class QueryOutcome:
    node: AggregateNode
    status: str
    cache_key: str
    rows: list[dict[str, Any]]
    fallback_reason: str | None
    stale_cache_key: str | None
    comparison_mismatches: list[dict[str, Any]]


class Kernel:
    def __init__(
        self,
        storage: Storage,
        plan: PlanInfo,
        seed: int,
        cache_capacity: int,
        generator_table: str = "survey",
    ) -> None:
        self.storage = storage
        self.plan = plan
        self.seed = int(seed)
        self.cache_capacity = max(0, int(cache_capacity))
        self.generator_table = generator_table
        self.evictions: list[dict[str, Any]] = []
        self._initialize_meta()

    def _initialize_meta(self) -> None:
        stored_seed = self.storage.get_meta("seed")
        if stored_seed is None:
            self.storage.set_meta("seed", self.seed)
        elif int(stored_seed) != self.seed:
            raise StateConflictError(
                "database was initialized with a different deterministic seed",
                {"database": str(self.storage.path), "stored_seed": int(stored_seed), "requested_seed": self.seed},
            )
        self.storage.set_meta("cache_capacity", self.cache_capacity)
        self.storage.set_meta("plan_fingerprint", stable_hash(self.plan.raw))

    def current_partition_versions(
        self, table_name: str, predicate: PartitionPredicate
    ) -> list[dict[str, Any]]:
        rows = self.storage.partitions_for_predicate(
            table_name,
            predicate.communities,
            predicate.time_start,
            predicate.time_end,
        )
        return [
            {
                "table": table_name,
                "community": int(row["community"]),
                "time_start": str(row["time_start"]),
                "time_end": str(row["time_end"]),
                "version": int(row["version"]),
            }
            for row in rows
        ]

    def cache_key_material(self, node: AggregateNode) -> CacheKeyMaterial:
        vector = self.current_partition_versions(node.table, node.predicate)
        key_payload = {
            "table_version_vector": vector,
            "partition_predicate": node.predicate.as_dict(),
            "aggregate_keys": list(node.aggregate_keys),
        }
        cache_key = stable_hash(key_payload)
        return CacheKeyMaterial(
            cache_key=cache_key,
            query_fingerprint=fingerprint_for_aggregate(node),
            table_version_vector=tuple(vector),
            dependencies=tuple(vector),
        )

    def execute_fresh(self, node: AggregateNode) -> list[dict[str, Any]]:
        rows = self.storage.rows_for_predicate(
            node.table,
            node.predicate.communities,
            node.predicate.time_start,
            node.predicate.time_end,
        )
        grouped: dict[tuple[Any, ...], list[dict[str, Any]]] = {}
        for row in rows:
            group_values = tuple(
                _record_group_value(row, key) for key in node.canonical_aggregate_keys
            )
            grouped.setdefault(group_values, []).append(
                {
                    "score": float(row["score"]),
                    "raw": row,
                }
            )

        result: list[dict[str, Any]] = []
        for group_values, group_rows in grouped.items():
            values: dict[str, Any] = {}
            for aggregate in node.aggregates:
                if aggregate.function == "count":
                    if aggregate.column == "*":
                        values[aggregate.alias] = len(group_rows)
                    else:
                        values[aggregate.alias] = sum(
                            1
                            for item in group_rows
                            if item["raw"].get(aggregate.column) is not None
                        )
                    continue
                numbers = np.asarray(
                    [item["score"] for item in group_rows],
                    dtype=np.float64,
                )
                if numbers.size == 0:
                    values[aggregate.alias] = None
                elif aggregate.function == "mean":
                    values[aggregate.alias] = float(np.mean(numbers))
                elif aggregate.function == "sum":
                    values[aggregate.alias] = float(np.sum(numbers))
                elif aggregate.function == "min":
                    values[aggregate.alias] = float(np.min(numbers))
                elif aggregate.function == "max":
                    values[aggregate.alias] = float(np.max(numbers))
                else:
                    raise AssertionError(f"unhandled aggregate function {aggregate.function}")
            result.append(
                {
                    "group_key": {
                        key: _json_value(value)
                        for key, value in zip(node.canonical_aggregate_keys, group_values)
                    },
                    "values": {key: _json_value(value) for key, value in values.items()},
                }
            )
        result.sort(key=lambda item: _group_sort_key(item["group_key"]))
        return result

    def execute_round(
        self,
        round_index: int,
        batch_id: str | None,
        accumulator: RunAccumulator,
        mismatches: list[dict[str, Any]],
    ) -> dict[str, Any]:
        outcomes: list[QueryOutcome] = []
        for node in sorted(
            [item for item in self.plan.aggregates if item.materializable],
            key=lambda item: item.path,
        ):
            outcome = self._resolve_query(node, batch_id, mismatches)
            outcomes.append(outcome)
            for community in node.predicate.communities:
                stats = accumulator.touch_community(community)
                if outcome.status == "hit":
                    stats["hits"] += 1
                elif outcome.status == "fallback":
                    stats["fallbacks"] += 1
                elif outcome.status == "miss":
                    stats["misses"] += 1

        query_results = []
        for outcome in outcomes:
            record = {
                "node_path": outcome.node.path,
                "cache_key": outcome.cache_key,
                "status": outcome.status,
                "fallback_reason": outcome.fallback_reason,
                "fallback_reason_label": (
                    {VERSION_MISMATCH: VERSION_MISMATCH_LABEL, PREDICATE_NOT_COVERED: PREDICATE_NOT_COVERED_LABEL}.get(
                        outcome.fallback_reason
                    )
                    if outcome.fallback_reason
                    else None
                ),
                "stale_cache_key": outcome.stale_cache_key,
                "partition_predicate": outcome.node.predicate.as_dict(),
                "aggregate_keys": list(outcome.node.aggregate_keys),
                "result": outcome.rows,
                "mismatch_count": len(outcome.comparison_mismatches),
            }
            query_results.append(record)
            accumulator.query_results.append(record)

        counts = {
            status: sum(1 for item in outcomes if item.status == status)
            for status in ("hit", "fallback", "miss")
        }
        comparisons = sum(1 for item in outcomes if item.status == "hit")
        return {
            "round": round_index,
            "batch_id": batch_id,
            "queries": query_results,
            "summary": {
                **counts,
                "queries": len(outcomes),
                "cache_hit_comparisons": comparisons,
            },
        }

    def _resolve_query(
        self,
        node: AggregateNode,
        batch_id: str | None,
        mismatches: list[dict[str, Any]],
    ) -> QueryOutcome:
        material = self.cache_key_material(node)
        fresh_rows = self.execute_fresh(node)
        exact = self.storage.cache_entry(material.cache_key)
        fallback_reason: str | None = None
        stale_key: str | None = None

        if exact is not None and int(exact["active"]) == 1:
            validation = self._validate_entry(exact, node)
            if validation is None:
                self.storage.touch_cache_entry(
                    material.cache_key, self.storage.next_order("access_order")
                )
                cached_rows = json_loads(exact["result_json"], [])
                query_mismatches = _compare_results(
                    cached_rows,
                    fresh_rows,
                    material.cache_key,
                    node.path,
                )
                mismatches.extend(query_mismatches)
                return QueryOutcome(
                    node=node,
                    status="hit",
                    cache_key=material.cache_key,
                    rows=cached_rows,
                    fallback_reason=None,
                    stale_cache_key=None,
                    comparison_mismatches=query_mismatches,
                )
            fallback_reason = validation
            stale_key = material.cache_key
            self.storage.invalidate_cache_entry(material.cache_key, "RUNTIME_VALIDATION")
        else:
            candidate = self.storage.latest_fingerprint_entry(
                material.query_fingerprint,
                exclude_key=material.cache_key if exact is not None else None,
            )
            if candidate is None and exact is not None:
                candidate = exact
            if candidate is not None:
                stale_key = str(candidate["cache_key"])
                validation = self._validate_entry(candidate, node)
                if validation is not None:
                    fallback_reason = validation
                    self.storage.invalidate_cache_entry(stale_key, "RUNTIME_VALIDATION")

        status = "fallback" if fallback_reason is not None else "miss"
        self._materialize(node, material, batch_id)
        return QueryOutcome(
            node=node,
            status=status,
            cache_key=material.cache_key,
            rows=fresh_rows,
            fallback_reason=fallback_reason,
            stale_cache_key=stale_key,
            comparison_mismatches=[],
        )

    def _validate_entry(self, entry: Any, node: AggregateNode) -> str | None:
        stored_predicate = _predicate_from_json(json_loads(entry["partition_predicate_json"], {}))
        if not stored_predicate.covers(node.predicate):
            return PREDICATE_NOT_COVERED
        if stored_predicate.as_dict() != node.predicate.as_dict():
            return PREDICATE_NOT_COVERED
        current_vector = self.current_partition_versions(node.table, node.predicate)
        stored_vector = json_loads(entry["table_version_vector_json"], [])
        if _stable_vector(stored_vector) != _stable_vector(current_vector):
            return VERSION_MISMATCH
        for dependency in self.storage.cache_dependencies(str(entry["cache_key"])):
            current = self._partition_version(
                str(dependency["table_name"]),
                int(dependency["community"]),
                str(dependency["time_start"]),
                str(dependency["time_end"]),
            )
            if current != int(dependency["version_at_materialization"]):
                return VERSION_MISMATCH
        return None

    def _partition_version(
        self, table_name: str, community: int, time_start: str, time_end: str
    ) -> int | None:
        return self.storage.partition_version(
            table_name, community, time_start, time_end
        )

    def _materialize(
        self,
        node: AggregateNode,
        material: CacheKeyMaterial,
        batch_id: str | None,
    ) -> None:
        created_order = self.storage.next_order("cache_order")
        access_order = self.storage.next_order("access_order")
        entry = {
            "cache_key": material.cache_key,
            "query_fingerprint": material.query_fingerprint,
            "node_path": node.path,
            "scan_node_path": node.scan_path,
            "table_name": node.table,
            "partition_predicate_json": canonical_json(node.predicate.as_dict()),
            "aggregate_keys_json": canonical_json(list(node.aggregate_keys)),
            "aggregate_spec_json": canonical_json([item.as_dict() for item in node.aggregates]),
            "output_columns_json": canonical_json(list(node.output_columns)),
            "table_version_vector_json": canonical_json(list(material.table_version_vector)),
            "result_json": canonical_json(self.execute_fresh(node)),
            "materialized_batch_id": batch_id,
            "created_order": created_order,
            "last_access_order": access_order,
        }
        with self.storage.transaction():
            self.storage.insert_cache_entry(entry, material.dependencies)
            active = self.storage.active_cache_entries()
            overflow = len(active) - self.cache_capacity
            if overflow > 0:
                victims = sorted(
                    active,
                    key=lambda row: (int(row["last_access_order"]), int(row["created_order"])),
                )[:overflow]
                for victim in victims:
                    self.storage.evict_cache_entry(str(victim["cache_key"]))
                    self.evictions.append(
                        {
                            "cache_key": str(victim["cache_key"]),
                            "node_path": str(victim["node_path"]),
                            "reason": "CAPACITY_EVICTION",
                            "cache_capacity": self.cache_capacity,
                        }
                    )

    def apply_batch(
        self,
        event: BatchEvent,
        round_index: int,
        accumulator: RunAccumulator,
    ) -> dict[str, Any] | None:
        applied = self.storage.applied_batch_ids()
        if event.batch_id in applied:
            row = self.storage.connection.execute(
                "SELECT signature FROM applied_batches WHERE batch_id=?",
                (event.batch_id,),
            ).fetchone()
            if row is not None and str(row["signature"]) != event.signature:
                raise StateConflictError(
                    "batch_id was already applied with a different event payload",
                    {"batch_id": event.batch_id, "stored_signature": str(row["signature"])},
                )
            return None
        if event.sequence <= self.storage.max_applied_sequence():
            raise StateConflictError(
                "batch sequence is older than already applied state",
                {"batch_id": event.batch_id, "sequence": event.sequence},
            )

        records = generate_batch_records(event, self.seed, self.generator_table)
        covered = {
            (community, start, end)
            for community, start, end in event.covered_partitions
        }
        for record in records:
            covered.add(
                (
                    int(record["community"]),
                    str(record["partition_time_start"]),
                    str(record["partition_time_end"]),
                )
            )
        ordered_covered = sorted(covered)
        applied_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")
        active_entries = self.storage.active_cache_entries()

        with self.storage.transaction():
            before_values = {
                partition: self.storage.get_or_create_partition(
                    self.generator_table, *partition
                )
                for partition in ordered_covered
            }
            if records:
                self.storage.insert_records(records)
            after_values: dict[tuple[int, str, str], int] = {}
            for partition in ordered_covered:
                before, after = self.storage.advance_partition(
                    self.generator_table,
                    partition[0],
                    partition[1],
                    partition[2],
                    event.batch_id,
                )
                before_values[partition] = before
                after_values[partition] = after
            self.storage.mark_batch_applied(
                event.batch_id, event.sequence, event.signature, applied_at
            )

        invalidated = self._derive_and_apply_invalidations(
            event,
            active_entries,
            ordered_covered,
            before_values,
            after_values,
            accumulator,
        )
        write_rows = [
            {
                "table": self.generator_table,
                "community": partition[0],
                "time_start": partition[1],
                "time_end": partition[2],
                "version_before": before_values[partition],
                "version_after": after_values[partition],
                "records": sum(
                    1
                    for record in records
                    if (
                        int(record["community"]),
                        str(record["partition_time_start"]),
                        str(record["partition_time_end"]),
                    )
                    == partition
                ),
            }
            for partition in ordered_covered
        ]
        accumulator.writes.append(
            {**event_public_view(event), "written_partitions": write_rows, "round": round_index}
        )
        return {
            "batch_id": event.batch_id,
            "sequence": event.sequence,
            "round": round_index,
            "communities": list(event.communities),
            "written_partitions": write_rows,
            "invalidated_entries": invalidated["entries"],
            "invalidated_cache_keys": invalidated["cache_keys"],
            "unaffected_cache_keys": invalidated["unaffected_cache_keys"],
            "expected_invalidated_cache_keys": invalidated["expected_invalidated_cache_keys"],
            "invalidation_matches_expected": (
                set(invalidated["cache_keys"])
                == set(invalidated["expected_invalidated_cache_keys"])
            ),
        }

    def _derive_and_apply_invalidations(
        self,
        event: BatchEvent,
        active_entries: Sequence[Any],
        covered: Sequence[tuple[int, str, str]],
        before_values: dict[tuple[int, str, str], int],
        after_values: dict[tuple[int, str, str], int],
        accumulator: RunAccumulator,
    ) -> dict[str, Any]:
        entries: list[dict[str, Any]] = []
        db_rows: list[dict[str, Any]] = []
        invalidated_keys: list[str] = []
        expected_keys: list[str] = []
        unaffected_keys: list[str] = []
        created_at = dt.datetime.now(dt.timezone.utc).isoformat(timespec="microseconds")

        for row in active_entries:
            cache_key = str(row["cache_key"])
            table_name = str(row["table_name"])
            predicate = _predicate_from_json(json_loads(row["partition_predicate_json"], {}))
            touched: list[dict[str, Any]] = []
            for community, start, end in covered:
                if table_name != self.generator_table:
                    continue
                if not predicate.intersects_partition(community, start, end):
                    continue
                before = before_values[(community, start, end)]
                after = after_values[(community, start, end)]
                dependency = self._dependency_version(cache_key, community, start, end)
                reason = (
                    "PARTITION_VERSION_CHANGED"
                    if dependency is not None
                    else "NEW_PARTITION_IN_PREDICATE"
                )
                touched.append(
                    {
                        "table": table_name,
                        "community": community,
                        "time_start": start,
                        "time_end": end,
                        "version_at_materialization": dependency,
                        "version_before": before,
                        "version_after": after,
                        "reason": reason,
                    }
                )

            if touched:
                expected_keys.append(cache_key)
                reason = touched[0]["reason"]
                entry_record = {
                    "cache_key": cache_key,
                    "node_path": str(row["node_path"]),
                    "table": table_name,
                    "batch_id": event.batch_id,
                    "batch_sequence": event.sequence,
                    "reason": reason,
                    "version_before": touched[0]["version_before"],
                    "version_after": touched[0]["version_after"],
                    "dependencies": touched,
                }
                entries.append(entry_record)
                invalidated_keys.append(cache_key)
                affected_communities: set[int] = set()
                for dependency in touched:
                    affected_communities.add(int(dependency["community"]))
                    db_rows.append(
                        {
                            "batch_id": event.batch_id,
                            "batch_sequence": event.sequence,
                            "cache_key": cache_key,
                            "node_path": str(row["node_path"]),
                            "table_name": table_name,
                            "community": int(dependency["community"]),
                            "time_start": dependency["time_start"],
                            "time_end": dependency["time_end"],
                            "version_before": dependency["version_before"],
                            "version_after": dependency["version_after"],
                            "reason": dependency["reason"],
                            "created_at": created_at,
                        }
                    )
                for community in affected_communities:
                    accumulator.touch_community(community)["invalidated_entries"] += 1
            else:
                unaffected_keys.append(cache_key)

        if db_rows:
            self.storage.connection.executemany(
                "INSERT INTO cache_invalidations"
                "(batch_id, batch_sequence, cache_key, node_path, table_name, community, "
                "time_start, time_end, version_before, version_after, reason, created_at) "
                "VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        row["batch_id"],
                        row["batch_sequence"],
                        row["cache_key"],
                        row["node_path"],
                        row["table_name"],
                        row["community"],
                        row["time_start"],
                        row["time_end"],
                        row["version_before"],
                        row["version_after"],
                        row["reason"],
                        row["created_at"],
                    )
                    for row in db_rows
                ],
            )
        for cache_key in invalidated_keys:
            self.storage.invalidate_cache_entry(cache_key, event.batch_id)
        self.storage.connection.commit()
        accumulator.invalidated_entries.extend(entries)
        return {
            "entries": entries,
            "cache_keys": invalidated_keys,
            "expected_invalidated_cache_keys": expected_keys,
            "unaffected_cache_keys": unaffected_keys,
        }

    def _dependency_version(
        self,
        cache_key: str,
        community: int,
        time_start: str,
        time_end: str,
    ) -> int | None:
        for dependency in self.storage.cache_dependencies(cache_key):
            if (
                int(dependency["community"]) == community
                and str(dependency["time_start"]) == time_start
                and str(dependency["time_end"]) == time_end
            ):
                return int(dependency["version_at_materialization"])
        return None

    def cache_index(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        for entry in self.storage.cache_entries_as_dicts():
            dependencies = [
                {
                    "table": str(row["table_name"]),
                    "community": int(row["community"]),
                    "time_start": str(row["time_start"]),
                    "time_end": str(row["time_end"]),
                    "version": int(row["version_at_materialization"]),
                }
                for row in self.storage.cache_dependencies(entry["cache_key"])
            ]
            result.append({**entry, "dependencies": dependencies})
        return result

    def state_summary(self) -> dict[str, Any]:
        partitions = []
        for (table, community, start, end), version in sorted(
            self.storage.partition_versions().items()
        ):
            partitions.append(
                {
                    "table": table,
                    "community": community,
                    "time_start": start,
                    "time_end": end,
                    "version": version,
                }
            )
        return {
            "applied_batch_count": len(self.storage.applied_batches()),
            "max_applied_sequence": self.storage.max_applied_sequence(),
            "partition_count": len(partitions),
            "partitions": partitions,
            "record_count": int(
                self.storage.connection.execute(
                    "SELECT COUNT(*) AS value FROM survey_records"
                ).fetchone()["value"]
            ),
            "active_cache_entries": len(self.storage.active_cache_entries()),
            "all_cache_entries": len(self.storage.all_cache_entries()),
        }


def _record_group_value(row: Any, key: str) -> Any:
    if key == "community":
        return int(row["community"])
    if key == "age_group":
        return str(row["age_group"])
    if key == "submit_batch":
        return str(row["submit_batch"])
    raise AssertionError(f"unsupported group key {key!r}")


def _json_value(value: Any) -> Any:
    if isinstance(value, np.generic):
        return value.item()
    return value


def _group_sort_key(group_key: dict[str, Any]) -> tuple[Any, ...]:
    return tuple(str(value) for value in group_key.values())


def _predicate_from_json(value: Any) -> PartitionPredicate:
    if not isinstance(value, dict):
        raise ValueError("stored partition predicate is not an object")
    time_range = value.get("time_range", {})
    return PartitionPredicate(
        communities=tuple(sorted(int(item) for item in value.get("community_ids", []))),
        time_start=str(time_range.get("start", "0")),
        time_end=str(time_range.get("end", "0")),
    )


def _stable_vector(vector: Iterable[dict[str, Any]]) -> tuple[tuple[Any, ...], ...]:
    return tuple(
        sorted(
            (
                str(item.get("table")),
                int(item.get("community")),
                str(item.get("time_start")),
                str(item.get("time_end")),
                int(item.get("version")),
            )
            for item in vector
        )
    )


def _compare_results(
    cached_rows: Sequence[dict[str, Any]],
    fresh_rows: Sequence[dict[str, Any]],
    cache_key: str,
    node_path: str,
) -> list[dict[str, Any]]:
    cached_by_group = {
        canonical_json(item.get("group_key", {})): item for item in cached_rows
    }
    fresh_by_group = {
        canonical_json(item.get("group_key", {})): item for item in fresh_rows
    }
    mismatches: list[dict[str, Any]] = []
    for group_json in sorted(set(cached_by_group) | set(fresh_by_group)):
        cached = cached_by_group.get(group_json)
        fresh = fresh_by_group.get(group_json)
        if cached is None:
            mismatches.append(
                {
                    "cache_key": cache_key,
                    "node_path": node_path,
                    "group_key": fresh.get("group_key", {}),
                    "field": "__row_presence__",
                    "cached": None,
                    "fresh": "present",
                }
            )
            continue
        if fresh is None:
            mismatches.append(
                {
                    "cache_key": cache_key,
                    "node_path": node_path,
                    "group_key": cached.get("group_key", {}),
                    "field": "__row_presence__",
                    "cached": "present",
                    "fresh": None,
                }
            )
            continue
        cached_values = cached.get("values", {})
        fresh_values = fresh.get("values", {})
        for field in sorted(set(cached_values) | set(fresh_values)):
            if field not in cached_values or field not in fresh_values:
                mismatches.append(
                    {
                        "cache_key": cache_key,
                        "node_path": node_path,
                        "group_key": cached.get("group_key", {}),
                        "field": field,
                        "cached": cached_values.get(field),
                        "fresh": fresh_values.get(field),
                    }
                )
                continue
            if not _values_equal(cached_values[field], fresh_values[field]):
                mismatches.append(
                    {
                        "cache_key": cache_key,
                        "node_path": node_path,
                        "group_key": cached.get("group_key", {}),
                        "field": field,
                        "cached": cached_values[field],
                        "fresh": fresh_values[field],
                    }
                )
    return mismatches


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        return left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        if isinstance(left, int) and isinstance(right, int):
            return left == right
        return abs(float(left) - float(right)) <= 1e-9
    return left == right
