"""依据窗口统计把实例判为健康/降级/不健康，并给出阈值比较明细。"""

from __future__ import annotations

from typing import Any

from .config import Thresholds
from .model import GRADE_RANK, GRADE_LABEL_CN, GRADE_HEALTHY, GRADE_DEGRADED, GRADE_UNHEALTHY


def _grade_for_metric(value: float, boundaries: Any, *, higher_is_worse: bool = True) -> tuple[str, str]:
    deg = boundaries.degraded
    unh = boundaries.unhealthy
    if higher_is_worse:
        if value >= unh:
            return GRADE_UNHEALTHY, (
                f"{_fmt(value)} >= 不健康边界 {_fmt(unh)}"
                f"（同时 >= 降级边界 {_fmt(deg)}），触及不健康档"
            )
        if value >= deg:
            return GRADE_DEGRADED, (
                f"{_fmt(value)} >= 降级边界 {_fmt(deg)} 且 "
                f"{_fmt(value)} < 不健康边界 {_fmt(unh)}，触及降级档"
            )
        return GRADE_HEALTHY, (
            f"{_fmt(value)} < 降级边界 {_fmt(deg)}，未触及降级档"
        )
    raise ValueError("当前仅实现越大越严重的指标")


def _fmt(value: float) -> str:
    if isinstance(value, int) or float(value).is_integer():
        return str(int(value))
    return f"{float(value):.4f}".rstrip("0").rstrip(".")


def grade_window_stats(stats: dict[str, Any], thresholds: Thresholds) -> dict[str, Any]:
    """对单个窗口统计做三档定级，返回完整触发依据。"""
    cf = int(stats["consecutive_failures"])
    tr = float(stats["timeout_ratio"])

    cf_grade, cf_compare = _grade_for_metric(cf, thresholds.consecutive_failures)
    tr_grade, tr_compare = _grade_for_metric(tr, thresholds.timeout_ratio)

    metric_details = [
        {
            "metric": "consecutive_failures",
            "metric_cn": "窗内连续失败次数",
            "value": cf,
            "boundaries": {
                "degraded": thresholds.consecutive_failures.degraded,
                "unhealthy": thresholds.consecutive_failures.unhealthy,
            },
            "triggered_grade": cf_grade,
            "triggered_grade_cn": GRADE_LABEL_CN[cf_grade],
            "comparison": cf_compare,
        },
        {
            "metric": "timeout_ratio",
            "metric_cn": "窗内超时占比",
            "value": tr,
            "boundaries": {
                "degraded": thresholds.timeout_ratio.degraded,
                "unhealthy": thresholds.timeout_ratio.unhealthy,
            },
            "triggered_grade": tr_grade,
            "triggered_grade_cn": GRADE_LABEL_CN[tr_grade],
            "comparison": tr_compare,
        },
    ]

    # 同时触及不同档边界时按更严重档定级（rank 最小者）。
    final_grade = min((cf_grade, tr_grade), key=lambda g: GRADE_RANK[g])
    decisive = [d["metric"] for d in metric_details if d["triggered_grade"] == final_grade]

    basis: list[str] = []
    for detail in metric_details:
        if detail["triggered_grade"] != GRADE_HEALTHY:
            basis.append(
                f"{detail['metric_cn']}={_fmt(detail['value'])}：{detail['comparison']}"
            )
    if not basis:
        basis.append("连续失败次数与超时占比均低于降级边界，判定健康")

    if cf_grade != tr_grade and final_grade != GRADE_HEALTHY:
        rule_note = (
            f"两项指标分别触及 {GRADE_LABEL_CN[cf_grade]} 与 "
            f"{GRADE_LABEL_CN[tr_grade]}，按更严重档定级为 {GRADE_LABEL_CN[final_grade]}"
        )
    else:
        rule_note = f"两项指标综合定级为 {GRADE_LABEL_CN[final_grade]}"
    basis.append(rule_note)

    return {
        "grade": final_grade,
        "grade_cn": GRADE_LABEL_CN[final_grade],
        "grade_rank": GRADE_RANK[final_grade],
        "threshold_version": thresholds.version,
        "metric_details": metric_details,
        "trigger_basis": basis,
        "decisive_metrics": decisive,
    }


def grade_window_result(window_result: dict[str, Any], config) -> dict[str, Any]:
    """给一条逐时刻窗口结果附加主分级（使用评估时刻生效参数）。"""
    eval_time = window_result["eval_time"]
    active = config.resolve(eval_time)
    grading = grade_window_stats(window_result["window"], active)
    # 分段统计各自按变更前后参数复算分级，供解释与验收核对。
    segment_grades = []
    for segment in window_result["boundaries"]["segments"]:
        regime = next(
            (r for r in config.regimes if r.version == segment["threshold_version"]),
            active,
        )
        segment_grades.append({
            "threshold_version": segment["threshold_version"],
            "time_range_iso": segment["time_range_iso"],
            **grade_window_stats(segment["stats"], regime),
        })
    return {
        "instance_id": window_result["instance_id"],
        "eval_time": eval_time,
        "eval_iso": window_result["eval_iso"],
        **grading,
        "segment_grades": segment_grades,
    }


def build_grade_series(graded: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    series: dict[str, list[dict[str, Any]]] = {}
    for item in graded:
        series.setdefault(item["instance_id"], []).append({
            "eval_time": item["eval_time"],
            "eval_iso": item["eval_iso"],
            "grade": item["grade"],
            "grade_rank": item["grade_rank"],
            "threshold_version": item["threshold_version"],
        })
    for values in series.values():
        values.sort(key=lambda g: g["eval_time"])
    return series


def latest_grade_at(series: list[dict[str, Any]], at_time: int) -> dict[str, Any] | None:
    candidate = None
    for point in series:
        if point["eval_time"] <= at_time:
            candidate = point
        else:
            break
    return candidate
