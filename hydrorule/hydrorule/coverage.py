"""逐规则、逐窗口的状态覆盖与误报分析。"""

from typing import Any, Dict, List, Sequence, Tuple

from .models import ABNORMAL, NORMAL, Rule, StatusPeriod, Window
from .segments import clip, label_at, merge, split_by_labels, total_duration


def _period_tuples(periods: Sequence[StatusPeriod]) -> List[Tuple[str, int, int]]:
    return [(period.label, period.start_ts, period.end_ts) for period in periods]


def _window_status_duration(
    window: Window, label: str, periods: Sequence[StatusPeriod]
) -> int:
    period_tuples = _period_tuples(periods)
    parts = [
        (max(window.start_ts, start), min(window.end_ts, end))
        for item_label, start, end in period_tuples
        if item_label == label
    ]
    return total_duration(clip(parts, window.start_ts, window.end_ts))


def _round6(value: float) -> float:
    return round(value, 6)


def analyze_coverage(
    rules: Sequence[Rule],
    rule_segments: Dict[str, Dict[str, List[Tuple[int, int]]]],
    rule_triggers: Dict[str, Dict[str, List[Tuple[int, int]]]],
    windows: Sequence[Window],
    periods: Sequence[StatusPeriod],
) -> Dict[str, Any]:
    """返回逐窗口与汇总的覆盖指标。

    覆盖率 = 异常状态期内被触发覆盖的时长 / 异常状态总时长；
    误报率 = 正常状态期内的触发时长 / 触发总时长。
    """
    period_tuples = _period_tuples(periods)
    result: Dict[str, Any] = {"by_window": {}, "total": {}}

    for window in windows:
        window_payload = {}
        abnormal_window_duration = _window_status_duration(window, ABNORMAL, periods)
        normal_window_duration = _window_status_duration(window, NORMAL, periods)
        for rule in rules:
            segments = rule_segments.get(rule.rule_id, {}).get(
                window.window_id, []
            )
            window_triggers = rule_triggers.get(rule.rule_id, {}).get(
                window.window_id, []
            )
            raw_segments = clip(
                segments,
                window.start_ts,
                window.end_ts,
            )
            segments = merge(raw_segments)
            label_parts = split_by_labels(segments, period_tuples)
            abnormal_parts = label_parts.get(ABNORMAL, [])
            normal_parts = label_parts.get(NORMAL, [])
            abnormal_covered = total_duration(abnormal_parts)
            normal_covered = total_duration(normal_parts)
            triggered_total = abnormal_covered + normal_covered
            abnormal_trigger_count = sum(
                1 for start, _ in window_triggers
                if label_at(start, period_tuples) == ABNORMAL
            )
            normal_trigger_count = sum(
                1 for start, _ in window_triggers
                if label_at(start, period_tuples) == NORMAL
            )

            coverage = (
                abnormal_covered / abnormal_window_duration
                if abnormal_window_duration else 0.0
            )
            false_alarm_rate = (
                normal_covered / triggered_total if triggered_total else 0.0
            )
            window_payload[rule.rule_id] = {
                "window_id": window.window_id,
                "point_id": rule.point_id,
                "trigger_count": len(window_triggers),
                "abnormal_trigger_count": abnormal_trigger_count,
                "normal_trigger_count": normal_trigger_count,
                "abnormal_covered_seconds": abnormal_covered,
                "normal_covered_seconds": normal_covered,
                "abnormal_status_seconds": abnormal_window_duration,
                "normal_status_seconds": normal_window_duration,
                "triggered_seconds": triggered_total,
                "coverage": _round6(coverage),
                "false_alarm_rate": _round6(false_alarm_rate),
            }
        result["by_window"][window.window_id] = window_payload

    for rule in rules:
        total_abnormal_status = sum(
            _window_status_duration(window, ABNORMAL, periods) for window in windows
        )
        total_normal_status = sum(
            _window_status_duration(window, NORMAL, periods) for window in windows
        )
        total_abnormal_covered = sum(
            result["by_window"][window.window_id][rule.rule_id][
                "abnormal_covered_seconds"
            ]
            for window in windows
        )
        total_normal_covered = sum(
            result["by_window"][window.window_id][rule.rule_id][
                "normal_covered_seconds"
            ]
            for window in windows
        )
        total_trigger_count = sum(
            result["by_window"][window.window_id][rule.rule_id]["trigger_count"]
            for window in windows
        )
        total_abnormal_count = sum(
            result["by_window"][window.window_id][rule.rule_id][
                "abnormal_trigger_count"
            ]
            for window in windows
        )
        total_normal_count = sum(
            result["by_window"][window.window_id][rule.rule_id][
                "normal_trigger_count"
            ]
            for window in windows
        )
        triggered_total = total_abnormal_covered + total_normal_covered
        coverage = (
            total_abnormal_covered / total_abnormal_status
            if total_abnormal_status else 0.0
        )
        false_alarm_rate = (
            total_normal_covered / triggered_total if triggered_total else 0.0
        )
        result["total"][rule.rule_id] = {
            "point_id": rule.point_id,
            "window_ids": [window.window_id for window in windows],
            "trigger_count": total_trigger_count,
            "abnormal_trigger_count": total_abnormal_count,
            "normal_trigger_count": total_normal_count,
            "abnormal_covered_seconds": total_abnormal_covered,
            "normal_covered_seconds": total_normal_covered,
            "abnormal_status_seconds": total_abnormal_status,
            "normal_status_seconds": total_normal_status,
            "triggered_seconds": triggered_total,
            "coverage": _round6(coverage),
            "false_alarm_rate": _round6(false_alarm_rate),
        }
    return result

