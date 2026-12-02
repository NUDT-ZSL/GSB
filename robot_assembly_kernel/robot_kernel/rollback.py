"""回滚与重演。

两类产物：

1. ``replay_full``：把学员最早的权威状态（关卡起始锚点，即时间窗起点的
   初始姿态/首张权威快照同刻状态）作为回滚点，重放该学员**全部已接受合法
   指令**，得到逐逻辑时刻的重演轨迹。它是教师端用于与服务端权威轨迹做
   一致性核对的“回滚重演后的权威状态”。
2. ``build_rollback_ledger``：按网络事件中快照到达时刻顺序处理每张权威
   快照。若快照确认时刻早于到达时刻（客户端当前预测时刻），则回滚到该
   确认时刻的权威角度，直接以该权威快照为段首状态（从可索引缓存/输入
   快照取用，不重放全过程还原），重放 ``(confirm_tick, arrival_tick]``
   内所有已发出未确认的合法指令，并在段内与同刻权威快照比对、执行
   E_REPLAY 闸门。段重演在独立结构中完成，不写回、不污染更早时刻已
   确认的快照。
"""

from __future__ import annotations

from typing import Any

from . import constants as C
from .geometry import advance_angles, max_abs_diff


def _initial_targets(level: dict[str, Any]) -> dict[str, float]:
    return {joint["id"]: float(joint["init_deg"]) for joint in level["joints"]}


def _joint_ids(level: dict[str, Any]) -> list[str]:
    return [joint["id"] for joint in level["joints"]]


def _commands_at(
    commands: list[dict[str, Any]], tick: int
) -> list[dict[str, Any]]:
    return [command for command in commands if int(command["tick"]) == tick]


def replay_full(
    level: dict[str, Any], commands: list[dict[str, Any]]
) -> dict[str, Any]:
    """从关卡初始姿态重放全部合法指令，产出完整重演轨迹与 tick 缓存。"""
    start_tick = level["time_window"]["start_tick"]
    end_tick = level["time_window"]["end_tick"]
    step = float(level["step_deg"])
    joint_ids = _joint_ids(level)

    angles = _initial_targets(level)
    targets = dict(angles)
    applied_seq_upper = 0
    trajectory: list[dict[str, Any]] = []
    cache: dict[int, dict[str, Any]] = {}

    for tick in range(start_tick, end_tick + 1):
        for command in _commands_at(commands, tick):
            for joint_id, value in command["targets"].items():
                targets[joint_id] = float(value)
            applied_seq_upper = max(applied_seq_upper, int(command["seq"]))
        angles = advance_angles(angles, targets, joint_ids, step)
        snapshot = {
            "tick": tick,
            "angles": dict(angles),
            "applied_seq_upper": applied_seq_upper,
            "source": "replay_full_from_initial_authority",
        }
        trajectory.append(snapshot)
        cache[tick] = snapshot

    return {"trajectory": trajectory, "cache": cache}


def effective_targets_at(
    level: dict[str, Any],
    commands: list[dict[str, Any]],
    through_tick: int,
) -> dict[str, float]:
    """重建 ``through_tick`` 时刻（含）各关节的最新指令目标角。

    用于段重演时恢复运动方向上下文；段首角度本身始终取自权威快照。
    """
    targets = _initial_targets(level)
    for command in sorted(commands, key=lambda item: (int(item["tick"]), int(item["seq"]))):
        if int(command["tick"]) > through_tick:
            break
        for joint_id, value in command["targets"].items():
            targets[joint_id] = float(value)
    return targets


def replay_segment(
    level: dict[str, Any],
    anchor_angles: dict[str, float],
    commands: list[dict[str, Any]],
    from_tick: int,
    to_tick: int,
) -> dict[int, dict[str, float]]:
    """从权威段首状态重放 ``from_tick+1..to_tick``，返回 tick->角度。"""
    step = float(level["step_deg"])
    joint_ids = _joint_ids(level)
    targets = effective_targets_at(level, commands, from_tick)
    states: dict[int, dict[str, float]] = {from_tick: {
        joint_id: float(anchor_angles[joint_id]) for joint_id in joint_ids
    }}
    angles = dict(states[from_tick])
    for tick in range(from_tick + 1, to_tick + 1):
        for command in _commands_at(commands, tick):
            for joint_id, value in command["targets"].items():
                targets[joint_id] = float(value)
        angles = advance_angles(angles, targets, joint_ids, step)
        states[tick] = dict(angles)
    return states


def build_rollback_ledger(
    level: dict[str, Any],
    student_id: str,
    network: dict[str, Any],
    auth_snapshots: list[dict[str, Any]],
    commands: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """按到达顺序处理该学员的快照到达事件，生成回滚台账条目。"""
    start_tick = level["time_window"]["start_tick"]
    end_tick = level["time_window"]["end_tick"]
    replay_tol = float(level["replay_tol_deg"])
    joint_ids = _joint_ids(level)

    snapshot_by_id = {str(snap["id"]): snap for snap in auth_snapshots}
    auth_by_tick = {int(snap["tick"]): snap for snap in auth_snapshots}

    arrivals: list[dict[str, Any]] = []
    for event in network.get("events", []):
        if not isinstance(event, dict):
            continue
        if event.get("type") != "snapshot_arrival":
            continue
        if event.get("student_id") != student_id:
            continue
        arrivals.append(event)
    arrivals.sort(
        key=lambda event: (
            int(event["arrival_tick"]),
            int(event.get("confirm_tick", -1)),
            str(event.get("id", "")),
        )
    )

    ledger: list[dict[str, Any]] = []
    for event in arrivals:
        event_id = str(event.get("id", f"arrival-{student_id}-{len(ledger)}"))
        snapshot_id = str(event["snapshot_id"])
        snapshot = snapshot_by_id.get(snapshot_id)
        if snapshot is None:
            raise KeyError(f"网络事件 {event_id} 引用了不存在的快照 {snapshot_id}")
        confirm_tick = int(snapshot["tick"])
        arrival_tick = int(event["arrival_tick"])
        delay_ticks = int(event.get("delay_ticks", arrival_tick - confirm_tick))

        rollback_required = confirm_tick < arrival_tick
        entry: dict[str, Any] = {
            "event_id": event_id,
            "snapshot_id": snapshot_id,
            "student_id": student_id,
            "confirm_tick": confirm_tick,
            "arrival_tick": arrival_tick,
            "delay_ticks": delay_ticks,
            "rollback_required": rollback_required,
            "rollback_to_tick": confirm_tick if rollback_required else None,
            "current_prediction_tick": arrival_tick,
            "replay_range": None,
            "commands_replayed_seq": [],
            "segment_checks": [],
            "segment_max_delta_deg": None,
            "segment_max_joint": None,
            "e_replay": False,
            "earlier_snapshots_preserved": True,
        }

        if rollback_required:
            replay_to = min(arrival_tick, end_tick)
            replay_from = max(confirm_tick, start_tick)
            replayed_commands = [
                command
                for command in commands
                if replay_from < int(command["tick"]) <= replay_to
            ]
            segment_states = replay_segment(
                level,
                snapshot["angles"],
                commands,
                replay_from,
                replay_to,
            )
            checks: list[dict[str, Any]] = []
            segment_worst = -1.0
            segment_worst_joint = joint_ids[0]
            for check_tick in sorted(auth_by_tick):
                if not (replay_from <= check_tick <= replay_to):
                    continue
                auth_angles = auth_by_tick[check_tick]["angles"]
                if check_tick not in segment_states:
                    continue
                delta, worst_joint = max_abs_diff(
                    segment_states[check_tick], auth_angles, joint_ids
                )
                consistent = delta <= replay_tol
                checks.append(
                    {
                        "tick": check_tick,
                        "max_abs_delta_deg": round(delta, 12),
                        "max_joint": worst_joint,
                        "consistent": consistent,
                    }
                )
                if delta > segment_worst:
                    segment_worst = delta
                    segment_worst_joint = worst_joint
            entry["replay_range"] = {
                "from_tick": replay_from,
                "to_tick": replay_to,
                "arrival_clamped_to_window": arrival_tick > end_tick,
            }
            entry["commands_replayed_seq"] = [
                int(command["seq"]) for command in replayed_commands
            ]
            entry["segment_checks"] = checks
            if checks:
                entry["segment_max_delta_deg"] = round(segment_worst, 12)
                entry["segment_max_joint"] = segment_worst_joint
                entry["e_replay"] = segment_worst > replay_tol

        ledger.append(entry)

    return ledger
