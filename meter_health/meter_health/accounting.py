"""按供电所与业务等级汇总采集可用率账目（业务要求 7）。

所有分组数字都直接来自逐计量点明细，额外输出可加总核对块；
处置前可用率 = 成功 / 总周期；处置后可用率把动作预期恢复点计入成功。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Any

from .common import SUCCESS, stable_hash
from .model import NormalizedModel, Policy


def _empty_row() -> dict[str, int]:
    return {
        "meter_count": 0,
        "total_periods": 0,
        "success_points": 0,
        "missing_points": 0,
        "over_limit_gap_count": 0,
        "recovered_points": 0,
        "accepted_dropped_points": 0,
        "action_count": 0,
    }


def build_accounting(
    model: NormalizedModel,
    gaps: list[dict[str, Any]],
    action_plan: dict[str, Any],
    policy: Policy,
) -> dict[str, Any]:
    meter_detail: dict[str, dict[str, Any]] = {}
    for meter_id, meter in sorted(model.meters.items()):
        slots = model.series[meter_id]
        total = len(slots)
        success = sum(1 for item in slots if item["status"] == SUCCESS)
        meter_detail[meter_id] = {
            "meter_id": meter_id,
            "station": meter.station,
            "service_level": meter.service_level,
            "total_periods": total,
            "success_points": success,
            "missing_points": total - success,
            "over_limit_gap_count": 0,
            "recovered_points": 0,
            "accepted_dropped_points": 0,
            "action_count": 0,
        }

    for gap in gaps:
        if gap["over_limit"]:
            meter_detail[gap["meter_id"]]["over_limit_gap_count"] += 1

    for record in action_plan["actions"]:
        detail = meter_detail[record["meter_id"]]
        detail["recovered_points"] += record["expected_recovered_points"]
        detail["accepted_dropped_points"] += record["allowed_dropped_points"]
        detail["action_count"] += 1

    groups: dict[tuple[str, int], dict[str, Any]] = defaultdict(_empty_row)
    for detail in meter_detail.values():
        key = (detail["station"], detail["service_level"])
        row = groups[key]
        row["meter_count"] += 1
        for field_name in (
            "total_periods",
            "success_points",
            "missing_points",
            "over_limit_gap_count",
            "recovered_points",
            "accepted_dropped_points",
            "action_count",
        ):
            row[field_name] += detail[field_name]

    group_rows: list[dict[str, Any]] = []
    for (station, level), row in sorted(groups.items()):
        post_success = (
            row["success_points"] + row["recovered_points"]
        )
        group_rows.append(
            {
                "station": station,
                "service_level": level,
                **row,
                "availability_before_permille": _permille(
                    row["success_points"], row["total_periods"]
                ),
                "availability_after_permille": _permille(
                    post_success, row["total_periods"]
                ),
            }
        )

    totals = _empty_row()
    for row in group_rows:
        for field_name in totals:
            totals[field_name] += row[field_name]
    totals_row = {
        "station": "__ALL__",
        "service_level": -1,
        **totals,
        "availability_before_permille": _permille(
            totals["success_points"], totals["total_periods"]
        ),
        "availability_after_permille": _permille(
            totals["success_points"] + totals["recovered_points"],
            totals["total_periods"],
        ),
    }

    detail_sum = _empty_row()
    detail_sum["meter_count"] = len(meter_detail)
    for detail in meter_detail.values():
        for field_name in (
            "total_periods",
            "success_points",
            "missing_points",
            "over_limit_gap_count",
            "recovered_points",
            "accepted_dropped_points",
            "action_count",
        ):
            detail_sum[field_name] += detail[field_name]

    reconciliation = {
        "detail_totals": detail_sum,
        "group_totals": {key: totals[key] for key in totals},
        "adds_up": all(detail_sum[key] == totals[key] for key in totals),
    }

    snapshot_id = stable_hash(
        {
            "policy": policy.to_dict(),
            "totals": totals,
            "groups": group_rows,
        }
    )
    snapshot = {
        "snapshot_id": snapshot_id,
        "policy_version": policy.version,
        "policy_hash": stable_hash(policy.to_dict()),
        "group_rows": group_rows,
        "totals": totals_row,
        "reconciliation": reconciliation,
    }
    return {
        "meter_detail": sorted(meter_detail.values(), key=lambda item: item["meter_id"]),
        "group_rows": group_rows,
        "totals": totals_row,
        "reconciliation": reconciliation,
        "snapshot": snapshot,
    }


def _permille(numerator: int, denominator: int) -> int:
    if denominator <= 0:
        return 0
    return (numerator * 1000 + denominator // 2) // denominator
