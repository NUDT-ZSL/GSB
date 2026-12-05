"""归因内核主编排：解析 → 校验 → 三区间切分 → 瓶颈排序 → 建议。"""

from pathlib import Path
from typing import Any

from .parser import (
    build_step_index,
    parse_device_specs,
    parse_events,
    parse_quotas,
    validate_events,
)
from .persistence import ReportStore, normalize_report
from .policy import build_suggestions, evaluate_quotas
from .ranking import (
    build_device_ranking,
    build_group_ranking,
    build_hotspot_windows,
    flag_device_steps,
    initial_group_flags,
)
from .reconcile import reconcile

REPORT_VERSION = "1.0"


def run_attribution(
    events_path: str | Path,
    quotas_path: str | Path,
    specs_path: str | Path,
    batch_id: str,
) -> dict[str, Any]:
    """对一批本地输入文件执行完整归因，返回结构化报告。"""
    events = parse_events(events_path)
    quotas = parse_quotas(quotas_path)
    specs = parse_device_specs(specs_path)

    index, groups, group_device_counts = build_step_index(events)
    structural_contradictions = validate_events(index)
    windows, breakdowns, contradictions = reconcile(
        index, structural_contradictions
    )

    flags, flag_records = flag_device_steps(breakdowns)
    hotspot_windows, hotspot_steps = build_hotspot_windows(flag_records, index)
    group_flags = initial_group_flags(hotspot_steps)
    quota_violations = evaluate_quotas(
        quotas, group_device_counts, group_flags
    )

    device_ranking = build_device_ranking(flags)
    group_ranking = build_group_ranking(
        breakdowns, group_flags, hotspot_windows
    )

    suggestions = build_suggestions(
        device_ranking,
        group_ranking,
        quota_violations,
        hotspot_windows,
        specs,
    )
    _assert_coverage(
        device_ranking, group_ranking, suggestions, contradictions
    )

    step_ids = sorted(
        {step_id for _, step_id in index},
        key=lambda value: (
            int(value.rsplit("-", 1)[-1])
            if value.rsplit("-", 1)[-1].isdigit()
            else value,
        ),
    )
    report = {
        "report_version": REPORT_VERSION,
        "batch_id": batch_id,
        "thresholds": {
            "tail_ratio": 1.5,
            "comm_spike_ratio": 1.5,
            "idle_ratio": 0.4,
        },
        "summary": {
            "group_count": len(groups),
            "device_count": len(
                set().union(*group_device_counts.values())
            ),
            "step_count": len(step_ids),
            "event_count": len(events),
            "bottleneck_count": len(device_ranking) + len(group_ranking),
            "contradiction_count": len(contradictions),
            "quota_violation_count": len(quota_violations),
            "hotspot_window_count": len(hotspot_windows),
            "suggestion_count": len(suggestions),
        },
        "step_windows": [window.to_dict() for window in windows],
        "device_step_breakdowns": [
            item.to_dict() for item in breakdowns
        ],
        "device_step_flags": [dict(item) for item in flag_records],
        "bottleneck_ranking": {
            "by_device": [dict(item) for item in device_ranking],
            "by_group": [dict(item) for item in group_ranking],
        },
        "quota_violations": [dict(item) for item in quota_violations],
        "comm_hotspot_windows": [dict(item) for item in hotspot_windows],
        "suggestions": [dict(item) for item in suggestions],
        "contradictions": [item.to_dict() for item in contradictions],
    }
    return report


def _assert_coverage(
    device_ranking: list[dict],
    group_ranking: list[dict],
    suggestions: list[dict],
    contradictions: list,
) -> None:
    marked = {
        ("device", item["object_id"]) for item in device_ranking
    } | {("group", item["object_id"]) for item in group_ranking}
    covered = {
        (item["scope"], item["object_id"]) for item in suggestions
    }
    if marked != covered:
        missing = sorted(marked - covered)
        extra = sorted(covered - marked)
        raise AssertionError(
            f"建议覆盖不完整，缺失={missing}，新增={extra}"
        )


def persist_report(report: dict, store_root: str | Path) -> Path:
    store = ReportStore(store_root)
    return store.save(report)


def load_report(batch_id: str, store_root: str | Path) -> dict:
    return ReportStore(store_root).load(batch_id)


def diff_reports(first: dict, second: dict) -> dict[str, Any]:
    """逐训练步比对两次运行，输出三区间、排序与建议的差异清单。"""
    first_norm = normalize_report(first)
    second_norm = normalize_report(second)
    differences: list[dict] = []

    first_steps = _index_breakdowns(first_norm)
    second_steps = _index_breakdowns(second_norm)
    all_keys = sorted(set(first_steps) | set(second_steps))
    for key in all_keys:
        left = first_steps.get(key)
        right = second_steps.get(key)
        if left != right:
            differences.append(
                {
                    "section": "device_step_breakdowns",
                    "key": list(key),
                    "first": left,
                    "second": right,
                }
            )

    for section in ("by_device", "by_group"):
        left = first_norm["bottleneck_ranking"][section]
        right = second_norm["bottleneck_ranking"][section]
        if left != right:
            differences.append(
                {
                    "section": f"bottleneck_ranking.{section}",
                    "first": left,
                    "second": right,
                }
            )

    for section in (
        "quota_violations",
        "comm_hotspot_windows",
        "suggestions",
        "contradictions",
    ):
        if first_norm[section] != second_norm[section]:
            differences.append(
                {
                    "section": section,
                    "first": first_norm[section],
                    "second": second_norm[section],
                }
            )

    return {
        "first_batch_id": first_norm["batch_id"],
        "second_batch_id": second_norm["batch_id"],
        "identical": not differences,
        "difference_count": len(differences),
        "differences": differences,
    }


def _index_breakdowns(report: dict) -> dict[tuple, dict]:
    return {
        (
            item["group_id"],
            item["step_id"],
            item["device_id"],
        ): item
        for item in report["device_step_breakdowns"]
    }
