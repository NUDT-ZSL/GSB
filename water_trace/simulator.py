from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Iterable

from .cache import ReplacementCache, build_cache
from .model import PageMeta, TraceEvent


def percentile_nearest_rank(values: Iterable[float], percentile: float) -> float | None:
    data = sorted(float(value) for value in values)
    if not data:
        return None
    if not 0 < percentile <= 1:
        raise ValueError("percentile must be in (0, 1]")
    rank = max(1, math.ceil(percentile * len(data)))
    return data[rank - 1]


def _mean(values: Iterable[float]) -> float | None:
    data = list(values)
    return sum(data) / len(data) if data else None


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _new_bucket(partition_id: str, table: str, page_type: str) -> dict[str, Any]:
    return {
        "partition_id": partition_id,
        "table": table,
        "page_type": page_type,
        "demand_accesses": 0,
        "demand_hits": 0,
        "demand_misses": 0,
        "demand_miss_reads": 0,
        "prefetch_events": 0,
        "prefetch_hits": 0,
        "prefetch_fills": 0,
        "prefetch_disabled_events": 0,
        "evictions": 0,
    }


def _finalize_bucket(bucket: dict[str, Any]) -> dict[str, Any]:
    result = dict(bucket)
    result["hit_rate"] = _rate(result["demand_hits"], result["demand_accesses"])
    result["physical_reads"] = result["demand_miss_reads"] + result["prefetch_fills"]
    return result


def _query_latency_from_ops(
    operations: list[dict[str, Any]],
    latency_model: dict[str, float],
) -> dict[str, Any]:
    query_rows: dict[tuple[str, str, str], dict[str, Any]] = {}
    for operation in operations:
        if operation["event_kind"] != "demand":
            continue
        key = (operation["phase"], operation["workload"], operation["query_id"])
        row = query_rows.setdefault(
            key,
            {
                "phase": operation["phase"],
                "workload": operation["workload"],
                "query_id": operation["query_id"],
                "pages": 0,
                "hits": 0,
                "misses": 0,
                "table_misses": 0,
                "index_misses": 0,
                "latency_ms": 0.0,
            },
        )
        row["pages"] += 1
        if operation["outcome"] == "hit":
            row["hits"] += 1
        else:
            row["misses"] += 1
            if operation["page_type"] == "table":
                row["table_misses"] += 1
            else:
                row["index_misses"] += 1
        row["latency_ms"] += operation["latency_ms"]

    rows = []
    for row in sorted(query_rows.values(), key=lambda item: (item["phase"], item["query_id"])):
        row["latency_ms"] = round(row["latency_ms"], 6)
        row["hit_rate"] = _rate(row["hits"], row["pages"])
        rows.append(row)

    def summarize(selected: list[dict[str, Any]]) -> dict[str, Any]:
        latencies = [row["latency_ms"] for row in selected]
        return {
            "query_count": len(selected),
            "page_accesses": sum(row["pages"] for row in selected),
            "hits": sum(row["hits"] for row in selected),
            "misses": sum(row["misses"] for row in selected),
            "hit_rate": _rate(
                sum(row["hits"] for row in selected),
                sum(row["pages"] for row in selected),
            ),
            "mean_latency_ms": round(_mean(latencies), 6) if latencies else None,
            "p50_latency_ms": round(percentile_nearest_rank(latencies, 0.50), 6)
            if latencies
            else None,
            "p95_latency_ms": round(percentile_nearest_rank(latencies, 0.95), 6)
            if latencies
            else None,
            "max_latency_ms": round(max(latencies), 6) if latencies else None,
        }

    alarm_tail = [
        row for row in rows if row["workload"] == "alarm" and row["phase"] == "alarm_tail"
    ]
    alarm_scan_probes = [
        row for row in rows if row["workload"] == "alarm" and row["phase"] == "history_scan"
    ]
    return {
        "formula": (
            "query_latency_ms = hits * hit_latency_ms + "
            "table_misses * table_miss_read_latency_ms + "
            "index_misses * index_miss_read_latency_ms"
        ),
        "latency_model_ms": latency_model,
        "queries": rows,
        "all_queries": summarize(rows),
        "alarm_tail": summarize(alarm_tail),
        "alarm_scan_probes": summarize(alarm_scan_probes),
    }


def _build_metrics(
    operations: list[dict[str, Any]],
    evictions: list[dict[str, Any]],
    latency_model: dict[str, float],
    initial_pages: list[int],
    final_resident_pages: set[int],
    unused_prefetch_peak: int,
    unused_prefetch_slots_after_events: int,
    eviction_checksum: str,
) -> dict[str, Any]:
    by_partition: dict[str, dict[str, Any]] = {}
    by_workload: dict[str, dict[str, Any]] = {}
    by_phase: dict[str, dict[str, Any]] = {}
    demand_accesses = 0
    demand_hits = 0
    demand_misses = 0
    prefetch_events = 0
    prefetch_hits = 0
    prefetch_fills = 0
    prefetch_disabled = 0

    for operation in operations:
        part_id = operation["partition_id"]
        bucket = by_partition.setdefault(
            part_id,
            _new_bucket(part_id, operation["table"], operation["page_type"]),
        )
        workload_bucket = by_workload.setdefault(
            operation["workload"], _new_bucket(operation["workload"], "*", "*")
        )
        phase_bucket = by_phase.setdefault(
            operation["phase"], _new_bucket(operation["phase"], "*", "*")
        )
        for target in (bucket, workload_bucket, phase_bucket):
            target["evictions"] += 0

        if operation["event_kind"] == "demand":
            demand_accesses += 1
            for target in (bucket, workload_bucket, phase_bucket):
                target["demand_accesses"] += 1
            if operation["outcome"] == "hit":
                demand_hits += 1
                for target in (bucket, workload_bucket, phase_bucket):
                    target["demand_hits"] += 1
            elif operation["outcome"] == "miss":
                demand_misses += 1
                for target in (bucket, workload_bucket, phase_bucket):
                    target["demand_misses"] += 1
                    target["demand_miss_reads"] += 1
            else:
                raise RuntimeError(f"unexpected demand outcome {operation['outcome']!r}")
        else:
            prefetch_events += 1
            for target in (bucket, workload_bucket, phase_bucket):
                target["prefetch_events"] += 1
            if operation["outcome"] == "prefetch_hit":
                prefetch_hits += 1
                for target in (bucket, workload_bucket, phase_bucket):
                    target["prefetch_hits"] += 1
            elif operation["outcome"] == "prefetch_fill":
                prefetch_fills += 1
                for target in (bucket, workload_bucket, phase_bucket):
                    target["prefetch_fills"] += 1
            elif operation["outcome"] == "prefetch_disabled":
                prefetch_disabled += 1
                for target in (bucket, workload_bucket, phase_bucket):
                    target["prefetch_disabled_events"] += 1
            else:
                raise RuntimeError(f"unexpected prefetch outcome {operation['outcome']!r}")

    for eviction in evictions:
        part_id = eviction["partition_id"]
        partition_bucket = by_partition.setdefault(
            part_id,
            _new_bucket(
                part_id,
                eviction["evicted_table"],
                eviction["evicted_page_type"],
            ),
        )
        workload_bucket = by_workload.setdefault(
            eviction["workload"], _new_bucket(eviction["workload"], "*", "*")
        )
        phase_bucket = by_phase.setdefault(
            eviction["phase"], _new_bucket(eviction["phase"], "*", "*")
        )
        partition_bucket["evictions"] += 1
        workload_bucket["evictions"] += 1
        phase_bucket["evictions"] += 1

    finalized_partitions = {
        part_id: _finalize_bucket(bucket)
        for part_id, bucket in sorted(by_partition.items())
    }
    finalized_workloads = {
        workload: _finalize_bucket(bucket)
        for workload, bucket in sorted(by_workload.items())
    }
    finalized_phases = {
        phase: _finalize_bucket(bucket) for phase, bucket in sorted(by_phase.items())
    }

    table_type: dict[str, dict[str, Any]] = {
        "table": _new_bucket("table", "*", "table"),
        "index": _new_bucket("index", "*", "index"),
    }
    table_name: dict[str, dict[str, Any]] = {}
    for bucket in finalized_partitions.values():
        type_bucket = table_type[bucket["page_type"]]
        named_bucket = table_name.setdefault(
            bucket["table"], _new_bucket(bucket["table"], bucket["table"], "*")
        )
        for target in (type_bucket, named_bucket):
            for field in (
                "demand_accesses",
                "demand_hits",
                "demand_misses",
                "demand_miss_reads",
                "prefetch_events",
                "prefetch_hits",
                "prefetch_fills",
                "prefetch_disabled_events",
                "evictions",
            ):
                target[field] += bucket[field]

    final_table_type = {
        key: _finalize_bucket(value) for key, value in sorted(table_type.items())
    }
    final_table_name = {
        key: _finalize_bucket(value) for key, value in sorted(table_name.items())
    }
    query_latency = _query_latency_from_ops(operations, latency_model)
    return {
        "demand_accesses": demand_accesses,
        "demand_hits": demand_hits,
        "demand_misses": demand_misses,
        "demand_hit_rate": _rate(demand_hits, demand_accesses),
        "demand_miss_rate": _rate(demand_misses, demand_accesses),
        "prefetch_events": prefetch_events,
        "prefetch_hits": prefetch_hits,
        "prefetch_fills": prefetch_fills,
        "prefetch_disabled_events": prefetch_disabled,
        "physical_reads": demand_misses + prefetch_fills,
        "eviction_count": len(evictions),
        "initial_resident_pages": sorted(initial_pages),
        "initial_resident_count": len(initial_pages),
        "final_resident_pages": sorted(final_resident_pages),
        "final_resident_count": len(final_resident_pages),
        "unused_prefetch_peak_resident_pages": unused_prefetch_peak,
        "unused_prefetch_resident_pages_at_end": unused_prefetch_slots_after_events,
        "by_partition": finalized_partitions,
        "by_table": final_table_name,
        "by_page_type": final_table_type,
        "by_workload": finalized_workloads,
        "by_phase": finalized_phases,
        "query_latency": query_latency,
        "eviction_sequence_checksum": eviction_checksum,
    }


def _checksum_evictions(evictions: list[dict[str, Any]]) -> str:
    import hashlib

    digest = hashlib.sha256()
    for eviction in evictions:
        digest.update(
            (
                f"{eviction['access_seq']}|{eviction['record_id']}|"
                f"{eviction['evicted_page_no']}|{eviction['inserted_page_no']}\n"
            ).encode("utf-8")
        )
    return digest.hexdigest()


def _process_event(
    event: TraceEvent,
    cache: ReplacementCache,
    page_map: dict[int, PageMeta],
    prefetch_enabled: bool,
    latency_model: dict[str, float],
    unused_prefetch_pages: set[int],
    partition_id: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    eviction_record = None
    if event.event_kind == "demand":
        decision = cache.demand(event.page_no, event.access_seq)
        if decision.outcome == "hit":
            latency_ms = latency_model["hit_latency_ms"]
        else:
            key = f"{event.page_type}_miss_read_latency_ms"
            latency_ms = latency_model[key]
        physical_read = decision.outcome == "miss"
    elif prefetch_enabled:
        decision = cache.prefetch(event.page_no, event.access_seq)
        latency_ms = 0.0
        physical_read = decision.outcome == "prefetch_fill"
    else:
        decision = None
        latency_ms = 0.0
        physical_read = False

    outcome = decision.outcome if decision is not None else "prefetch_disabled"
    if decision is not None and decision.evicted_page_no is not None:
        evicted_meta = page_map[decision.evicted_page_no]
        eviction_record = {
            "record_id": event.record_id,
            "access_seq": event.access_seq,
            "timestamp_ms": event.timestamp_ms,
            "workload": event.workload,
            "phase": event.phase,
            "query_id": event.query_id,
            "inserted_page_no": event.page_no,
            "inserted_page_type": event.page_type,
            "inserted_table": event.table,
            "event_kind": event.event_kind,
            "partition_id": partition_id,
            "evicted_page_no": decision.evicted_page_no,
            "evicted_page_type": evicted_meta.page_type,
            "evicted_table": evicted_meta.table,
            "evicted_hot_for_alarm": evicted_meta.hot_for_alarm,
        }

    unused_resident = len(unused_prefetch_pages.intersection(cache.residents()))
    operation = {
        "record_id": event.record_id,
        "raw_order": event.raw_order,
        "access_seq": event.access_seq,
        "timestamp_ms": event.timestamp_ms,
        "page_no": event.page_no,
        "page_type": event.page_type,
        "table": event.table,
        "workload": event.workload,
        "phase": event.phase,
        "query_id": event.query_id,
        "event_kind": event.event_kind,
        "partition_id": partition_id,
        "outcome": outcome,
        "physical_read": physical_read,
        "latency_ms": round(latency_ms, 9),
        "evicted_page_no": decision.evicted_page_no if decision else None,
        "resident_unused_prefetch_pages": unused_resident,
    }
    return operation, eviction_record


def run_unpartitioned(
    events: list[TraceEvent],
    page_map: dict[int, PageMeta],
    *,
    strategy: str,
    capacity: int,
    initial_pages: list[int],
    prefetch_enabled: bool,
    latency_model: dict[str, float],
    unused_prefetch_pages: set[int],
    clock_hand_start: int = 0,
    lru_k: int = 2,
) -> dict[str, Any]:
    cache = build_cache(
        strategy,
        capacity,
        initial_pages,
        clock_hand_start=clock_hand_start,
        lru_k=lru_k,
    )
    operations: list[dict[str, Any]] = []
    evictions: list[dict[str, Any]] = []
    peak_unused = 0
    for event in events:
        operation, eviction = _process_event(
            event,
            cache,
            page_map,
            prefetch_enabled,
            latency_model,
            unused_prefetch_pages,
            f"{event.table}|{event.page_type}",
        )
        operations.append(operation)
        if eviction:
            evictions.append(eviction)
        peak_unused = max(peak_unused, operation["resident_unused_prefetch_pages"])

    metrics = _build_metrics(
        operations,
        evictions,
        latency_model,
        initial_pages,
        set(cache.residents()),
        peak_unused,
        len(unused_prefetch_pages.intersection(cache.residents())),
        _checksum_evictions(evictions),
    )
    return {
        "mode": "unpartitioned",
        "strategy": strategy,
        "prefetch_enabled": prefetch_enabled,
        "capacity": capacity,
        "initial_pages": initial_pages,
        "operations": operations,
        "evictions": evictions,
        "cache_snapshot": cache.snapshot(),
        "metrics": metrics,
    }


def run_partitioned(
    events: list[TraceEvent],
    page_map: dict[int, PageMeta],
    *,
    strategy: str,
    plan: dict[str, int],
    initial_pages: list[int],
    prefetch_enabled: bool,
    latency_model: dict[str, float],
    unused_prefetch_pages: set[int],
    clock_hand_start: int = 0,
    lru_k: int = 2,
) -> dict[str, Any]:
    if any(capacity < 1 for capacity in plan.values()):
        raise ValueError("every partition capacity must be >= 1")

    initial_by_partition: dict[str, list[int]] = defaultdict(list)
    for page_no in initial_pages:
        meta = page_map[page_no]
        initial_by_partition[meta.partition_id].append(page_no)

    caches: dict[str, ReplacementCache] = {}
    for part_id, capacity in sorted(plan.items()):
        initial = initial_by_partition.get(part_id, [])
        if len(initial) > capacity:
            raise ValueError(
                f"partition {part_id} has {len(initial)} initial pages but capacity {capacity}"
            )
        caches[part_id] = build_cache(
            strategy,
            capacity,
            initial,
            clock_hand_start=clock_hand_start,
            lru_k=lru_k,
        )

    operations: list[dict[str, Any]] = []
    evictions: list[dict[str, Any]] = []
    peak_unused = 0
    for event in events:
        part_id = f"{event.table}|{event.page_type}"
        if part_id not in caches:
            raise ValueError(f"partition plan has no cache for {part_id}")
        operation, eviction = _process_event(
            event,
            caches[part_id],
            page_map,
            prefetch_enabled,
            latency_model,
            unused_prefetch_pages,
            part_id,
        )
        all_current_residents = set().union(*(cache.residents() for cache in caches.values()))
        operation["resident_unused_prefetch_pages"] = len(
            unused_prefetch_pages.intersection(all_current_residents)
        )
        operations.append(operation)
        if eviction:
            evictions.append(eviction)
        peak_unused = max(peak_unused, operation["resident_unused_prefetch_pages"])

    all_residents = set().union(*(cache.residents() for cache in caches.values()))
    metrics = _build_metrics(
        operations,
        evictions,
        latency_model,
        initial_pages,
        all_residents,
        peak_unused,
        len(unused_prefetch_pages.intersection(all_residents)),
        _checksum_evictions(evictions),
    )
    return {
        "mode": "partitioned",
        "strategy": strategy,
        "prefetch_enabled": prefetch_enabled,
        "capacity": sum(plan.values()),
        "partition_plan": {key: plan[key] for key in sorted(plan)},
        "initial_pages": initial_pages,
        "operations": operations,
        "evictions": evictions,
        "cache_snapshots": {
            key: caches[key].snapshot() for key in sorted(caches)
        },
        "metrics": metrics,
    }

