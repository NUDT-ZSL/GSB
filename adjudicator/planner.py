"""Integer-only external operator cost estimation and selection."""

from __future__ import annotations

from .config import MemoryBudget
from .summary import scaled_summary, skew_boosted_summary


def _ceil_div(numerator: int, denominator: int) -> int:
    return (numerator + denominator - 1) // denominator


def _ceil_log2(value: int) -> int:
    if value <= 1:
        return 0
    result = 0
    current = 1
    while current < value:
        current <<= 1
        result += 1
    return result


def _merge_pass_count(run_count: int, fan_in: int) -> int:
    pending = run_count
    passes = 0
    while pending > 1:
        pending = _ceil_div(pending, fan_in)
        passes += 1
    return passes


def estimate_sort_cost(summary: dict, budget: MemoryBudget) -> dict:
    record_count = summary["record_count"]
    buffer_size = budget.sort_buffer_records
    fan_in = budget.merge_fan_in
    initial_runs = _ceil_div(record_count, buffer_size)

    sort_comparisons = 0
    remaining = record_count
    for _ in range(initial_runs):
        chunk_size = min(buffer_size, remaining)
        sort_comparisons += chunk_size * max(1, _ceil_log2(chunk_size))
        remaining -= chunk_size

    merge_passes = _merge_pass_count(initial_runs, fan_in)
    merge_comparisons = record_count * merge_passes
    write_records = record_count + (record_count * merge_passes)
    read_records = record_count + (record_count * merge_passes)
    spill_records = record_count if initial_runs > 1 else 0
    spill_bytes = (
        spill_records
        * (summary["mean_group_key_bytes"] + 48)
        if spill_records
        else 0
    )
    total_cost = (
        sort_comparisons
        + merge_comparisons
        + write_records
        + read_records
    )
    return {
        "initial_run_count": initial_runs,
        "sort_comparisons": sort_comparisons,
        "merge_pass_count": merge_passes,
        "merge_comparisons": merge_comparisons,
        "write_records": write_records,
        "read_records": read_records,
        "write_bytes_estimate": spill_bytes,
        "spill_records": spill_records,
        "spill_bytes": spill_bytes,
        "total_cost": total_cost,
    }


def estimate_hash_cost(summary: dict, budget: MemoryBudget) -> dict:
    record_count = summary["record_count"]
    partition_count = budget.hash_partition_count
    bucket_records = budget.hash_bucket_records
    fan_in = budget.merge_fan_in
    head_records = summary["head_group_records"]
    max_group_records = summary["max_records_per_group"]
    cardinality = summary["group_key_cardinality"]
    head_group_count = summary["head_group_count"]

    non_head_records = max(0, record_count - head_records)
    non_head_per_partition = _ceil_div(non_head_records, partition_count)
    hot_partitions = min(partition_count, max(1, head_group_count))
    other_hot_records = max(0, head_records - max_group_records)
    other_hot_partitions = max(1, hot_partitions - 1)
    other_hot_per_partition = _ceil_div(
        other_hot_records, other_hot_partitions
    )
    max_group_partition_load = (
        max_group_records + non_head_per_partition
    )
    other_hot_partition_load = (
        other_hot_per_partition + non_head_per_partition
    )

    estimated_partition_loads = []
    for partition_index in range(partition_count):
        if partition_index == 0:
            load = max_group_partition_load
        elif partition_index < hot_partitions:
            load = other_hot_partition_load
        else:
            load = non_head_per_partition
        estimated_partition_loads.append(max(0, min(record_count, load)))

    # A partition spills once the next record would exceed the budget. Thus a
    # partition with exactly ``bucket_records`` entries has no spill segment.
    spill_records = 0
    spill_segments = 0
    for load in estimated_partition_loads:
        partition_spills = max(0, (load - 1) // bucket_records)
        spill_segments += partition_spills
        spill_records += partition_spills * bucket_records
    spill_records = min(record_count, spill_records)

    estimated_merge_passes = _merge_pass_count(max(1, spill_segments), fan_in)
    hash_probe_cost = record_count
    routing_cost = record_count * 2
    spill_write_cost = spill_records * 20
    spill_merge_cost = spill_records * 4
    segment_overhead = spill_segments * 128
    partition_overhead = partition_count * 8
    total_cost = (
        hash_probe_cost
        + routing_cost
        + spill_write_cost
        + spill_merge_cost
        + segment_overhead
        + partition_overhead
    )
    return {
        "partition_count": partition_count,
        "hash_bucket_records": bucket_records,
        "estimated_max_partition_load": max(estimated_partition_loads),
        "estimated_partition_loads": estimated_partition_loads,
        "group_key_cardinality": cardinality,
        "head_group_count": head_group_count,
        "head_group_records": head_records,
        "max_group_records": max_group_records,
        "spill_segment_count": spill_segments,
        "estimated_merge_passes": estimated_merge_passes,
        "hash_probe_cost": hash_probe_cost,
        "routing_cost": routing_cost,
        "spill_write_cost": spill_write_cost,
        "spill_merge_cost": spill_merge_cost,
        "segment_overhead": segment_overhead,
        "partition_overhead": partition_overhead,
        "spill_records": spill_records,
        "spill_bytes": (
            spill_records * (summary["mean_group_key_bytes"] + 32)
            if spill_records
            else 0
        ),
        "total_cost": total_cost,
    }


def estimate_operator(
    summary: dict, budget: MemoryBudget, label: str = "base"
) -> dict:
    sort_cost = estimate_sort_cost(summary, budget)
    hash_cost = estimate_hash_cost(summary, budget)
    if sort_cost["total_cost"] <= hash_cost["total_cost"]:
        selected = "sort"
        reason = (
            f"sort total_cost={sort_cost['total_cost']} <= hash "
            f"total_cost={hash_cost['total_cost']}; sort spill_records="
            f"{sort_cost['spill_records']}, hash spill_records="
            f"{hash_cost['spill_records']}"
        )
    else:
        selected = "hash"
        reason = (
            f"hash total_cost={hash_cost['total_cost']} < sort "
            f"total_cost={sort_cost['total_cost']}; hash projected maximum "
            f"partition load={hash_cost['estimated_max_partition_load']} "
            f"against bucket budget={budget.hash_bucket_records}"
        )
    return {
        "label": label,
        "selected_operator": selected,
        "selected_reason": reason,
        "sort_cost": sort_cost,
        "hash_cost": hash_cost,
    }


def build_selection_comparisons(
    summary: dict, budget: MemoryBudget
) -> dict:
    base = estimate_operator(summary, budget, label="base")
    doubled_summary = scaled_summary(summary, 2)
    doubled = estimate_operator(doubled_summary, budget, label="record_count_double")
    skewed_summary = skew_boosted_summary(summary)
    skewed = estimate_operator(skewed_summary, budget, label="skew_boost")

    def switch_basis(before: dict, after: dict) -> str:
        if before["selected_operator"] == after["selected_operator"]:
            return (
                "selection unchanged: both candidates retain their relative "
                "integer total_cost ordering; "
                f"{after['selected_operator']} selected with "
                f"sort={after['sort_cost']['total_cost']}, "
                f"hash={after['hash_cost']['total_cost']}"
            )
        return (
            f"selection switched from {before['selected_operator']} to "
            f"{after['selected_operator']} because integer costs changed "
            f"(sort {before['sort_cost']['total_cost']}->"
            f"{after['sort_cost']['total_cost']}, hash "
            f"{before['hash_cost']['total_cost']}->"
            f"{after['hash_cost']['total_cost']})"
        )

    return {
        "base": base,
        "record_count_double": {
            "summary": doubled_summary,
            "selection": doubled,
            "switched": base["selected_operator"]
            != doubled["selected_operator"],
            "basis": switch_basis(base, doubled),
        },
        "skew_boost": {
            "summary": skewed_summary,
            "selection": skewed,
            "switched": base["selected_operator"]
            != skewed["selected_operator"],
            "basis": switch_basis(base, skewed),
        },
    }


def compare_estimate_to_actual(
    selection: dict,
    sort_report: dict,
    hash_report: dict,
    summary: dict,
) -> dict:
    estimated_sort = selection["sort_cost"]["spill_records"]
    actual_sort = sort_report["spill_records"]
    estimated_hash = selection["hash_cost"]["spill_records"]
    actual_hash = hash_report["spill_records"]
    estimated_max_partition = selection["hash_cost"][
        "estimated_max_partition_load"
    ]
    actual_hot_partition = max(
        (
            item["routed_records"]
            for item in hash_report["partition_ledger"]
        ),
        default=0,
    )
    hash_delta = actual_hash - estimated_hash
    load_delta = actual_hot_partition - estimated_max_partition
    if hash_delta == 0 and load_delta == 0:
        hash_attribution = "none"
        hash_detail = (
            "estimated spill records and hottest partition load match "
            "the measured values"
        )
    elif summary["max_records_per_group"] > summary["mean_records_per_group"]:
        hash_attribution = "max_records_per_group"
        hash_detail = (
            "the aggregate summary exposes a hot group, but not its exact "
            "partition placement; the actual hottest partition absorbed "
            f"{actual_hot_partition} records versus an estimated "
            f"{estimated_max_partition}"
        )
    elif summary["head_group_ratio_ppm"] > 500_000:
        hash_attribution = "head_group_ratio_ppm"
        hash_detail = (
            "head-group concentration changed the number of full hash buckets"
        )
    else:
        hash_attribution = "group_key_cardinality"
        hash_detail = (
            "partition skew is under-described by aggregate group cardinality"
        )

    sort_delta = actual_sort - estimated_sort
    return {
        "sort": {
            "estimated_spill_records": estimated_sort,
            "actual_spill_records": actual_sort,
            "delta_records": sort_delta,
            "summary_item": "record_count",
            "detail": (
                "sort overflow is controlled by record_count and the configured "
                "sort buffer"
            ),
        },
        "hash": {
            "estimated_spill_records": estimated_hash,
            "actual_spill_records": actual_hash,
            "delta_records": hash_delta,
            "estimated_max_partition_load": estimated_max_partition,
            "actual_max_partition_load": actual_hot_partition,
            "max_partition_load_delta": load_delta,
            "summary_item": hash_attribution,
            "detail": hash_detail,
        },
        "estimate_matches_actual": sort_delta == 0 and hash_delta == 0,
    }
