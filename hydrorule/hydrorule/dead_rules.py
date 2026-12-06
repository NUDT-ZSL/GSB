"""触发次数为零规则的信号完整度核查与二分类。"""

from typing import Any, Dict, List, Sequence, Tuple

from .config import AnalysisConfig
from .models import Rule, Sample, Window


def signal_stats(
    point_id: str,
    samples: Sequence[Sample],
    window: Window,
    sample_interval: int,
) -> Dict[str, Any]:
    in_window = [sample for sample in samples if window.contains(sample.ts)]
    expected = max(1, (window.end_ts - window.start_ts) // sample_interval)
    actual = len(in_window)
    valid = sum(1 for sample in in_window if sample.value is not None)
    completeness = actual / expected
    valid_ratio = valid / actual if actual else 0.0
    return {
        "point_id": point_id,
        "window_id": window.window_id,
        "expected_samples": expected,
        "actual_samples": actual,
        "valid_samples": valid,
        "completeness": round(completeness, 6),
        "valid_ratio": round(valid_ratio, 6),
    }


def analyze_dead_rules(
    rules: Sequence[Rule],
    rule_segments: Dict[str, Dict[str, List[Tuple[int, int]]]],
    signals: Dict[str, List[Sample]],
    windows: Sequence[Window],
    sample_interval: int,
    config: AnalysisConfig,
) -> Dict[str, Any]:
    never_triggered: List[Dict[str, Any]] = []
    for rule in rules:
        total_triggers = sum(
            len(rule_segments.get(rule.rule_id, {}).get(window.window_id, []))
            for window in windows
        )
        if total_triggers != 0:
            continue
        window_stats = [
            signal_stats(rule.point_id, signals.get(rule.point_id, []),
                         window, sample_interval)
            for window in windows
        ]
        insufficient_signal = any(
            stats["completeness"] < config.completeness_threshold
            or stats["valid_ratio"] < config.valid_ratio_threshold
            for stats in window_stats
        )
        classification = (
            "undeterminable" if insufficient_signal else "dead_logic"
        )
        never_triggered.append({
            "rule_id": rule.rule_id,
            "point_id": rule.point_id,
            "classification": classification,
            "reason": (
                "信号采样完整度或有效值比例低于阈值，无法判定规则逻辑"
                if insufficient_signal
                else "信号完整且有效值充足，但规则在分析窗口内从未触发"
            ),
            "thresholds": {
                "completeness": config.completeness_threshold,
                "valid_ratio": config.valid_ratio_threshold,
            },
            "window_signal_stats": window_stats,
        })
    never_triggered.sort(key=lambda item: item["rule_id"])
    return {
        "completeness_threshold": config.completeness_threshold,
        "valid_ratio_threshold": config.valid_ratio_threshold,
        "never_triggered": never_triggered,
    }

