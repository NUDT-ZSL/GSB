from __future__ import annotations

from typing import Any

from .common import format_score, rounded_score
from .config import DOWNSTREAM_TIER, TIERS, TIER_LABELS_ZH


def aggregate_tier_usage(resources: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    usage: dict[str, dict[str, int]] = {
        tier: {"resource_count": 0, "used_bytes": 0} for tier in TIERS
    }
    for resource in resources:
        tier = resource["tier"]
        usage[tier]["resource_count"] += 1
        usage[tier]["used_bytes"] += int(resource["size_bytes"])
    return usage


def compute_heat(
    events: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    cutoff = int(config["stats_cutoff_ms"])
    decay_base = int(config["decay_base"])
    window_ms = int(config["decay_window_ms"])
    precision = int(config.get("heat_score_precision", 6))

    stats: dict[str, dict[str, Any]] = {}
    for event in events:
        resource_id = event["resource_id"]
        timestamp = int(event["timestamp_ms"])
        delta_ms = cutoff - timestamp
        age_units = delta_ms / window_ms
        weight = decay_base ** (-age_units)
        row = stats.setdefault(
            resource_id,
            {
                "resource_id": resource_id,
                "access_count": 0,
                "last_access_ms": timestamp,
                "weighted_score": 0.0,
                "post_cutoff_access_count": 0,
                "latest_event_id": event["event_id"],
            },
        )
        row["access_count"] += 1
        row["weighted_score"] += weight
        if timestamp > cutoff:
            row["post_cutoff_access_count"] += 1
        if timestamp >= row["last_access_ms"]:
            row["last_access_ms"] = timestamp
            row["latest_event_id"] = event["event_id"]

    rows: list[dict[str, Any]] = []
    for resource_id, row in stats.items():
        raw_score = float(row["weighted_score"])
        rows.append(
            {
                "resource_id": resource_id,
                "access_count": int(row["access_count"]),
                "last_access_ms": int(row["last_access_ms"]),
                "heat_score": rounded_score(raw_score, precision),
                "heat_score_raw": raw_score,
                "post_cutoff_access_count": int(row["post_cutoff_access_count"]),
                "latest_event_id": row["latest_event_id"],
            }
        )
    rows.sort(key=lambda row: (-row["heat_score_raw"], row["resource_id"]))

    reference_values = [
        {
            "resource_id": row["resource_id"],
            "access_count": row["access_count"],
            "last_access_ms": row["last_access_ms"],
            "heat_score": row["heat_score"],
            "decay_formula": (
                f"sum({decay_base} ** (-({cutoff} - event_timestamp_ms) / {window_ms}))"
            ),
        }
        for row in rows
    ]
    return {
        "parameters": {
            "stats_cutoff_ms": cutoff,
            "decay_base": decay_base,
            "decay_window_ms": window_ms,
            "heat_score_precision": precision,
            "sort_rule": "heat_score_raw descending, resource_id ascending",
        },
        "rows": rows,
        "reference_values": reference_values,
    }


def build_capacity_report(
    resources: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    usage = aggregate_tier_usage(resources)
    capacities = config["capacity_limits_bytes"]
    tight_headroom = int(config["tight_headroom_bytes"])
    tiers: list[dict[str, Any]] = []
    over_capacity_tiers: list[str] = []

    for tier in TIERS:
        used = usage[tier]["used_bytes"]
        capacity = int(capacities[tier])
        remaining = capacity - used
        is_over = used > capacity
        is_tight = (not is_over) and remaining <= tight_headroom
        if is_over:
            over_capacity_tiers.append(tier)
        tier_resources = [r for r in resources if r["tier"] == tier]
        largest = max((int(r["size_bytes"]) for r in tier_resources), default=0)
        pressure_resource_ids = sorted(
            resource["resource_id"]
            for resource in tier_resources
            if is_over or is_tight
        )
        tiers.append(
            {
                "tier": tier,
                "tier_label_zh": TIER_LABELS_ZH[tier],
                "capacity_bytes": capacity,
                "resource_count": usage[tier]["resource_count"],
                "used_bytes": used,
                "remaining_bytes": remaining,
                "overage_bytes": max(0, used - capacity),
                "utilization_rate": rounded_score(used / capacity, 6),
                "status": "over_capacity" if is_over else "within_capacity",
                "is_tight_headroom": is_tight,
                "tight_headroom_threshold_bytes": tight_headroom,
                "largest_resource_bytes": largest,
                "pressure_resource_ids": pressure_resource_ids,
            }
        )

    return {
        "over_capacity_tiers": over_capacity_tiers,
        "tight_headroom_tiers": [item["tier"] for item in tiers if item["is_tight_headroom"]],
        "tiers": tiers,
    }


def build_eviction_candidates(
    resources: list[dict[str, Any]],
    heat: dict[str, Any],
    capacity_report: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    heat_by_id = {row["resource_id"]: row for row in heat["rows"]}
    initial_usage = aggregate_tier_usage(resources)
    capacities = config["capacity_limits_bytes"]
    threshold = int(config["heat_threshold"])
    candidates: list[dict[str, Any]] = []

    for resource in resources:
        source_tier = resource["tier"]
        target_tier = DOWNSTREAM_TIER.get(source_tier)
        if target_tier is None:
            continue
        heat_row = heat_by_id.get(resource["resource_id"])
        raw_score = float(heat_row["heat_score_raw"]) if heat_row else 0.0
        if raw_score >= threshold:
            continue

        size = int(resource["size_bytes"])
        source_used = initial_usage[source_tier]["used_bytes"]
        source_capacity = int(capacities[source_tier])
        target_used = initial_usage[target_tier]["used_bytes"]
        target_capacity = int(capacities[target_tier])
        source_used_after_single_move = source_used - size
        source_margin_after_move = source_capacity - source_used_after_single_move
        target_remaining_after_single_move = target_capacity - (target_used + size)
        source_over = source_used > source_capacity

        candidates.append(
            {
                "resource_id": resource["resource_id"],
                "resource_type": resource["resource_type"],
                "size_bytes": size,
                "heat_score": rounded_score(raw_score, int(config.get("heat_score_precision", 6))),
                "heat_score_raw": raw_score,
                "access_count": heat_row["access_count"] if heat_row else 0,
                "last_access_ms": heat_row["last_access_ms"] if heat_row else None,
                "source_tier": source_tier,
                "source_tier_label_zh": TIER_LABELS_ZH[source_tier],
                "target_tier": target_tier,
                "target_tier_label_zh": TIER_LABELS_ZH[target_tier],
                "source_used_bytes_initial": source_used,
                "source_capacity_bytes": source_capacity,
                "source_used_after_move_bytes": source_used_after_single_move,
                "capacity_margin_after_move_bytes": source_margin_after_move,
                "target_used_bytes_initial": target_used,
                "target_capacity_bytes": target_capacity,
                "target_remaining_after_move_bytes": target_remaining_after_single_move,
                "pressure_reason": (
                    "source_over_capacity_cold_eviction"
                    if source_over
                    else "low_heat_tier_rebalancing"
                ),
            }
        )

    candidates.sort(key=lambda item: (item["heat_score_raw"], item["resource_id"]))
    for rank, candidate in enumerate(candidates, start=1):
        candidate["candidate_rank"] = rank

    return {
        "threshold": threshold,
        "sort_rule": "heat_score ascending, resource_id ascending",
        "candidate_count": len(candidates),
        "rows": candidates,
    }


def build_recall_records(
    resources: list[dict[str, Any]],
    heat: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    heat_by_id = {row["resource_id"]: row for row in heat["rows"]}
    cutoff = int(config["stats_cutoff_ms"])
    threshold = int(config["heat_threshold"])
    records: list[dict[str, Any]] = []

    for resource in resources:
        if resource["tier"] != "archive":
            continue
        heat_row = heat_by_id.get(resource["resource_id"])
        if heat_row is None:
            continue
        last_access_ms = int(heat_row["last_access_ms"])
        post_cutoff_count = int(heat_row["post_cutoff_access_count"])
        access_count = int(heat_row["access_count"])
        if last_access_ms <= cutoff:
            continue
        if access_count < 2 or post_cutoff_count < 1:
            continue

        raw_score = float(heat_row["heat_score_raw"])
        target_tier = "edge" if raw_score >= threshold else "regional"
        records.append(
            {
                "resource_id": resource["resource_id"],
                "resource_type": resource["resource_type"],
                "size_bytes": int(resource["size_bytes"]),
                "recall_time_ms": last_access_ms,
                "last_access_ms": last_access_ms,
                "original_tier": "archive",
                "original_tier_label_zh": TIER_LABELS_ZH["archive"],
                "target_tier": target_tier,
                "target_tier_label_zh": TIER_LABELS_ZH[target_tier],
                "heat_score": rounded_score(raw_score, int(config.get("heat_score_precision", 6))),
                "heat_score_raw": raw_score,
                "access_count": access_count,
                "post_cutoff_access_count": post_cutoff_count,
                "latest_event_id": heat_row["latest_event_id"],
                "heat_threshold": threshold,
                "routing_rule": (
                    "heat_score >= threshold: archive -> edge"
                    if target_tier == "edge"
                    else "heat_score < threshold: archive -> regional"
                ),
            }
        )

    records.sort(key=lambda record: (-record["heat_score_raw"], record["resource_id"]))
    for priority, record in enumerate(records, start=1):
        record["recall_priority"] = priority

    return {
        "threshold": threshold,
        "selection_rule": "archive resource with last_access_ms > stats_cutoff_ms and at least one post-cutoff re-access",
        "priority_rule": "heat_score descending, resource_id ascending",
        "record_count": len(records),
        "rows": records,
    }


def analyze_dataset(
    resources: list[dict[str, Any]],
    events: list[dict[str, Any]],
    config: dict[str, Any],
) -> dict[str, Any]:
    heat = compute_heat(events, config)
    capacity = build_capacity_report(resources, config)
    heat_by_id = {row["resource_id"]: row for row in heat["rows"]}
    resource_by_id = {resource["resource_id"]: resource for resource in resources}
    pressure_resources: list[dict[str, Any]] = []
    for tier_report in capacity["tiers"]:
        for resource_id in tier_report["pressure_resource_ids"]:
            resource = resource_by_id[resource_id]
            heat_row = heat_by_id.get(resource_id)
            pressure_resources.append(
                {
                    "resource_id": resource_id,
                    "tier": tier_report["tier"],
                    "resource_type": resource["resource_type"],
                    "size_bytes": int(resource["size_bytes"]),
                    "tier_capacity_bytes": tier_report["capacity_bytes"],
                    "tier_used_bytes": tier_report["used_bytes"],
                    "tier_remaining_bytes": tier_report["remaining_bytes"],
                    "tier_overage_bytes": tier_report["overage_bytes"],
                    "pressure_reason": tier_report["status"],
                    "heat_score": heat_row["heat_score"] if heat_row else 0.0,
                    "heat_score_raw": heat_row["heat_score_raw"] if heat_row else 0.0,
                }
            )
    pressure_resources.sort(key=lambda row: (row["heat_score_raw"], row["resource_id"]))
    capacity["pressure_resources"] = pressure_resources
    candidates = build_eviction_candidates(resources, heat, capacity, config)
    recalls = build_recall_records(resources, heat, config)
    return {
        "config": config,
        "heat": heat,
        "capacity": capacity,
        "candidates": candidates,
        "recalls": recalls,
    }


def heat_csv_rows(heat: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "resource_id": row["resource_id"],
            "access_count": row["access_count"],
            "last_access_ms": row["last_access_ms"],
            "heat_score": format_score(row["heat_score_raw"], int(heat["parameters"]["heat_score_precision"])),
        }
        for row in heat["rows"]
    ]
