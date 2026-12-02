"""丢包输入空洞的构建与处置策略。

网络事件中的 ``loss_interval`` 表示学员在一段连续逻辑时刻内的指令包丢失；
同一学员相互重叠或首尾相接的丢包区间合并为一个输入空洞。空洞长度按
包含端点的 tick 数计算（``end-start+1``）。

处置策略（关卡 ``gap_policy`` 声明）：
- 长度 <= ``short_hole_max_length``：短洞，暂缓该学员前瞻，轨迹保持空洞
  起点前状态并打 ``gap_wait`` 等待标记；
- 长度超过阈值：长洞，按“保持末位目标角”继续固定步长推进并打
  ``gap_fill`` / ``hold_last_target`` 补齐来源标记；
- 补齐候选段相邻快照的最大单关节步长（即相邻快照间预测残差）若超过关卡
  ``residual_limit_deg``，则不强行预测，整段降级为等待
  （``gap_downgraded_wait``）。
"""

from __future__ import annotations

from typing import Any

from . import constants as C


def build_holes(
    network: dict[str, Any],
    student_id: str,
    start_tick: int,
    end_tick: int,
    short_max_length: int,
) -> list[dict[str, Any]]:
    """从网络事件构造某学员的合并空洞列表（按起点排序，字段顺序固定）。"""
    intervals: list[tuple[int, int, str]] = []
    for event in network.get("events", []):
        if not isinstance(event, dict):
            continue
        if event.get("type") != "loss_interval":
            continue
        if event.get("student_id") != student_id:
            continue
        raw_start = int(event["start_tick"])
        raw_end = int(event["end_tick"])
        if raw_start > raw_end:
            raw_start, raw_end = raw_end, raw_start
        clipped_start = max(start_tick, raw_start)
        clipped_end = min(end_tick, raw_end)
        if clipped_start > clipped_end:
            continue
        event_id = str(event.get("id", f"loss-{student_id}-{len(intervals)}"))
        intervals.append((clipped_start, clipped_end, event_id))

    intervals.sort(key=lambda item: (item[0], item[1]))
    merged: list[dict[str, Any]] = []
    for hole_start, hole_end, event_id in intervals:
        if merged and hole_start <= merged[-1]["end_tick"] + 1:
            current = merged[-1]
            current["end_tick"] = max(current["end_tick"], hole_end)
            if event_id not in current["source_event_ids"]:
                current["source_event_ids"].append(event_id)
        else:
            merged.append(
                {
                    "hole_id": f"hole-{student_id}-{len(merged) + 1}",
                    "student_id": student_id,
                    "start_tick": hole_start,
                    "end_tick": hole_end,
                    "length_ticks": hole_end - hole_start + 1,
                    "source_event_ids": [event_id],
                }
            )

    for hole in merged:
        length = hole["length_ticks"]
        if length <= short_max_length:
            hole["policy"] = "wait_short"
            hole["disposition"] = C.HOLE_WAITING
            hole["fill_source"] = None
        else:
            hole["policy"] = "fill_hold_last"
            hole["disposition"] = C.HOLE_FILLED
            hole["fill_source"] = C.FILL_SOURCE_HOLD_LAST
        hole["short_hole_max_length"] = short_max_length
        hole["adjacent_gate"] = {
            "checked": False,
            "max_adjacent_delta_deg": None,
            "limit_deg": None,
            "passed": None,
            "note": "短洞直接等待，不执行补齐残差闸门",
        }
    return merged


def hole_tick_index(holes: list[dict[str, Any]]) -> dict[int, dict[str, Any]]:
    """返回 tick -> 所属空洞 的直接索引。"""
    index: dict[int, dict[str, Any]] = {}
    for hole in holes:
        for tick in range(hole["start_tick"], hole["end_tick"] + 1):
            index[tick] = hole
    return index
