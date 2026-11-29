from __future__ import annotations

from collections import defaultdict
from typing import Any

from .io_utils import format_timestamp


def score_delayed_waybills(
    joined_rows: list[dict[str, Any]],
    threshold_minutes: float,
    mileage_weight: int,
    retention_weight: int,
    delayed_statuses: list[str],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    delayed_status_set = {status.upper() for status in delayed_statuses}
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in joined_rows:
        grouped[row["waybill_no"]].append(row)

    scored: list[dict[str, Any]] = []
    for waybill_no, rows in grouped.items():
        dispatch_statuses = {
            str(row.get("delivery_status", "")).upper() for row in rows
        }
        node_statuses = {str(row.get("node_status", "")).upper() for row in rows}
        retained_nodes = [row for row in rows if row["_retention_minutes"] > threshold_minutes]
        delayed_by_status = bool((dispatch_statuses | node_statuses) & delayed_status_set)
        if not delayed_by_status and not retained_nodes:
            continue

        actual_total = sum(row["actual_mileage"] for row in rows)
        planned_total = sum(row["planned_mileage"] for row in rows)
        mileage_deviation = actual_total - planned_total
        retention_total = sum(row["_retention_minutes"] for row in rows)
        mileage_component = int(round(abs(mileage_deviation) * mileage_weight))
        retention_component = int(round(retention_total * retention_weight))
        score = mileage_component + retention_component
        reasons: list[str] = []
        if delayed_by_status:
            reasons.append("运单状态延误")
        if retained_nodes:
            reasons.append("滞留时长超阈值")
        if abs(mileage_deviation) > 0:
            reasons.append("线路里程偏差")
        first_dispatch = min(row["_dispatch_time"] for row in rows)
        node_keys = sorted(row["waybill_node_key"] for row in rows)
        scored.append(
            {
                "rank": 0,
                "waybill_no": waybill_no,
                "score": score,
                "mileage_component": mileage_component,
                "retention_component": retention_component,
                "actual_mileage_total": actual_total,
                "planned_mileage_total": planned_total,
                "mileage_deviation": mileage_deviation,
                "retention_minutes_total": retention_total,
                "delayed_node_count": len(retained_nodes),
                "node_count": len(rows),
                "delay_reasons": "|".join(reasons),
                "first_dispatch_time": format_timestamp(first_dispatch),
                "node_keys": "|".join(node_keys),
                "_sort_key": (
                    -score,
                    waybill_no,
                    first_dispatch,
                    node_keys[0] if node_keys else "",
                ),
            }
        )

    scored.sort(key=lambda row: row["_sort_key"])
    for rank, row in enumerate(scored, start=1):
        row["rank"] = rank
        row["score_basis"] = (
            f"round(|{row['actual_mileage_total']:.6f}-{row['planned_mileage_total']:.6f}|*{mileage_weight})="
            f"{row['mileage_component']} + round({row['retention_minutes_total']:.6f}*{retention_weight})="
            f"{row['retention_component']}"
        )
        del row["_sort_key"]

    sort_contract = {
        "primary": "score descending",
        "tie_breakers": [
            "waybill_no ascending",
            "first_dispatch_time ascending",
            "minimum node key ascending",
        ],
        "stability_note": (
            "sort key contains only deterministic business fields and never input row order; "
            "appending batches does not reorder existing ties"
        ),
        "delayed_statuses": sorted(delayed_status_set),
        "retained_when_minutes_gt": threshold_minutes,
        "mileage_weight": mileage_weight,
        "retention_weight": retention_weight,
    }
    return scored, sort_contract


def cross_batch_stability_report(
    previous_scores: list[dict[str, Any]],
    current_scores: list[dict[str, Any]],
    previous_version: str | None,
    applicable: bool,
) -> dict[str, Any]:
    if not applicable:
        return {
            "applicable": False,
            "reason": "full recomputation or no compatible previous batch",
            "common_waybill_count": 0,
            "relative_order_preserved": None,
        }
    previous_by_id = {row["waybill_no"]: row for row in previous_scores}
    current_by_id = {row["waybill_no"]: row for row in current_scores}
    common_ids = set(previous_by_id) & set(current_by_id)
    unchanged_ids = {
        waybill_no
        for waybill_no in common_ids
        if (
            previous_by_id[waybill_no]["score"],
            previous_by_id[waybill_no]["first_dispatch_time"],
            previous_by_id[waybill_no]["node_keys"],
        )
        == (
            current_by_id[waybill_no]["score"],
            current_by_id[waybill_no]["first_dispatch_time"],
            current_by_id[waybill_no]["node_keys"],
        )
    }
    previous_order = [
        row["waybill_no"]
        for row in previous_scores
        if row["waybill_no"] in unchanged_ids
    ]
    current_order = [
        row["waybill_no"]
        for row in current_scores
        if row["waybill_no"] in unchanged_ids
    ]
    score_groups: dict[int, list[str]] = defaultdict(list)
    for row in current_scores:
        score_groups[row["score"]].append(row["waybill_no"])
    ties_stable = all(group == sorted(group) for group in score_groups.values())
    return {
        "applicable": True,
        "previous_version": previous_version,
        "common_waybill_count": len(common_ids),
        "unchanged_sort_key_count": len(unchanged_ids),
        "relative_order_preserved": previous_order == current_order,
        "same_score_groups_sorted_by_waybill": ties_stable,
        "sort_key_excludes_input_row_order": True,
    }
