"""按相似度度量组合与并列冲突程度分组的选择统计。

统计直接消费引擎产出的逐候选轨迹记录（与落盘 CSV/JSON 同一数据来源），
不重新读取输入或重新计算分数。
"""
from __future__ import annotations

import math
from typing import Any, Iterable

from .engine import CONFLICT_LABELS

METRIC_ORDER = ["texture", "gradient", "shadow"]
METRIC_CN = {
    "texture": "纹理",
    "gradient": "亮度梯度",
    "shadow": "阴影",
}


def combo_label(metrics: Iterable[str], labels: dict[str, str] | None = None) -> str:
    parts = []
    for metric in metrics:
        if labels and metric in labels:
            parts.append(labels[metric])
        else:
            parts.append(METRIC_CN.get(metric, metric))
    return "+".join(parts)


def _empty_group(combo: tuple[str, ...], level: str, labels: dict[str, str]) -> dict[str, Any]:
    return {
        "metric_combo": list(combo),
        "metric_combo_label": combo_label(combo, labels),
        "conflict_level": level,
        "conflict_label": CONFLICT_LABELS.get(level, level),
        "case_count": 0,
        "tie_truncation_events": 0,
        "tie_occurrence_events": 0,
        "boundary_candidate_total": 0,
        "tie_group_size_max": 0,
        "selected_candidate_total": 0,
        "contribution_accum": {
            metric: {
                "sum_contribution": 0.0,
                "sum_fused": 0.0,
                "count": 0,
                "min_contribution": math.inf,
                "max_contribution": -math.inf,
                "mean_share_sum": 0.0,
                "mean_share_count": 0,
            }
            for metric in combo
        },
        "_selected_records": [],
    }


def _finalize_group(group: dict[str, Any]) -> dict[str, Any]:
    distribution: dict[str, Any] = {}
    for metric, accum in group["contribution_accum"].items():
        count = accum["count"]
        sum_contrib = accum["sum_contribution"]
        sum_fused = accum["sum_fused"]
        if count == 0:
            distribution[metric] = {
                "selected_candidate_count": 0,
                "sum_contribution": 0.0,
                "mean_contribution": 0.0,
                "min_contribution": 0.0,
                "max_contribution": 0.0,
                "aggregate_share_of_selected_fusion": 0.0,
                "mean_candidate_share": None,
            }
            continue
        distribution[metric] = {
            "selected_candidate_count": count,
            "sum_contribution": sum_contrib,
            "mean_contribution": sum_contrib / count,
            "min_contribution": accum["min_contribution"],
            "max_contribution": accum["max_contribution"],
            "aggregate_share_of_selected_fusion": (
                sum_contrib / sum_fused if sum_fused > 0.0 else 0.0
            ),
            "mean_candidate_share": (
                accum["mean_share_sum"] / accum["mean_share_count"]
                if accum["mean_share_count"]
                else None
            ),
        }
    result = {key: value for key, value in group.items() if not key.startswith("_")}
    result["contribution_distribution"] = distribution
    return result


def build_group_statistics(entries: list[dict[str, Any]]) -> dict[str, Any]:
    """entries: 每项 {"case": canonical_case, "records": ranked_records, "decision": decision}。"""
    groups: dict[tuple[tuple[str, ...], str], dict[str, Any]] = {}
    combo_rollups: dict[tuple[str, ...], dict[str, Any]] = {}

    for entry in entries:
        case = entry["case"]
        records = entry["records"]
        decision = entry["decision"]
        combo = tuple(case["metrics"])
        labels = case.get("metric_labels", {})
        level = decision["conflict_level"]
        key = (combo, level)
        if key not in groups:
            groups[key] = _empty_group(combo, level, labels)
        group = groups[key]

        group["case_count"] += 1
        if level == "tie_truncation":
            group["tie_truncation_events"] += 1
        if decision["tie_group_size"] > 1:
            group["tie_occurrence_events"] += 1
        group["boundary_candidate_total"] += len(decision["boundary_candidate_ids"])
        group["tie_group_size_max"] = max(group["tie_group_size_max"], decision["tie_group_size"])
        group["selected_candidate_total"] += len(decision["selected_ids"])

        for record in records:
            if not record["is_selected"]:
                continue
            fused = float(record["fused_score"])
            for metric in combo:
                accum = group["contribution_accum"][metric]
                contribution = float(record["contributions"][metric])
                accum["sum_contribution"] += contribution
                accum["sum_fused"] += fused
                accum["count"] += 1
                accum["min_contribution"] = min(accum["min_contribution"], contribution)
                accum["max_contribution"] = max(accum["max_contribution"], contribution)
                if fused > 0.0:
                    accum["mean_share_sum"] += contribution / fused
                    accum["mean_share_count"] += 1

        if combo not in combo_rollups:
            combo_rollups[combo] = {
                "metric_combo": list(combo),
                "metric_combo_label": combo_label(combo, labels),
                "case_count": 0,
                "tie_truncation_events": 0,
                "tie_occurrence_events": 0,
                "boundary_candidate_total": 0,
                "selected_candidate_total": 0,
                "conflict_level_breakdown": {},
            }
        rollup = combo_rollups[combo]
        rollup["case_count"] += 1
        rollup["tie_truncation_events"] += int(level == "tie_truncation")
        rollup["tie_occurrence_events"] += int(decision["tie_group_size"] > 1)
        rollup["boundary_candidate_total"] += len(decision["boundary_candidate_ids"])
        rollup["selected_candidate_total"] += len(decision["selected_ids"])
        breakdown = rollup["conflict_level_breakdown"]
        breakdown[level] = breakdown.get(level, 0) + 1

    group_rows = [
        _finalize_group(groups[key])
        for key in sorted(groups, key=lambda item: (item[0], item[1]))
    ]
    rollup_rows = [combo_rollups[combo] for combo in sorted(combo_rollups)]
    return {
        "source": "engine trajectory records (same records exported to fusion_trajectory.csv / results/trajectory)",
        "group_dimensions": ["metric_combo", "conflict_level"],
        "conflict_levels": CONFLICT_LABELS,
        "groups_by_combo_conflict": group_rows,
        "groups_by_combo": rollup_rows,
    }


def statistics_csv_rows(statistics: dict[str, Any]) -> list[dict[str, Any]]:
    metric_columns = [
        metric
        for metric in METRIC_ORDER
        if any(metric in row["metric_combo"] for row in statistics["groups_by_combo_conflict"])
    ]
    rows: list[dict[str, Any]] = []
    for group in statistics["groups_by_combo_conflict"]:
        row: dict[str, Any] = {
            "metric_combo": "+".join(group["metric_combo"]),
            "metric_combo_label": group["metric_combo_label"],
            "conflict_level": group["conflict_level"],
            "conflict_label": group["conflict_label"],
            "case_count": group["case_count"],
            "tie_truncation_events": group["tie_truncation_events"],
            "tie_occurrence_events": group["tie_occurrence_events"],
            "boundary_candidate_total": group["boundary_candidate_total"],
            "tie_group_size_max": group["tie_group_size_max"],
            "selected_candidate_total": group["selected_candidate_total"],
        }
        for metric in metric_columns:
            dist = group["contribution_distribution"].get(metric)
            if dist is None:
                row[f"{metric}_aggregate_share"] = ""
                row[f"{metric}_mean_contribution"] = ""
                row[f"{metric}_sum_contribution"] = ""
            else:
                row[f"{metric}_aggregate_share"] = round(
                    dist["aggregate_share_of_selected_fusion"], 12
                )
                row[f"{metric}_mean_contribution"] = round(dist["mean_contribution"], 12)
                row[f"{metric}_sum_contribution"] = round(dist["sum_contribution"], 12)
        rows.append(row)
    return rows


STATISTICS_CSV_FIELDS = [
    "metric_combo",
    "metric_combo_label",
    "conflict_level",
    "conflict_label",
    "case_count",
    "tie_truncation_events",
    "tie_occurrence_events",
    "boundary_candidate_total",
    "tie_group_size_max",
    "selected_candidate_total",
]
