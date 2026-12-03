"""不对称滞回三档分级器（被测实现）。

状态转移规则（进入边界严格高于恢复边界）：
- HEALTHY   -> DEGRADED：streak>=3 或 timeout_ratio>=0.40
- DEGRADED  -> REMOVED ：streak>=5 或 timeout_ratio>=0.70
- DEGRADED  -> HEALTHY ：streak<=1 且 timeout_ratio<=0.25
- REMOVED   -> HEALTHY ：streak<=1 且 timeout_ratio<=0.30
其余情况维持原档（滞回带内不抖动）。
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

from . import config
from .models import NodeSpec
from .windowing import WindowStat


@dataclass
class Classification:
    node_id: str
    tick: int
    state: str
    previous_state: str
    consecutive_failures: int
    timeout_ratio: float
    timeout_count: int
    samples: int
    triggered_rule: str
    cause: str
    budget_balance: int
    forced_by_budget: bool
    comparisons: dict

    def to_dict(self) -> dict:
        return asdict(self)


def threshold_comparison(stat: WindowStat) -> dict:
    """显式输出每个阈值的实际值、边界与是否越界，以及滞回区间上下界。"""
    bands = config.hysteresis_bands()
    return {
        "window_stats": {
            "consecutive_failures": stat.consecutive_failures,
            "timeout_ratio": stat.timeout_ratio,
            "timeout_count": stat.timeout_count,
            "samples": stat.samples,
            "window_start": stat.window_start,
            "window_end": stat.window_end,
        },
        "degrade_enter": {
            "streak_actual": stat.consecutive_failures,
            "streak_bound": config.DEGRADE_ENTER_STREAK,
            "streak_hit": stat.consecutive_failures >= config.DEGRADE_ENTER_STREAK,
            "ratio_actual": stat.timeout_ratio,
            "ratio_bound": config.DEGRADE_ENTER_RATIO,
            "ratio_hit": stat.timeout_ratio >= config.DEGRADE_ENTER_RATIO,
        },
        "degrade_recover": {
            "streak_actual": stat.consecutive_failures,
            "streak_bound": config.DEGRADE_RECOVER_STREAK,
            "streak_ok": stat.consecutive_failures <= config.DEGRADE_RECOVER_STREAK,
            "ratio_actual": stat.timeout_ratio,
            "ratio_bound": config.DEGRADE_RECOVER_RATIO,
            "ratio_ok": stat.timeout_ratio <= config.DEGRADE_RECOVER_RATIO,
        },
        "remove_enter": {
            "streak_actual": stat.consecutive_failures,
            "streak_bound": config.REMOVE_ENTER_STREAK,
            "streak_hit": stat.consecutive_failures >= config.REMOVE_ENTER_STREAK,
            "ratio_actual": stat.timeout_ratio,
            "ratio_bound": config.REMOVE_ENTER_RATIO,
            "ratio_hit": stat.timeout_ratio >= config.REMOVE_ENTER_RATIO,
        },
        "remove_recover": {
            "streak_actual": stat.consecutive_failures,
            "streak_bound": config.REMOVE_RECOVER_STREAK,
            "streak_ok": stat.consecutive_failures <= config.REMOVE_RECOVER_STREAK,
            "ratio_actual": stat.timeout_ratio,
            "ratio_bound": config.REMOVE_RECOVER_RATIO,
            "ratio_ok": stat.timeout_ratio <= config.REMOVE_RECOVER_RATIO,
        },
        "hysteresis_bands": bands,
    }


def next_state(previous: str, stat: WindowStat) -> tuple[str, str]:
    """纯阈值滞回状态转移，返回（新状态, 触发规则描述）。"""
    streak = stat.consecutive_failures
    ratio = stat.timeout_ratio

    if previous == config.HEALTHY:
        if streak >= config.REMOVE_ENTER_STREAK or ratio >= config.REMOVE_ENTER_RATIO:
            return config.REMOVED, "healthy->remove: enter boundary crossed"
        if streak >= config.DEGRADE_ENTER_STREAK or ratio >= config.DEGRADE_ENTER_RATIO:
            return config.DEGRADED, "healthy->degrade: enter boundary crossed"
        return config.HEALTHY, "healthy: below enter boundary"

    if previous == config.DEGRADED:
        if streak >= config.REMOVE_ENTER_STREAK or ratio >= config.REMOVE_ENTER_RATIO:
            return config.REMOVED, "degrade->remove: enter boundary crossed"
        if streak <= config.DEGRADE_RECOVER_STREAK and ratio <= config.DEGRADE_RECOVER_RATIO:
            return config.HEALTHY, "degrade->healthy: below recover boundary"
        return config.DEGRADED, "degrade: held inside hysteresis band"

    # REMOVED：恢复只允许发生在摘除档滞回恢复边界之下
    if streak <= config.REMOVE_RECOVER_STREAK and ratio <= config.REMOVE_RECOVER_RATIO:
        return config.HEALTHY, "remove->healthy: below remove recover boundary"
    return config.REMOVED, "removed: above recover boundary, stay removed"


def classify_node(node: NodeSpec, windows: list[WindowStat],
                  probe_counts_by_tick: dict[int, int],
                  scheduled_counts_by_tick: dict[int, int]) -> list[Classification]:
    """逐时刻分级，叠加探测预算：预算耗尽时刻强制摘除且不可恢复。"""
    results: list[Classification] = []
    previous = config.HEALTHY
    used = 0
    budget_removed = False

    for stat in windows:
        used += probe_counts_by_tick.get(stat.tick, 0)
        balance = node.probe_budget - used
        comparisons = threshold_comparison(stat)
        scheduled_remaining = sum(
            count for tick, count in scheduled_counts_by_tick.items()
            if tick > stat.tick)

        if budget_removed:
            state, rule, cause, forced = (
                config.REMOVED,
                "budget-exhausted node stays removed",
                config.CAUSE_BUDGET,
                True,
            )
        elif balance <= 0 and scheduled_remaining > 0:
            budget_removed = True
            state, rule, cause, forced = (
                config.REMOVED,
                "probe budget exhausted while scheduled probes remain -> forced removal",
                config.CAUSE_BUDGET,
                True,
            )
        else:
            state, rule = next_state(previous, stat)
            cause = config.CAUSE_THRESHOLD
            forced = False

        results.append(Classification(
            node_id=node.node_id,
            tick=stat.tick,
            state=state,
            previous_state=previous,
            consecutive_failures=stat.consecutive_failures,
            timeout_ratio=stat.timeout_ratio,
            timeout_count=stat.timeout_count,
            samples=stat.samples,
            triggered_rule=rule,
            cause=cause,
            budget_balance=balance,
            forced_by_budget=forced,
            comparisons=comparisons,
        ))
        previous = state
    return results


def classify_all(nodes: list[NodeSpec],
                 windows_by_node: dict[str, list[WindowStat]],
                 probe_counts: dict[str, dict[int, int]],
                 scheduled_counts: dict[str, dict[int, int]]) -> dict[str, list[Classification]]:
    return {
        node.node_id: classify_node(
            node, windows_by_node[node.node_id], probe_counts[node.node_id],
            scheduled_counts[node.node_id])
        for node in nodes
    }
