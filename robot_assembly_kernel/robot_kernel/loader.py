"""装载四类输入并逐条校验学员指令。

输入目录包含：
- ``level.json``      关卡配置：时间窗、固定步长、容差、空洞策略、关节限位与目标区间；
- ``commands.json``   固定种子场景的学员指令序列；
- ``network.json``   延迟档位、丢包区间、快照到达事件；
- ``snapshots.json`` 服务端权威关节状态快照。

指令校验规则（按指令在文件中的出现顺序逐条执行）：
- 同学员内指令序号必须严格递增；重复序号 -> ``E_DUP``；倒序序号 -> ``E_ORDER``；
- 逻辑时刻必须落在关卡时间窗闭区间内，越界 -> ``E_TICK``；
- 每个关节目标角必须在该关节机械臂限位闭区间内，超限/未知关节 -> ``E_ANGLE``。

任何被拒绝的指令都不会进入后续预测；合法指令最终按
``(逻辑时刻, 指令序号)`` 稳定排序后按学员分组。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from . import constants as C
from .io_utils import read_json


class KernelInputError(ValueError):
    """输入文件结构/契约错误（区别于可逐条拒绝的指令业务错误）。"""


def _require_dict(value: Any, what: str, path: Path) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise KernelInputError(f"{path} 中 {what} 必须是对象")
    return value


def _require_int(value: Any, what: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise KernelInputError(f"{what} 必须是整数，实际为 {value!r}")
    return value


def _require_number(value: Any, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise KernelInputError(f"{what} 必须是数值，实际为 {value!r}")
    return float(value)


def normalize_level(raw: dict[str, Any]) -> dict[str, Any]:
    """把关卡配置归一化为固定字段顺序的内部结构。"""
    window = _require_dict(raw.get("time_window"), "time_window", Path("level.json"))
    start_tick = _require_int(window.get("start_tick"), "time_window.start_tick")
    end_tick = _require_int(window.get("end_tick"), "time_window.end_tick")
    if start_tick > end_tick:
        raise KernelInputError("time_window.start_tick 不得大于 end_tick")

    raw_joints = raw.get("joints")
    if not isinstance(raw_joints, list) or not raw_joints:
        raise KernelInputError("level.json 的 joints 必须是非空数组")

    joints: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for position, raw_joint in enumerate(raw_joints):
        joint = _require_dict(raw_joint, f"joints[{position}]", Path("level.json"))
        joint_id = joint.get("id")
        if not isinstance(joint_id, str) or not joint_id:
            raise KernelInputError(f"joints[{position}].id 必须是非空字符串")
        if joint_id in seen_ids:
            raise KernelInputError(f"关节 id 重复: {joint_id}")
        seen_ids.add(joint_id)
        min_deg = _require_number(joint.get("min_deg"), f"joint {joint_id}.min_deg")
        max_deg = _require_number(joint.get("max_deg"), f"joint {joint_id}.max_deg")
        if min_deg > max_deg:
            raise KernelInputError(f"关节 {joint_id} 的 min_deg 不得大于 max_deg")
        init_deg = _require_number(joint.get("init_deg"), f"joint {joint_id}.init_deg")
        target_deg = _require_number(
            joint.get("target_deg"), f"joint {joint_id}.target_deg"
        )
        tol_deg = _require_number(joint.get("tol_deg"), f"joint {joint_id}.tol_deg")
        if tol_deg < 0:
            raise KernelInputError(f"关节 {joint_id} 的 tol_deg 不得为负")
        joints.append(
            {
                "id": joint_id,
                "name": str(joint.get("name", joint_id)),
                "init_deg": init_deg,
                "min_deg": min_deg,
                "max_deg": max_deg,
                "target_deg": target_deg,
                "tol_deg": tol_deg,
            }
        )

    policy_raw = raw.get("gap_policy") or {}
    if not isinstance(policy_raw, dict):
        raise KernelInputError("level.json 的 gap_policy 必须是对象")
    short_max = _require_int(
        policy_raw.get("short_hole_max_length", 3), "gap_policy.short_hole_max_length"
    )
    if short_max < 0:
        raise KernelInputError("gap_policy.short_hole_max_length 不得为负")
    fill_mode = str(policy_raw.get("long_hole_fill", C.FILL_SOURCE_HOLD_LAST))
    if fill_mode != C.FILL_SOURCE_HOLD_LAST:
        raise KernelInputError(
            f"不支持的长洞补齐方式: {fill_mode}（仅支持 hold_last_target）"
        )

    roster_raw = raw.get("students", [])
    if roster_raw is None:
        roster_raw = []
    if not isinstance(roster_raw, list):
        raise KernelInputError("level.json 的 students 必须是数组")
    roster: list[dict[str, str]] = []
    for position, member in enumerate(roster_raw):
        member_dict = _require_dict(member, f"students[{position}]", Path("level.json"))
        sid = member_dict.get("student_id")
        if not isinstance(sid, str) or not sid:
            raise KernelInputError(f"students[{position}].student_id 必须是非空字符串")
        roster.append(
            {"student_id": sid, "name": str(member_dict.get("name", sid))}
        )

    return {
        "schema": str(raw.get("schema", C.LEVEL_SCHEMA)),
        "level_id": str(raw.get("level_id", "LEVEL")),
        "name": str(raw.get("name", "机器人拼装关卡")),
        "time_window": {"start_tick": start_tick, "end_tick": end_tick},
        "step_deg": _require_number(raw.get("step_deg", 8.0), "step_deg"),
        "replay_tol_deg": _require_number(
            raw.get("replay_tol_deg", 3.0), "replay_tol_deg"
        ),
        "residual_limit_deg": _require_number(
            raw.get("residual_limit_deg", 12.0), "residual_limit_deg"
        ),
        "gap_policy": {
            "short_hole_max_length": short_max,
            "long_hole_fill": fill_mode,
        },
        "joints": joints,
        "students": roster,
    }


def load_scenario(input_dir: str | Path) -> dict[str, Any]:
    """读取并初步校验四个输入文件，返回场景字典。"""
    directory = Path(input_dir)
    if not directory.is_dir():
        raise KernelInputError(f"输入目录不存在: {directory}")

    level_raw = read_json(directory / "level.json")
    commands_doc = read_json(directory / "commands.json")
    network_doc = read_json(directory / "network.json")
    snapshots_doc = read_json(directory / "snapshots.json")

    level = normalize_level(_require_dict(level_raw, "level", directory / "level.json"))

    commands_doc = _require_dict(commands_doc, "commands", directory / "commands.json")
    raw_commands = commands_doc.get("commands")
    if not isinstance(raw_commands, list):
        raise KernelInputError("commands.json 的 commands 必须是数组")
    seed = commands_doc.get("seed")
    seed_value = seed if isinstance(seed, int) and not isinstance(seed, bool) else None

    network = _require_dict(network_doc, "network", directory / "network.json")
    events = network.get("events")
    tiers = network.get("latency_tiers", [])
    if not isinstance(events, list):
        raise KernelInputError("network.json 的 events 必须是数组")
    if not isinstance(tiers, list):
        raise KernelInputError("network.json 的 latency_tiers 必须是数组")

    snapshots_doc = _require_dict(
        snapshots_doc, "snapshots", directory / "snapshots.json"
    )
    snapshots = snapshots_doc.get("snapshots")
    if not isinstance(snapshots, list):
        raise KernelInputError("snapshots.json 的 snapshots 必须是数组")

    joint_ids = [joint["id"] for joint in level["joints"]]
    joint_map = {joint["id"]: joint for joint in level["joints"]}
    for position, snapshot in enumerate(snapshots):
        snap = _require_dict(snapshot, f"snapshots[{position}]", directory / "snapshots.json")
        for field in ("id", "student_id"):
            if not isinstance(snap.get(field), str) or not snap[field]:
                raise KernelInputError(f"snapshots[{position}].{field} 必须是非空字符串")
        tick = _require_int(snap.get("tick"), f"snapshots[{position}].tick")
        if not (level["time_window"]["start_tick"] <= tick
                <= level["time_window"]["end_tick"]):
            raise KernelInputError(
                f"快照 {snap['id']} 的 tick={tick} 超出关卡时间窗"
            )
        angles = _require_dict(snap.get("angles"), f"snapshots[{position}].angles",
                               directory / "snapshots.json")
        for joint_id, value in angles.items():
            if joint_id not in joint_map:
                raise KernelInputError(f"快照 {snap['id']} 含未知关节 {joint_id}")
            _require_number(value, f"snapshot {snap['id']} angle[{joint_id}]")
        missing = [jid for jid in joint_ids if jid not in angles]
        if missing:
            raise KernelInputError(
                f"快照 {snap['id']} 缺少关节角度: {', '.join(missing)}"
            )

    return {
        "input_dir": directory,
        "seed": seed_value,
        "level": level,
        "commands_doc": commands_doc,
        "raw_commands": raw_commands,
        "network": network,
        "snapshots": snapshots,
    }


def _command_copy(command: dict[str, Any]) -> dict[str, Any]:
    return {
        "student_id": command["student_id"],
        "seq": command["seq"],
        "tick": command["tick"],
        "targets": {jid: float(value) for jid, value in command["targets"].items()},
    }


def validate_commands(
    level: dict[str, Any], raw_commands: list[Any]
) -> dict[str, Any]:
    """校验指令序列，返回合法（已稳定排序并分组）指令与拒绝条目。"""
    start_tick = level["time_window"]["start_tick"]
    end_tick = level["time_window"]["end_tick"]
    joints = level["joints"]
    joint_order = {joint["id"]: position for position, joint in enumerate(joints)}
    joint_map = {joint["id"]: joint for joint in joints}

    rejections: list[dict[str, Any]] = []
    rejected_indexes: set[int] = set()
    seen_seq: dict[str, set[int]] = {}
    first_seen_index: dict[tuple[str, int], int] = {}
    first_seen_command: dict[tuple[str, int], dict[str, Any]] = {}
    last_seq: dict[str, int] = {}
    first_offender: dict[tuple[str, str], dict[str, Any]] = {}

    def add_rejection(entry: dict[str, Any]) -> None:
        rejections.append(entry)
        key = (entry["code"], entry["student_id"])
        if key not in first_offender:
            first_offender[key] = entry
        if entry["code"] == C.CODE_DUP:
            original = first_seen_command.get(
                (entry["student_id"], entry["command"]["seq"])
            )
            if original is not None:
                entry["first_conflict_command"] = {
                    "student_id": entry["student_id"],
                    "command_index": original["command_index"],
                    "seq": original["seq"],
                    "tick": original["tick"],
                }
            else:
                entry["first_conflict_command"] = {
                    "student_id": entry["student_id"],
                    "command_index": entry["command_index"],
                    "seq": entry["command"]["seq"],
                    "tick": entry["command"]["tick"],
                }
        else:
            first = first_offender[key]
            entry["first_conflict_command"] = {
                "student_id": first["student_id"],
                "command_index": first["command_index"],
                "seq": first["command"]["seq"],
                "tick": first["command"]["tick"],
            }

    for index, raw_command in enumerate(raw_commands):
        if not isinstance(raw_command, dict):
            raise KernelInputError(f"commands[{index}] 必须是对象")
        student_id = raw_command.get("student_id")
        if not isinstance(student_id, str) or not student_id:
            raise KernelInputError(f"commands[{index}].student_id 必须是非空字符串")
        seq = _require_int(raw_command.get("seq"), f"commands[{index}].seq")
        tick = _require_int(raw_command.get("tick"), f"commands[{index}].tick")
        targets = raw_command.get("targets")
        if not isinstance(targets, dict) or not targets:
            raise KernelInputError(f"commands[{index}].targets 必须是非空对象")
        for joint_id, value in targets.items():
            if not isinstance(joint_id, str) or not joint_id:
                raise KernelInputError(f"commands[{index}] 含非法关节 id")
            _require_number(value, f"commands[{index}].targets[{joint_id}]")

        command_view = _command_copy(
            {"student_id": student_id, "seq": seq, "tick": tick, "targets": targets}
        )

        # 规则一：逻辑时刻窗口（闭区间）。
        if tick < start_tick or tick > end_tick:
            add_rejection(
                {
                    "code": C.CODE_TICK,
                    "student_id": student_id,
                    "command_index": index,
                    "command": command_view,
                    "detail": {
                        "tick": tick,
                        "window_start_tick": start_tick,
                        "window_end_tick": end_tick,
                        "violation": "tick_out_of_window",
                    },
                    "message": (
                        f"学员 {student_id} 第 {index + 1} 条指令（文件下标 {index}）"
                        f" seq={seq} 逻辑时刻 tick={tick} 越出时间窗 "
                        f"[{start_tick}, {end_tick}]"
                    ),
                }
            )
            rejected_indexes.add(index)

        # 规则二：关节目标角限位（按关卡关节固定顺序报告首个冲突关节）。
        angle_problems: list[dict[str, Any]] = []
        unknown_joints: list[str] = []
        for joint_id, value in targets.items():
            if joint_id not in joint_map:
                unknown_joints.append(joint_id)
                angle_problems.append(
                    {"joint_id": joint_id, "problem": "unknown_joint"}
                )
                continue
            joint = joint_map[joint_id]
            numeric_value = float(value)
            if numeric_value < joint["min_deg"] or numeric_value > joint["max_deg"]:
                angle_problems.append(
                    {
                        "joint_id": joint_id,
                        "joint_name": joint["name"],
                        "value_deg": numeric_value,
                        "min_deg": joint["min_deg"],
                        "max_deg": joint["max_deg"],
                        "problem": "angle_out_of_limits",
                    }
                )
        if angle_problems:
            ordered_problems = sorted(
                angle_problems,
                key=lambda problem: (
                    joint_order.get(problem["joint_id"], len(joint_order)),
                    problem["joint_id"],
                ),
            )
            first_problem = ordered_problems[0]
            add_rejection(
                {
                    "code": C.CODE_ANGLE,
                    "student_id": student_id,
                    "command_index": index,
                    "command": command_view,
                    "detail": {
                        "violating_joints": ordered_problems,
                        "first_joint": first_problem["joint_id"],
                        "unknown_joints": sorted(unknown_joints),
                    },
                    "message": (
                        f"学员 {student_id} 第 {index + 1} 条指令（文件下标 {index}）"
                        f" seq={seq} 的关节 "
                        f"{first_problem['joint_id']} 目标角超限/未知"
                    ),
                }
            )
            rejected_indexes.add(index)

        # 规则三：同学员内序号严格递增（按文件出现顺序构成指令序列）。
        student_seen = seen_seq.setdefault(student_id, set())
        previous_seq = last_seq.get(student_id)
        if seq in student_seen:
            add_rejection(
                {
                    "code": C.CODE_DUP,
                    "student_id": student_id,
                    "command_index": index,
                    "command": command_view,
                    "detail": {
                        "duplicate_seq": seq,
                        "first_seen_command_index": first_seen_index[
                            (student_id, seq)
                        ],
                    },
                    "message": (
                        f"学员 {student_id} 第 {index + 1} 条指令（文件下标 {index}）"
                        f" seq={seq} 与第 "
                        f"{first_seen_index[(student_id, seq)] + 1} 条指令"
                        f"（文件下标 {first_seen_index[(student_id, seq)]}）"
                        f"序号重复"
                    ),
                }
            )
            rejected_indexes.add(index)
        elif previous_seq is not None and seq < previous_seq:
            add_rejection(
                {
                    "code": C.CODE_ORDER,
                    "student_id": student_id,
                    "command_index": index,
                    "command": command_view,
                    "detail": {
                        "seq": seq,
                        "previous_seq": previous_seq,
                        "previous_command_index": index - 1
                        if raw_commands[index - 1].get("student_id") == student_id
                        else None,
                        "violation": "seq_decreased",
                    },
                    "message": (
                        f"学员 {student_id} 第 {index + 1} 条指令（文件下标 {index}）"
                        f" seq={seq} 小于上一条指令序号 seq={previous_seq}，"
                        f"序号未严格递增"
                    ),
                }
            )
            rejected_indexes.add(index)

        student_seen.add(seq)
        first_seen_index.setdefault((student_id, seq), index)
        first_seen_command.setdefault(
            (student_id, seq),
            {"command_index": index, **command_view},
        )
        last_seq[student_id] = seq

    accepted = [
        _command_copy(raw_commands[index])
        for index in range(len(raw_commands))
        if index not in rejected_indexes
    ]
    # Python sort 稳定：同 (tick, seq) 时保留文件中的相对顺序。
    accepted_sorted = sorted(accepted, key=lambda command: (command["tick"], command["seq"]))
    by_student: dict[str, list[dict[str, Any]]] = {}
    for command in accepted_sorted:
        by_student.setdefault(command["student_id"], []).append(command)

    return {
        "accepted": accepted_sorted,
        "accepted_by_student": by_student,
        "rejections": rejections,
        "rejected_indexes": sorted(rejected_indexes),
    }
