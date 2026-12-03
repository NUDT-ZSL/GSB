"""独立滞回参考实现。

本模块不导入也不调用 ``classifier``，仅复用相同的窗口统计数据结构与
``config`` 中的阈值常量，用一份独立编写的状态机重新产出逐节点逐时刻分级，
并独立叠加探测预算规则。随后与被测实现逐时刻比对。
"""

from __future__ import annotations

from . import config
from .models import NodeSpec
from .windowing import WindowStat


def _hysteresis_step(previous: str, streak: int, ratio: float) -> str:
    """独立实现的三档滞回转移（与 classifier.next_state 语义相同、代码独立）。"""
    hit_remove = streak >= config.REMOVE_ENTER_STREAK or ratio >= config.REMOVE_ENTER_RATIO
    hit_degrade = (streak >= config.DEGRADE_ENTER_STREAK
                   or ratio >= config.DEGRADE_ENTER_RATIO)

    if previous == config.HEALTHY:
        if hit_remove:
            return config.REMOVED
        if hit_degrade:
            return config.DEGRADED
        return config.HEALTHY

    if previous == config.DEGRADED:
        if hit_remove:
            return config.REMOVED
        if (streak <= config.DEGRADE_RECOVER_STREAK
                and ratio <= config.DEGRADE_RECOVER_RATIO):
            return config.HEALTHY
        return config.DEGRADED

    if (streak <= config.REMOVE_RECOVER_STREAK
            and ratio <= config.REMOVE_RECOVER_RATIO):
        return config.HEALTHY
    return config.REMOVED


def reference_hysteresis_series(windows: list[WindowStat]) -> list[str]:
    """纯阈值滞回分级序列（不含预算强制摘除）。"""
    series: list[str] = []
    previous = config.HEALTHY
    for window in windows:
        previous = _hysteresis_step(
            previous, window.consecutive_failures, window.timeout_ratio)
        series.append(previous)
    return series


def reference_full_series(node: NodeSpec, windows: list[WindowStat],
                          probe_counts_by_tick: dict[int, int],
                          scheduled_counts_by_tick: dict[int, int]) -> list[str]:
    """独立叠加预算裁决：预算耗尽即强制摘除并保持摘除，不调用被测逻辑。"""
    series: list[str] = []
    previous = config.HEALTHY
    used = 0
    budget_removed = False
    for window in windows:
        used += probe_counts_by_tick.get(window.tick, 0)
        scheduled_remaining = sum(
            count for tick, count in scheduled_counts_by_tick.items()
            if tick > window.tick)
        if budget_removed:
            state = config.REMOVED
        elif node.probe_budget - used <= 0 and scheduled_remaining > 0:
            budget_removed = True
            state = config.REMOVED
        else:
            state = _hysteresis_step(
                previous, window.consecutive_failures, window.timeout_ratio)
        series.append(state)
        previous = state
    return series


def compare_with_implementation(nodes: list[NodeSpec],
                                windows_by_node: dict[str, list[WindowStat]],
                                classifications: dict,
                                probe_counts: dict[str, dict[int, int]],
                                scheduled_counts: dict[str, dict[int, int]]) -> dict:
    """逐时刻比对被测实现与参考序列，报告首个不一致的节点/时刻/两侧统计值。"""
    mismatches: list[dict] = []
    first_mismatch = None
    compared_ticks = 0
    for node in nodes:
        windows = windows_by_node[node.node_id]
        reference_series = reference_full_series(
            node, windows, probe_counts[node.node_id],
            scheduled_counts[node.node_id])
        tested_series = classifications[node.node_id]
        for index, window in enumerate(windows):
            compared_ticks += 1
            tested = tested_series[index]
            reference_state = reference_series[index]
            if tested.state != reference_state:
                entry = {
                    "node_id": node.node_id,
                    "tick": window.tick,
                    "tested_state": tested.state,
                    "reference_state": reference_state,
                    "tested_window_stats": {
                        "consecutive_failures": tested.consecutive_failures,
                        "timeout_ratio": tested.timeout_ratio,
                        "timeout_count": tested.timeout_count,
                        "samples": tested.samples,
                    },
                    "reference_window_stats": {
                        "consecutive_failures": window.consecutive_failures,
                        "timeout_ratio": window.timeout_ratio,
                        "timeout_count": window.timeout_count,
                        "samples": window.samples,
                    },
                }
                mismatches.append(entry)
                if first_mismatch is None:
                    first_mismatch = entry
    return {
        "nodes": len(nodes),
        "compared_ticks": compared_ticks,
        "mismatch_count": len(mismatches),
        "first_mismatch": first_mismatch,
        "all_mismatches": mismatches,
        "identical": not mismatches,
    }
