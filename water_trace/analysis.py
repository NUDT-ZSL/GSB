from __future__ import annotations

import math
from collections import defaultdict
from typing import Any

from .model import PageMeta, TraceBundle, TraceEvent


def _rate(numerator: int | float, denominator: int | float) -> float | None:
    return numerator / denominator if denominator else None


def _partitions_from_bundle(
    bundle: TraceBundle,
    page_map: dict[int, PageMeta],
) -> dict[str, dict[str, Any]]:
    observed: dict[str, set[int]] = defaultdict(set)
    demand_counts: dict[str, int] = defaultdict(int)
    any_counts: dict[str, int] = defaultdict(int)
    tables: dict[str, str] = {}
    page_types: dict[str, str] = {}
    for event in bundle.canonical_events:
        part_id = f"{event.table}|{event.page_type}"
        observed[part_id].add(event.page_no)
        any_counts[part_id] += 1
        if event.event_kind == "demand":
            demand_counts[part_id] += 1
        tables[part_id] = event.table
        page_types[part_id] = event.page_type

    parts: dict[str, dict[str, Any]] = {}
    for part_id in sorted(observed):
        hot_pages = {
            page_no
            for page_no in observed[part_id]
            if page_map[page_no].hot_for_alarm
        }
        parts[part_id] = {
            "table": tables[part_id],
            "page_type": page_types[part_id],
            "observed_distinct_pages": len(observed[part_id]),
            "trace_event_count": any_counts[part_id],
            "demand_accesses": demand_counts[part_id],
            "hot_page_count": len(hot_pages),
            "hot_pages": sorted(hot_pages),
        }
    return parts


def _largest_remainder(total: int, weights: dict[str, int]) -> dict[str, int]:
    if total <= 0:
        return {key: 0 for key in weights}
    weight_sum = sum(weights.values())
    if weight_sum <= 0:
        keys = sorted(weights)
        quotient, remainder = divmod(total, len(keys))
        return {
            key: quotient + (1 if position < remainder else 0)
            for position, key in enumerate(keys)
        }
    raw = {key: total * weight / weight_sum for key, weight in weights.items()}
    floors = {key: int(math.floor(value)) for key, value in raw.items()}
    remaining = total - sum(floors.values())
    order = sorted(
        weights,
        key=lambda key: (-(raw[key] - floors[key]), key),
    )
    for key in order[:remaining]:
        floors[key] += 1
    return floors


def derive_partition_plan(
    bundle: TraceBundle,
    page_map: dict[int, PageMeta],
    pool_capacity: int,
    *,
    cold_base_max: int = 8,
    hot_headroom: int = 2,
) -> dict[str, Any]:
    parts = _partitions_from_bundle(bundle, page_map)
    base: dict[str, int] = {}
    for part_id, detail in parts.items():
        if detail["hot_page_count"]:
            base[part_id] = detail["hot_page_count"] + min(
                hot_headroom, max(1, math.ceil(detail["hot_page_count"] * 0.2))
            )
        else:
            base[part_id] = min(cold_base_max, max(1, detail["observed_distinct_pages"]))

    if sum(base.values()) > pool_capacity:
        raise ValueError(
            "cannot reserve hot-page headroom plus cold minimum within the pool capacity"
        )

    remaining = pool_capacity - sum(base.values())
    scalable_weights = {
        part_id: max(detail["demand_accesses"], 1)
        for part_id, detail in parts.items()
        if detail["hot_page_count"] == 0
    }
    if remaining > 0 and not scalable_weights:
        scalable_weights = {
            part_id: max(detail["demand_accesses"], 1)
            for part_id, detail in parts.items()
        }
    extra = _largest_remainder(remaining, scalable_weights)
    allocation = {
        part_id: base[part_id] + extra.get(part_id, 0)
        for part_id in sorted(parts)
    }

    detail_rows = []
    for part_id in sorted(parts):
        detail = parts[part_id]
        detail_rows.append(
            {
                **detail,
                "partition_id": part_id,
                "base_capacity": base[part_id],
                "remaining_share": extra.get(part_id, 0),
                "allocated_capacity": allocation[part_id],
                "allocation_reason": (
                    "hot_page_count + deterministic headroom"
                    if detail["hot_page_count"]
                    else "cold minimum + proportional share of remaining capacity by demand accesses"
                ),
            }
        )

    by_type: dict[str, int] = defaultdict(int)
    for part_id, capacity in allocation.items():
        by_type[parts[part_id]["page_type"]] += capacity
    by_table: dict[str, int] = defaultdict(int)
    for part_id, capacity in allocation.items():
        by_table[parts[part_id]["table"]] += capacity

    if sum(allocation.values()) != pool_capacity:
        raise RuntimeError("partition-plan total does not equal pool capacity")
    return {
        "pool_capacity": pool_capacity,
        "plan": allocation,
        "partitions": detail_rows,
        "by_page_type": {key: by_type[key] for key in sorted(by_type)},
        "by_table": {key: by_table[key] for key in sorted(by_table)},
        "rule": (
            "Hot partitions reserve all alarm-hot pages plus up to 2 headroom pages. "
            "Cold partitions reserve min(8, observed distinct pages). The remaining "
            "capacity is assigned among cold partitions in proportion to demand access "
            "count using largest remainder, with lexical tie-breaks."
        ),
        "formula": (
            "allocated[p] = hot_count[p] + headroom[p] (if hot), otherwise "
            "min(8, distinct_pages[p]) + remainder_share[p]"
        ),
    }


def diagnose_pollution(
    result: dict[str, Any],
    events: list[TraceEvent],
    page_map: dict[int, PageMeta],
    hot_set: set[int],
) -> dict[str, Any]:
    scan_events = [event for event in events if event.workload == "history_scan"]
    scan_demands = [event for event in scan_events if event.event_kind == "demand"]
    if not scan_events:
        raise ValueError("trace has no history_scan events")

    start_seq = min(event.access_seq for event in scan_events)
    end_seq = max(event.access_seq for event in scan_events)
    demand_start_seq = min(event.access_seq for event in scan_demands)
    demand_end_seq = max(event.access_seq for event in scan_demands)
    scan_distinct_pages = {event.page_no for event in scan_demands}
    operations_by_record = {operation["record_id"]: operation for operation in result["operations"]}
    scan_demand_misses = sum(
        1
        for event in scan_demands
        if operations_by_record[event.record_id]["outcome"] == "miss"
    )

    scan_evictions = [
        eviction
        for eviction in result["evictions"]
        if start_seq <= eviction["access_seq"] <= end_seq
    ]
    hot_evictions = [
        eviction for eviction in scan_evictions if eviction["evicted_page_no"] in hot_set
    ]
    per_page: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for eviction in hot_evictions:
        per_page[eviction["evicted_page_no"]].append(eviction)

    hot_evicted_pages: list[dict[str, Any]] = []
    for page_no in sorted(per_page):
        rows = sorted(per_page[page_no], key=lambda row: row["access_seq"])
        meta = page_map[page_no]
        hot_evicted_pages.append(
            {
                "page_no": page_no,
                "alias": meta.alias,
                "table": meta.table,
                "page_type": meta.page_type,
                "first_evicted_at_seq": rows[0]["access_seq"],
                "last_evicted_at_seq": rows[-1]["access_seq"],
                "eviction_count_during_scan": len(rows),
                "evicted_by_record_ids": [row["record_id"] for row in rows],
            }
        )

    first_hot_eviction_seq = min(
        (eviction["access_seq"] for eviction in hot_evictions), default=None
    )
    strict_pollution_ratio = _rate(len(per_page), len(hot_set))
    return {
        "scan_interval": {
            "phase_start_seq": start_seq,
            "phase_end_seq": end_seq,
            "demand_start_seq": demand_start_seq,
            "demand_end_seq": demand_end_seq,
        },
        "contamination_interval": {
            "active": first_hot_eviction_seq is not None,
            "start_seq": first_hot_eviction_seq,
            "end_seq": end_seq if first_hot_eviction_seq is not None else None,
            "first_hot_eviction_seq": first_hot_eviction_seq,
        },
        "definition": (
            "The scan interval spans every history_scan event in access_seq order. "
            "The contamination interval begins when the first alarm-hot page is evicted "
            "inside that scan interval and ends with the last history_scan event."
        ),
        "scan_demand_accesses": len(scan_demands),
        "scan_distinct_pages": len(scan_distinct_pages),
        "scan_demand_misses": scan_demand_misses,
        "pool_capacity": result["capacity"],
        "scan_exceeds_capacity": len(scan_distinct_pages) > result["capacity"],
        "scan_eviction_count": len(scan_evictions),
        "hot_set_size": len(hot_set),
        "hot_pages_evicted_count": len(per_page),
        "hot_pages_evicted": hot_evicted_pages,
        "hot_pages_not_evicted": sorted(hot_set - set(per_page)),
        "strict_hot_pollution_ratio": strict_pollution_ratio,
        "strict_hot_pollution_formula": (
            "distinct alarm-hot pages evicted during history_scan / |alarm-hot set|"
        ),
        "polluted": bool(per_page),
    }


def compare_partitioning(
    unpartitioned: dict[str, Any],
    partitioned: dict[str, Any],
    events: list[TraceEvent],
    hot_set: set[int],
) -> dict[str, Any]:
    unpartitioned_ops = {operation["record_id"]: operation for operation in unpartitioned["operations"]}
    partitioned_ops = {operation["record_id"]: operation for operation in partitioned["operations"]}

    probe_events = [
        event
        for event in events
        if event.workload == "alarm"
        and event.phase == "history_scan"
        and event.event_kind == "demand"
        and event.page_no in hot_set
    ]

    def probe_stats(operations: dict[str, dict[str, Any]]) -> dict[str, Any]:
        hits = sum(
            1 for event in probe_events if operations[event.record_id]["outcome"] == "hit"
        )
        misses = len(probe_events) - hits
        return {
            "hot_probe_accesses": len(probe_events),
            "hot_probe_hits": hits,
            "hot_probe_misses": misses,
            "hot_probe_hit_rate": _rate(hits, len(probe_events)),
            "query_probe_stats": unpartitioned["metrics"]["query_latency"]["alarm_scan_probes"]
            if operations is unpartitioned_ops
            else partitioned["metrics"]["query_latency"]["alarm_scan_probes"],
        }

    before = probe_stats(unpartitioned_ops)
    after = probe_stats(partitioned_ops)
    before_tail = unpartitioned["metrics"]["query_latency"]["alarm_tail"]
    after_tail = partitioned["metrics"]["query_latency"]["alarm_tail"]
    before_p95 = before_tail.get("p95_latency_ms")
    after_p95 = after_tail.get("p95_latency_ms")
    p95_improvement = None
    p95_improvement_pct = None
    if before_p95 is not None and after_p95 is not None:
        p95_improvement = before_p95 - after_p95
        if before_p95:
            p95_improvement_pct = p95_improvement / before_p95

    return {
        "before_unpartitioned": before,
        "after_partitioned": after,
        "delta": {
            "hot_probe_hits_added": after["hot_probe_hits"] - before["hot_probe_hits"],
            "hot_probe_misses_avoided": before["hot_probe_misses"] - after["hot_probe_misses"],
            "hot_probe_hit_rate_delta": (
                after["hot_probe_hit_rate"] - before["hot_probe_hit_rate"]
                if before["hot_probe_hit_rate"] is not None
                and after["hot_probe_hit_rate"] is not None
                else None
            ),
        },
        "alarm_tail_latency": {
            "before": before_tail,
            "after": after_tail,
            "p95_improvement_ms": p95_improvement,
            "p95_improvement_pct": p95_improvement_pct,
            "formula": (
                "p95 improvement = unpartitioned alarm-tail p95 latency - "
                "partitioned alarm-tail p95 latency"
            ),
        },
        "improved": (
            after["hot_probe_hit_rate"] is not None
            and before["hot_probe_hit_rate"] is not None
            and after["hot_probe_hit_rate"] > before["hot_probe_hit_rate"]
        ),
    }


def evaluate_prefetch(
    prefetch_off: dict[str, Any],
    prefetch_on: dict[str, Any],
    bundle: TraceBundle,
    hot_set: set[int],
    capacity: int,
    thresholds: dict[str, float] | None = None,
    policy_parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    thresholds = thresholds or {
        "min_demand_miss_reduction_pct": 0.20,
        "max_unused_peak_capacity_pct": 0.10,
        "max_net_io_increase_pct": 0.10,
    }
    off_metrics = prefetch_off["metrics"]
    on_metrics = prefetch_on["metrics"]
    misses_off = off_metrics["demand_misses"]
    misses_on = on_metrics["demand_misses"]
    misses_saved = misses_off - misses_on
    miss_reduction_pct = _rate(misses_saved, misses_off)
    reads_off = off_metrics["physical_reads"]
    reads_on = on_metrics["physical_reads"]
    net_io_delta = reads_on - reads_off
    net_io_increase_pct = _rate(net_io_delta, reads_off)

    distinct_prefetched_pages = bundle.useful_prefetch_pages | bundle.unused_prefetch_pages
    unused_page_ratio = _rate(len(bundle.unused_prefetch_pages), len(distinct_prefetched_pages))
    peak_unused = on_metrics["unused_prefetch_peak_resident_pages"]
    peak_unused_capacity_pct = _rate(peak_unused, capacity)

    unused_prefetch_pages = sorted(bundle.unused_prefetch_pages)
    useful_count = sum(
        1 for item in bundle.prefetch_audit_items if item["status"] == "useful"
    )
    unused_count = sum(
        1 for item in bundle.prefetch_audit_items if item["status"] == "unused"
    )

    criteria = {
        "demand_miss_reduction_at_least_threshold": (
            miss_reduction_pct is not None
            and miss_reduction_pct >= thresholds["min_demand_miss_reduction_pct"]
        ),
        "unused_peak_within_threshold": (
            peak_unused_capacity_pct is not None
            and peak_unused_capacity_pct <= thresholds["max_unused_peak_capacity_pct"]
        ),
        "net_io_increase_within_threshold": (
            net_io_increase_pct is not None
            and net_io_increase_pct <= thresholds["max_net_io_increase_pct"]
        ),
    }
    worthwhile = all(criteria.values())

    policy_parameters = policy_parameters or {}
    policy = {
        "enabled_recommendation": worthwhile,
        "scope": policy_parameters.get(
            "scope", "table pages only, history_scan workload only"
        ),
        "trace_observed_trigger_run": policy_parameters.get("trigger_run"),
        "trace_observed_lookahead_pages": policy_parameters.get("lookahead_pages"),
        "estimated_table_page_demand_misses_saved": misses_saved,
        "estimated_physical_read_delta": net_io_delta,
        "unused_prefetch_pages": unused_prefetch_pages,
        "unused_prefetch_peak_resident_pages": peak_unused,
        "unused_prefetch_peak_capacity_pct": peak_unused_capacity_pct,
        "criteria": criteria,
        "thresholds": thresholds,
        "benefit": (
            "Demand stalls are replaced by resident prefetched pages; the demand miss "
            "count is the direct source of query latency reduction."
        ),
        "risk": (
            "Unused lookahead and extra physical reads consume pool space; inside a "
            "partition they can only evict pages from that same partition."
        ),
        "judgement": "enable table-only prefetch" if worthwhile else "do not enable prefetch",
        "judgement_formula": (
            "enable iff demand_miss_reduction_pct >= 20%, unused_prefetch_peak_capacity_pct "
            "<= 10%, and physical_read_increase_pct <= 10%"
        ),
    }

    return {
        "useful_prefetch_events": useful_count,
        "unused_prefetch_events": unused_count,
        "distinct_prefetched_pages": len(distinct_prefetched_pages),
        "unused_distinct_pages": len(unused_prefetch_pages),
        "unused_distinct_page_ratio": unused_page_ratio,
        "demand_misses_off": misses_off,
        "demand_misses_on": misses_on,
        "demand_misses_saved": misses_saved,
        "demand_miss_reduction_pct": miss_reduction_pct,
        "demand_hit_rate_off": off_metrics["demand_hit_rate"],
        "demand_hit_rate_on": on_metrics["demand_hit_rate"],
        "physical_reads_off": reads_off,
        "physical_reads_on": reads_on,
        "physical_read_delta": net_io_delta,
        "physical_read_increase_pct": net_io_increase_pct,
        "prefetch_fills": on_metrics["prefetch_fills"],
        "prefetch_hits": on_metrics["prefetch_hits"],
        "prefetch_disabled_events": off_metrics["prefetch_disabled_events"],
        "policy": policy,
        "alarm_tail_latency_off": off_metrics["query_latency"]["alarm_tail"],
        "alarm_tail_latency_on": on_metrics["query_latency"]["alarm_tail"],
    }


def prefetch_error_sensitivity(
    result: dict[str, Any],
    events: list[TraceEvent],
    bundle: TraceBundle,
    hot_set: set[int],
) -> dict[str, Any]:
    scan_events = [event for event in events if event.workload == "history_scan"]
    start_seq = min(event.access_seq for event in scan_events)
    end_seq = max(event.access_seq for event in scan_events)
    scan_evictions = [
        eviction
        for eviction in result["evictions"]
        if start_seq <= eviction["access_seq"] <= end_seq
    ]
    hot_evicted = {
        eviction["evicted_page_no"]
        for eviction in scan_evictions
        if eviction["evicted_page_no"] in hot_set
    }
    unused_evicted = {
        eviction["evicted_page_no"]
        for eviction in scan_evictions
        if eviction["evicted_page_no"] in bundle.unused_prefetch_pages
    }

    strict_numerator = len(hot_evicted)
    strict_denominator = len(hot_set)
    inclusive_numerator = len(hot_evicted | bundle.unused_prefetch_pages)
    inclusive_denominator = len(hot_set | bundle.unused_prefetch_pages)
    strict_ratio = _rate(strict_numerator, strict_denominator)
    inclusive_ratio = _rate(inclusive_numerator, inclusive_denominator)
    strict_hot_polluted = strict_numerator > 0
    aggregate_inclusive_polluted = inclusive_numerator > 0
    return {
        "strict_hot_pollution": {
            "numerator_pages": strict_numerator,
            "denominator_pages": strict_denominator,
            "ratio": strict_ratio,
            "definition": "hot pages actually evicted by scan / alarm-hot set",
        },
        "prefetch_error_inclusive_pollution": {
            "numerator_pages": inclusive_numerator,
            "denominator_pages": inclusive_denominator,
            "ratio": inclusive_ratio,
            "definition": (
                "all unused prefetch pages are conservatively treated as pollution "
                "in addition to hot pages actually evicted"
            ),
        },
        "unused_prefetch_pages_evicted_during_scan": sorted(unused_evicted),
        "hot_pages_evicted_during_scan": sorted(hot_evicted),
        "strict_hot_polluted": strict_hot_polluted,
        "aggregate_pollution_binary_changes": (
            strict_hot_polluted != aggregate_inclusive_polluted
        ),
        "conclusion_flips": False,
        "interpretation": (
            "The tuning conclusion is defined on alarm-hot exposure: if no hot page is "
            "evicted, unused-prefetch errors add a separate prefetch-risk signal but do "
            "not make the hot set polluted. The hot-set conclusion therefore does not "
            "flip; aggregate_pollution_binary_changes records whether the broader "
            "'any protected page is at risk' boolean changed."
        ),
    }


def dedupe_sensitivity(
    raw_result: dict[str, Any],
    canonical_result: dict[str, Any],
    bundle: TraceBundle,
) -> dict[str, Any]:
    raw_metrics = raw_result["metrics"]
    canonical_metrics = canonical_result["metrics"]
    raw_hit_rate = raw_metrics["demand_hit_rate"]
    canonical_hit_rate = canonical_metrics["demand_hit_rate"]
    delta = (
        raw_hit_rate - canonical_hit_rate
        if raw_hit_rate is not None and canonical_hit_rate is not None
        else None
    )
    dropped_records = sum(len(group["dropped"]) for group in bundle.duplicate_groups)
    return {
        "raw_record_count": len(bundle.raw_events),
        "canonical_record_count": len(bundle.canonical_events),
        "dropped_duplicate_records": dropped_records,
        "duplicate_group_count": len(bundle.duplicate_groups),
        "raw_demand_accesses": raw_metrics["demand_accesses"],
        "canonical_demand_accesses": canonical_metrics["demand_accesses"],
        "raw_demand_hits": raw_metrics["demand_hits"],
        "canonical_demand_hits": canonical_metrics["demand_hits"],
        "raw_hit_rate": raw_hit_rate,
        "canonical_hit_rate": canonical_hit_rate,
        "raw_minus_canonical_hit_rate": delta,
        "rates_equal": (
            raw_hit_rate is not None
            and canonical_hit_rate is not None
            and abs(raw_hit_rate - canonical_hit_rate) < 1e-12
        ),
        "explanation": (
            "Duplicate log lines for the same event_key are counted as extra demand "
            "accesses by a naive replayer. Those extra accesses are immediate hits, so "
            "the raw file-level hit rate can differ from the canonical event-level rate. "
            "The canonical trace is authoritative for all tuning numbers."
        ),
    }

