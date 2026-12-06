"""过度触发规则识别与区分度指标。"""

from typing import Any, Dict, List, Sequence, Tuple

from .config import AnalysisConfig
from .models import ABNORMAL, NORMAL, Rule, StatusPeriod, Window
from .segments import label_at, min_gap


def analyze_over_trigger(
    rules: Sequence[Rule],
    rule_segments: Dict[str, Dict[str, List[Tuple[int, int]]]],
    rule_triggers: Dict[str, Dict[str, List[Tuple[int, int]]]],
    windows: Sequence[Window],
    periods: Sequence[StatusPeriod],
    config: AnalysisConfig,
) -> Dict[str, Any]:
    period_tuples = [
        (period.label, period.start_ts, period.end_ts) for period in periods
    ]
    findings: List[Dict[str, Any]] = []
    for rule in rules:
        limit = (
            rule.max_triggers
            if rule.max_triggers is not None
            else config.max_trigger_frequency
        )
        per_window: List[Dict[str, Any]] = []
        all_starts: List[int] = []
        total_status_distribution: Dict[str, int] = {ABNORMAL: 0, NORMAL: 0}
        violated = False
        for window in windows:
            segments = rule_segments.get(rule.rule_id, {}).get(
                window.window_id, []
            )
            count = len(segments)
            window_triggers = rule_triggers.get(rule.rule_id, {}).get(
                window.window_id, []
            )
            all_starts.extend(start for start, _ in window_triggers)
            abnormal_count = sum(
                1 for start, _ in window_triggers
                if label_at(start, period_tuples) == ABNORMAL
            )
            normal_count = sum(
                1 for start, _ in window_triggers
                if label_at(start, period_tuples) == NORMAL
            )
            total_status_distribution[ABNORMAL] += abnormal_count
            total_status_distribution[NORMAL] += normal_count
            if count > limit:
                violated = True
            per_window.append({
                "window_id": window.window_id,
                "trigger_count": count,
                "limit": limit,
                "exceeds_limit": count > limit,
                "status_distribution": {
                    ABNORMAL: abnormal_count,
                    NORMAL: normal_count,
                },
            })
        if not violated:
            continue
        total_count = sum(item["trigger_count"] for item in per_window)
        findings.append({
            "rule_id": rule.rule_id,
            "point_id": rule.point_id,
            "declared_limit": limit,
            "total_trigger_count": total_count,
            "min_interval_seconds": min_gap(all_starts),
            "status_distribution": total_status_distribution,
            "by_window": per_window,
        })
    findings.sort(key=lambda item: item["rule_id"])
    return {
        "default_max_trigger_frequency": config.max_trigger_frequency,
        "over_triggered": findings,
    }

