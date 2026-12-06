"""治理优先级评分与调整建议序列。"""

from typing import Any, Dict, List, Sequence

from .config import AnalysisConfig

ACTION_RETIRE = "retire"
ACTION_FIX_SIGNAL = "fix_signal"
ACTION_TUNE_THRESHOLD = "tune_threshold"
ACTION_MERGE_OR_RETIRE = "merge_or_retire"
ACTION_LOWER_SENSITIVITY = "lower_sensitivity"
ACTION_MONITOR = "monitor"


def _round6(value: float) -> float:
    return round(value, 6)


def build_priority(
    rule_ids: Sequence[str],
    coverage_total: Dict[str, Dict[str, Any]],
    redundancy: Dict[str, Any],
    over_trigger: Dict[str, Any],
    dead_rules: Dict[str, Any],
    window_ids: Sequence[str],
    config: AnalysisConfig,
) -> Dict[str, Any]:
    redundant_members: Dict[str, Dict[str, Any]] = {}
    for group in redundancy["redundant_groups"]:
        max_overlap = 0.0
        for pair in redundancy["redundant_pairs"]:
            if all(member in group["member_ids"] for member in pair["rules"]):
                max_overlap = max(max_overlap, pair["overlap"])
        for member in group["member_ids"]:
            redundant_members[member] = {
                "group": group,
                "group_max_overlap": max_overlap,
            }

    over_map = {
        item["rule_id"]: item for item in over_trigger["over_triggered"]
    }
    dead_map = {
        item["rule_id"]: item for item in dead_rules["never_triggered"]
    }

    suggestions: List[Dict[str, Any]] = []
    for rule_id in sorted(rule_ids):
        coverage_item = coverage_total[rule_id]
        coverage_gap = _round6(1.0 - coverage_item["coverage"])
        false_alarm = coverage_item["false_alarm_rate"]
        redundancy_value = redundant_members.get(
            rule_id, {}
        ).get("group_max_overlap", 0.0)
        over_value = (
            1.0 if rule_id in over_map else 0.0
        )
        dead_value = (
            1.0 if rule_id in dead_map else 0.0
        )

        score_parts = {
            "coverage_gap": _round6(
                config.weight_coverage_gap * coverage_gap
            ),
            "false_alarm": _round6(
                config.weight_false_alarm * false_alarm
            ),
            "redundancy": _round6(
                config.weight_redundancy * redundancy_value
            ),
            "over_trigger": _round6(
                config.weight_over_trigger * over_value
            ),
            "dead_rule": _round6(config.weight_dead * dead_value),
        }
        score = _round6(sum(score_parts.values()) / config.weight_sum())

        if rule_id in dead_map:
            if dead_map[rule_id]["classification"] == "undeterminable":
                action = ACTION_FIX_SIGNAL
                rationale = "信号采样不足导致规则无法判定，优先恢复采集链路"
            else:
                action = ACTION_RETIRE
                rationale = "信号完整但从未触发，规则逻辑疑似失效，建议停用或重写"
        elif rule_id in over_map:
            action = ACTION_LOWER_SENSITIVITY
            rationale = "触发频率超过声明上限且多数触发落在正常期，建议降低灵敏度"
        elif rule_id in redundant_members:
            group = redundant_members[rule_id]["group"]
            if rule_id in group["low_coverage_members"]:
                action = ACTION_MERGE_OR_RETIRE
                rationale = "冗余组内覆盖指标较低，建议合并后停用本规则"
            else:
                action = ACTION_TUNE_THRESHOLD
                rationale = "与其他规则高度重叠，建议调宽阈值或保留为主规则"
        elif coverage_gap > config.overlap_threshold:
            action = ACTION_TUNE_THRESHOLD
            rationale = "异常状态覆盖不足，建议放宽触发阈值以补齐关键异常"
        else:
            action = ACTION_MONITOR
            rationale = "指标处于可接受范围，维持观察"

        suggestions.append({
            "rule_id": rule_id,
            "point_id": coverage_item["point_id"],
            "window_ids": list(window_ids),
            "action": action,
            "priority_score": score,
            "score_components": score_parts,
            "inputs": {
                "coverage_gap": coverage_gap,
                "false_alarm_rate": false_alarm,
                "max_redundancy_overlap": redundancy_value,
                "over_triggered": rule_id in over_map,
                "never_triggered": rule_id in dead_map,
            },
            "rationale": rationale,
        })

    suggestions.sort(key=lambda item: (-item["priority_score"], item["rule_id"]))
    for rank, suggestion in enumerate(suggestions, start=1):
        suggestion["rank"] = rank
    return {
        "weights": {
            "coverage_gap": config.weight_coverage_gap,
            "false_alarm": config.weight_false_alarm,
            "redundancy": config.weight_redundancy,
            "over_trigger": config.weight_over_trigger,
            "dead_rule": config.weight_dead,
        },
        "suggestions": suggestions,
    }

