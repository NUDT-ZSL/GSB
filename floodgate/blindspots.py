"""Blind-spot aggregation, priority flags, and recollection ordering."""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any


def _cooling_windows(
    decision_result: dict[str, Any], scaling: dict[str, Any]
) -> list[dict[str, Any]]:
    services = {
        service["service_id"]: service for service in decision_result["services"]
    }
    windows: list[dict[str, Any]] = []
    for decision in decision_result["decisions"]:
        if decision["direction"] == "hold":
            continue
        service = services.get(decision["service_id"])
        if not service or service["cooldown_ticks"] <= 0:
            continue
        start = decision["logical_tick"] + 1
        end = decision["logical_tick"] + service["cooldown_ticks"]
        windows.append(
            {
                "service_id": decision["service_id"],
                "adjustment_tick": decision["logical_tick"],
                "adjustment_direction": decision["direction"],
                "cooldown_start_tick": start,
                "cooldown_end_tick": end,
                "boundary_ticks": [start, end],
                "replicas_after": decision["replicas_after"],
            }
        )
    return windows


def summarize_blindspots(
    aligned: dict[str, Any],
    estimation: dict[str, Any],
    decision_result: dict[str, Any],
    scaling: dict[str, Any],
) -> dict[str, Any]:
    policy = scaling.get("policy", {}) or {}
    propagation = scaling.get("propagation", {}) or {}
    low_confidence_threshold = float(
        propagation.get(
            "low_confidence_threshold",
            policy.get("low_confidence_threshold", 0.5),
        )
    )
    cooling_windows = _cooling_windows(decision_result, scaling)
    estimate_by_key = estimation["estimate_index"]
    grouped: dict[tuple[str, str, str], dict[str, Any]] = {}

    for interval in aligned["missing_intervals"]:
        key = (
            interval["station_id"],
            interval["metric"],
            interval["endpoint"],
        )
        endpoint_entry = grouped.setdefault(
            key,
            {
                "station_id": interval["station_id"],
                "metric": interval["metric"],
                "endpoint": interval["endpoint"],
                "cumulative_missing_ticks": 0,
                "cumulative_missing_minutes": 0.0,
                "interval_count": 0,
                "interval_ids": [],
                "source_counts": Counter(),
                "low_confidence_ticks": 0,
                "unestimated_ticks": 0,
                "cooling_crossings": [],
                "intervals": [],
            },
        )
        estimates = [
            estimate_by_key.get(
                (interval["station_id"], interval["metric"], tick)
            )
            for tick in range(interval["start_tick"], interval["end_tick"] + 1)
        ]
        estimates = [estimate for estimate in estimates if estimate is not None]
        low_neighbor_ticks = [
            estimate
            for estimate in estimates
            if estimate["source"] == "neighbor_propagation"
            and float(estimate.get("confidence") or 0.0) < low_confidence_threshold
        ]
        unestimated_ticks = [
            estimate for estimate in estimates if estimate.get("value") is None
        ]
        cooling_crossings = []
        for window in cooling_windows:
            interval_start = interval["start_tick"]
            interval_end = interval["end_tick"]
            boundaries = [
                tick
                for tick in window["boundary_ticks"]
                if interval_start < tick <= interval_end
            ]
            overlap = max(
                0,
                min(interval_end, window["cooldown_end_tick"])
                - max(interval_start, window["cooldown_start_tick"])
                + 1,
            )
            if boundaries or overlap:
                cooling_crossings.append(
                    {
                        "service_id": window["service_id"],
                        "adjustment_tick": window["adjustment_tick"],
                        "adjustment_direction": window["adjustment_direction"],
                        "cooldown_start_tick": window["cooldown_start_tick"],
                        "cooldown_end_tick": window["cooldown_end_tick"],
                        "crossed_boundary_ticks": boundaries,
                        "overlap_ticks": overlap,
                    }
                )

        crosses_cooling = bool(cooling_crossings)
        low_neighbor = bool(low_neighbor_ticks)
        has_unestimated = bool(unestimated_ticks)
        priority_codes = []
        priority_reasons = []
        if crosses_cooling and low_neighbor:
            priority_codes.append("cooling_boundary_and_low_neighbor_confidence")
            priority_reasons.append(
                "缺失区间跨越冷却窗口边界，同时相邻站传播估计置信度偏低；"
                "若不补采，冷却期内的升降容可能建立在不可靠替代值上"
            )
        elif crosses_cooling:
            priority_codes.append("cooling_boundary_crossed")
            priority_reasons.append(
                "缺失区间跨越冷却窗口边界，缺口会直接影响冷却结束后的下一次伸缩裁决"
            )
        elif low_neighbor:
            priority_codes.append("low_neighbor_confidence")
            priority_reasons.append(
                "仅能依赖低置信度邻站传播估计，方向或数值一致性不足"
            )
        if has_unestimated:
            priority_codes.append("unestimable_ticks")
            priority_reasons.append(
                "区间内含不可估计时刻，控制确认服务只能保守保持副本数"
            )

        endpoint_entry["cumulative_missing_ticks"] += interval["duration_ticks"]
        endpoint_entry["cumulative_missing_minutes"] += float(
            interval.get("duration_minutes", 0.0)
        )
        endpoint_entry["interval_count"] += 1
        endpoint_entry["interval_ids"].append(interval["missing_interval_id"])
        endpoint_entry["low_confidence_ticks"] += len(low_neighbor_ticks)
        endpoint_entry["unestimated_ticks"] += len(unestimated_ticks)
        endpoint_entry["source_counts"].update(
            estimate["source"] for estimate in estimates
        )
        endpoint_entry["cooling_crossings"].extend(cooling_crossings)
        endpoint_entry["intervals"].append(
            {
                "missing_interval_id": interval["missing_interval_id"],
                "start_tick": interval["start_tick"],
                "end_tick": interval["end_tick"],
                "start_time": interval.get("start_time"),
                "end_time": interval.get("end_time"),
                "duration_ticks": interval["duration_ticks"],
                "duration_minutes": interval.get("duration_minutes"),
                "estimation_status": interval.get("estimation_summary", {}).get("status"),
                "source_counts": dict(
                    sorted(
                        Counter(estimate["source"] for estimate in estimates).items()
                    )
                ),
                "mean_confidence": interval.get("estimation_summary", {}).get(
                    "mean_confidence", 0.0
                ),
                "min_confidence": interval.get("estimation_summary", {}).get(
                    "min_confidence", 0.0
                ),
                "low_neighbor_confidence_ticks": [
                    {
                        "logical_tick": estimate["logical_tick"],
                        "confidence": estimate["confidence"],
                        "basis_station_ids": estimate.get("basis_station_ids", []),
                        "direction_conflict": estimate.get("direction_conflict", False),
                    }
                    for estimate in low_neighbor_ticks
                ],
                "unestimated_tick_range": (
                    [
                        unestimated_ticks[0]["logical_tick"],
                        unestimated_ticks[-1]["logical_tick"],
                    ]
                    if unestimated_ticks
                    else None
                ),
                "cooling_crossings": cooling_crossings,
                "priority_codes": priority_codes,
                "priority_reasons": priority_reasons,
            }
        )

    endpoints: list[dict[str, Any]] = []
    for entry in grouped.values():
        source_counts = dict(sorted(entry["source_counts"].items()))
        priority_codes = sorted(
            {
                code
                for interval in entry["intervals"]
                for code in interval["priority_codes"]
            }
        )
        priority_reasons = sorted(
            {
                reason
                for interval in entry["intervals"]
                for reason in interval["priority_reasons"]
            }
        )
        priority_inspection = bool(priority_codes)
        endpoints.append(
            {
                "station_id": entry["station_id"],
                "metric": entry["metric"],
                "endpoint": entry["endpoint"],
                "cumulative_missing_ticks": entry["cumulative_missing_ticks"],
                "cumulative_missing_minutes": round(
                    entry["cumulative_missing_minutes"], 3
                ),
                "interval_count": entry["interval_count"],
                "interval_ids": entry["interval_ids"],
                "source_counts": source_counts,
                "low_neighbor_confidence_ticks": entry["low_confidence_ticks"],
                "unestimated_ticks": entry["unestimated_ticks"],
                "cooling_crossing_count": len(entry["cooling_crossings"]),
                "cooling_crossings": entry["cooling_crossings"],
                "priority_inspection": priority_inspection,
                "priority_codes": priority_codes,
                "priority_reasons": priority_reasons,
                "recommendation_basis": (
                    "累计缺失时长 "
                    f"{entry['cumulative_missing_ticks']} 个逻辑时刻"
                    + (
                        "；并命中优先巡检风险标记"
                        if priority_inspection
                        else "；未见冷却边界或低置信度邻站叠加"
                    )
                ),
                "intervals": entry["intervals"],
            }
        )
    endpoints.sort(
        key=lambda item: (
            -item["cumulative_missing_ticks"],
            item["station_id"],
            item["metric"],
            item["endpoint"],
        )
    )
    for rank, endpoint in enumerate(endpoints, start=1):
        endpoint["rank"] = rank

    recommendation_order = [
        {
            "order": rank,
            "rank_by_duration": endpoint["rank"],
            "station_id": endpoint["station_id"],
            "metric": endpoint["metric"],
            "endpoint": endpoint["endpoint"],
            "cumulative_missing_ticks": endpoint["cumulative_missing_ticks"],
            "priority_inspection": endpoint["priority_inspection"],
            "priority_codes": endpoint["priority_codes"],
            "basis": endpoint["recommendation_basis"],
        }
        for rank, endpoint in enumerate(endpoints, start=1)
    ]

    return {
        "schema_version": 1,
        "ordering_rule": (
            "按闸站采集端点累计缺失逻辑时刻降序；累计时长相同再按站号/指标/端点字典序"
        ),
        "low_confidence_threshold": low_confidence_threshold,
        "totals": {
            "endpoint_count": len(endpoints),
            "missing_interval_count": sum(
                endpoint["interval_count"] for endpoint in endpoints
            ),
            "cumulative_missing_ticks": sum(
                endpoint["cumulative_missing_ticks"] for endpoint in endpoints
            ),
            "priority_endpoint_count": sum(
                endpoint["priority_inspection"] for endpoint in endpoints
            ),
        },
        "cooling_windows": cooling_windows,
        "endpoints": endpoints,
        "recommended_recollection_order": recommendation_order,
    }

