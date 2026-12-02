"""客户端预测器：逐逻辑时刻固定步长前瞻，并维护可直接索引的快照缓存。

时间语义（全项目统一）：
- 逻辑时刻为整数 tick，状态快照 ``S[t]`` 表示“积分完所有 ``tick <= t``
  的合法指令后”的关节角；
- 从 ``S[start-1] = 关卡初始角`` 出发，在 tick ``t`` 先应用该 tick 上的
  指令更新各关节的最新目标角（同一 tick 多条指令按 ``(tick, seq)`` 稳定
  排序后的顺序，后写覆盖），再对每个关节执行一次
  ``move_toward(current, target, step_deg)``；
- 每个 tick 都保存完整快照：各关节角度、已应用指令序号上界
  ``applied_seq_upper``、轨迹模式与空洞来源标记；快照以 tick 为键进入
  ``cache``，回滚时可直接取用任意确认时刻，无需重放全过程还原中间时刻。

丢包空洞（见 :mod:`robot_kernel.gaps`）期间，预测器不消费落在空洞内的
指令：短洞整段冻结并等待；长洞保持空洞前末位目标角继续固定步长补齐，
并做相邻快照残差闸门，超限则降级为冻结等待。
"""

from __future__ import annotations

from typing import Any

from . import constants as C
from .geometry import advance_angles
from .gaps import hole_tick_index


def _snapshot(
    tick: int,
    angles: dict[str, float],
    applied_seq_upper: int,
    mode: str,
    hole_id: str | None,
    fill_source: str | None,
) -> dict[str, Any]:
    return {
        "tick": tick,
        "angles": dict(angles),
        "applied_seq_upper": applied_seq_upper,
        "mode": mode,
        "hole_id": hole_id,
        "fill_source": fill_source,
    }


def predict_student(
    level: dict[str, Any],
    student_id: str,
    commands: list[dict[str, Any]],
    holes: list[dict[str, Any]],
) -> dict[str, Any]:
    """对单个学员执行逐时刻预测，返回 ``trajectory`` 列表与 ``cache`` 字典。"""
    start_tick = level["time_window"]["start_tick"]
    end_tick = level["time_window"]["end_tick"]
    step = float(level["step_deg"])
    residual_limit = float(level["residual_limit_deg"])
    joint_ids = [joint["id"] for joint in level["joints"]]
    init_angles = {joint["id"]: float(joint["init_deg"]) for joint in level["joints"]}

    commands_at_tick: dict[int, list[dict[str, Any]]] = {}
    for command in commands:
        commands_at_tick.setdefault(int(command["tick"]), []).append(command)

    hole_by_tick = hole_tick_index(holes)

    angles = dict(init_angles)
    targets = dict(init_angles)
    applied_seq_upper = 0

    trajectory: list[dict[str, Any]] = []
    cache: dict[int, dict[str, Any]] = {}
    tick = start_tick

    def emit(snapshot: dict[str, Any]) -> None:
        trajectory.append(snapshot)
        cache[snapshot["tick"]] = snapshot

    while tick <= end_tick:
        hole = hole_by_tick.get(tick)
        if hole is None:
            for command in commands_at_tick.get(tick, []):
                for joint_id, value in command["targets"].items():
                    targets[joint_id] = float(value)
                applied_seq_upper = max(applied_seq_upper, int(command["seq"]))
            angles = advance_angles(angles, targets, joint_ids, step)
            emit(
                _snapshot(
                    tick, angles, applied_seq_upper,
                    C.MODE_NORMAL, None, None,
                )
            )
            tick += 1
            continue

        # 进入一个空洞的起点：把整个空洞作为一段处理。
        hole_start = int(hole["start_tick"])
        hole_end = int(hole["end_tick"])
        entry_angles = dict(angles)
        entry_upper = applied_seq_upper

        # 候选补齐段：保持空洞前末位目标角，按固定步长推进。
        candidate_states: list[dict[str, float]] = []
        candidate = dict(entry_angles)
        previous = dict(entry_angles)
        max_adjacent_delta = 0.0
        for hole_tick in range(hole_start, hole_end + 1):
            candidate = advance_angles(candidate, targets, joint_ids, step)
            edge_delta = max(
                abs(candidate[joint_id] - previous[joint_id])
                for joint_id in joint_ids
            )
            max_adjacent_delta = max(max_adjacent_delta, edge_delta)
            candidate_states.append(dict(candidate))
            previous = dict(candidate)

        is_short = int(hole["length_ticks"]) <= int(hole["short_hole_max_length"])
        gate_passed = max_adjacent_delta <= residual_limit

        if is_short:
            mode = C.MODE_GAP_WAIT
            segment_states = [dict(entry_angles) for _ in range(hole_start, hole_end + 1)]
            hole["disposition"] = C.HOLE_WAITING
            hole["fill_source"] = None
            hole["adjacent_gate"] = {
                "checked": False,
                "max_adjacent_delta_deg": round(max_adjacent_delta, 12),
                "limit_deg": residual_limit,
                "passed": None,
                "note": "短洞策略为暂缓前瞻并保留等待标记，不执行补齐",
            }
            fill_source = None
        elif gate_passed:
            mode = C.MODE_GAP_FILL
            segment_states = candidate_states
            hole["disposition"] = C.HOLE_FILLED
            hole["fill_source"] = C.FILL_SOURCE_HOLD_LAST
            hole["adjacent_gate"] = {
                "checked": True,
                "max_adjacent_delta_deg": round(max_adjacent_delta, 12),
                "limit_deg": residual_limit,
                "passed": True,
                "note": "保持末位目标角补齐，相邻快照残差在残差上限内",
            }
            fill_source = C.FILL_SOURCE_HOLD_LAST
        else:
            mode = C.MODE_GAP_DOWNGRADED
            segment_states = [dict(entry_angles) for _ in range(hole_start, hole_end + 1)]
            hole["disposition"] = C.HOLE_DOWNGRADED
            hole["fill_source"] = None
            hole["adjacent_gate"] = {
                "checked": True,
                "max_adjacent_delta_deg": round(max_adjacent_delta, 12),
                "limit_deg": residual_limit,
                "passed": False,
                "note": "补齐段相邻快照残差超过残差上限，降级为等待而非强行预测",
            }
            fill_source = None

        for offset, hole_tick in enumerate(range(hole_start, hole_end + 1)):
            emit(
                _snapshot(
                    hole_tick,
                    segment_states[offset],
                    entry_upper,
                    mode,
                    hole["hole_id"],
                    fill_source,
                )
            )

        # 空洞结束后，外层状态落到段末状态；目标角仍为空洞前末位目标，
        # 直到空洞之后的正常 tick 上出现新指令。
        angles = dict(segment_states[-1])
        applied_seq_upper = entry_upper
        tick = hole_end + 1

    return {"trajectory": trajectory, "cache": cache}
