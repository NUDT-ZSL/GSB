"""样本解析、三级索引与全部分析内核的编排。"""

from typing import Any, Dict, Optional, Tuple

from .config import AnalysisConfig
from .coverage import analyze_coverage
from .dead_rules import analyze_dead_rules
from .indexer import build_index, serialize_index
from .over_trigger import analyze_over_trigger
from .parser import (
    load_dataset,
    parse_rules,
    parse_signals,
    parse_status_periods,
    parse_triggers,
)
from .priority import build_priority
from .redundancy import analyze_redundancy
from .windowing import build_fixed_windows


def run_analysis(
    dataset: Dict[str, Any], config: Optional[AnalysisConfig] = None
) -> Dict[str, Any]:
    config = config or AnalysisConfig(
        window_seconds=int(dataset.get("window_seconds", 3600))
    )
    rules = parse_rules(dataset)
    triggers = parse_triggers(dataset)
    periods = parse_status_periods(dataset)
    signals = parse_signals(dataset)
    sample_interval = int(dataset.get("sample_interval_seconds", 300))

    window_count = (
        max(sample.ts for point in signals.values() for sample in point)
        // config.window_seconds
    ) + 1
    windows = build_fixed_windows(0, config.window_seconds, window_count)

    index_result = build_index(rules, triggers, windows, signals)
    serialized_index = serialize_index(index_result)

    rule_segments: Dict[str, Dict[str, Tuple[int, int]]] = {}
    rule_triggers: Dict[str, Dict[str, Tuple[int, int]]] = {}
    for rule in rules:
        rule_segments[rule.rule_id] = {}
        rule_triggers[rule.rule_id] = {}
        for window in windows:
            bucket = index_result["rule_index"][rule.rule_id].windows.get(
                window.window_id
            )
            rule_segments[rule.rule_id][window.window_id] = (
                list(bucket["segments"]) if bucket else []
            )
            rule_triggers[rule.rule_id][window.window_id] = (
                list(bucket["trigger_segments"]) if bucket else []
            )

    coverage = analyze_coverage(
        rules, rule_segments, rule_triggers, windows, periods
    )

    overall_segments = {
        rule.rule_id: [
            segment
            for window in windows
            for segment in rule_triggers[rule.rule_id][window.window_id]
        ]
        for rule in rules
    }
    redundancy = analyze_redundancy(
        [rule.rule_id for rule in rules],
        overall_segments,
        coverage["total"],
        config.overlap_threshold,
    )
    dead = analyze_dead_rules(
        rules, rule_segments, signals, windows, sample_interval, config
    )
    over = analyze_over_trigger(
        rules, rule_segments, rule_triggers, windows, periods, config
    )
    priority = build_priority(
        [rule.rule_id for rule in rules],
        coverage["total"],
        redundancy,
        over,
        dead,
        [window.window_id for window in windows],
        config,
    )

    return {
        "metadata": {
            "seed": dataset.get("seed"),
            "schema_version": dataset.get("schema_version"),
            "window_seconds": config.window_seconds,
            "sample_interval_seconds": sample_interval,
            "window_ids": [window.window_id for window in windows],
            "rule_count": len(rules),
            "trigger_record_count": len(triggers),
        },
        "config": config.__dict__,
        "index": serialized_index,
        "coverage": coverage,
        "redundancy": redundancy,
        "never_triggered": dead,
        "over_triggered": over,
        "priority": priority,
    }


def analyze_path(
    path: str, config: Optional[AnalysisConfig] = None
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    dataset = load_dataset(path)
    return run_analysis(dataset, config), dataset

