"""固定种子确定性场景生成器（仅依赖标准库与共享纯几何函数）。

生成整套基线场景：
- ``level.json``：关卡时间窗、固定步长、重演容差、残差上限、空洞策略、
  各关节机械臂限位与目标角度容忍闭区间、学员名册；
- ``commands.json``：六名学员的关节拖动指令序列（其中 stu_f 内嵌
  E_DUP/E_ORDER/E_TICK/E_ANGLE 四类非法指令，生成器用内部标记区分，
  写出的文件不含任何标记）；
- ``network.json``：延迟档位、每名学员的延迟事件、丢包区间、快照到达事件；
- ``snapshots.json``：服务端按“实际收到的指令”用同一固定步长模型算出的
  权威关节状态快照。

同一种子与参数重复生成时，四个输入文件逐字节相同（manifest 记录 sha256）。
生成器不导入、不读取预测/回滚模块的任何中间结果。
"""

from __future__ import annotations

import copy
import random
from pathlib import Path
from typing import Any

from . import constants as C
from .geometry import move_toward
from .io_utils import sha256_file, write_json

DEFAULT_SEED = 20261203

LATENCY_TIERS = [
    {"id": "t0", "label": "直连", "delay_ticks": 0},
    {"id": "t1", "label": "良好", "delay_ticks": 2},
    {"id": "t2", "label": "弱网", "delay_ticks": 5},
    {"id": "t3", "label": "高延迟", "delay_ticks": 9},
]

SNAPSHOT_TICKS = [0, 8, 16, 24, 32, 40, 48, 56, 60]

LEVEL_TEMPLATE: dict[str, Any] = {
    "schema": C.LEVEL_SCHEMA,
    "level_id": "L-ARM-01",
    "name": "机械臂拼装关卡·弱网基线",
    "time_window": {"start_tick": 0, "end_tick": 60},
    "step_deg": 8.0,
    "replay_tol_deg": 3.0,
    "residual_limit_deg": 12.0,
    "gap_policy": {"short_hole_max_length": 3, "long_hole_fill": C.FILL_SOURCE_HOLD_LAST},
    "students": [
        {"student_id": "stu_a", "name": "林晓"},
        {"student_id": "stu_b", "name": "陈二"},
        {"student_id": "stu_c", "name": "陈三"},
        {"student_id": "stu_d", "name": "陈四"},
        {"student_id": "stu_e", "name": "陈五"},
        {"student_id": "stu_f", "name": "陈六"},
    ],
    "joints": [
        {"id": "base", "name": "底座旋转关节", "init_deg": 0.0,
         "min_deg": -180.0, "max_deg": 180.0, "target_deg": 120.0, "tol_deg": 4.0},
        {"id": "shoulder", "name": "肩部俯仰关节", "init_deg": 10.0,
         "min_deg": -120.0, "max_deg": 60.0, "target_deg": -30.0, "tol_deg": 3.0},
        {"id": "elbow", "name": "肘部弯曲关节", "init_deg": 20.0,
         "min_deg": 0.0, "max_deg": 170.0, "target_deg": 100.0, "tol_deg": 2.5},
        {"id": "wrist", "name": "腕部旋转关节", "init_deg": 0.0,
         "min_deg": -180.0, "max_deg": 180.0, "target_deg": 40.0, "tol_deg": 2.0},
    ],
}

ALL_FINAL = {"base": 120.0, "shoulder": -30.0, "elbow": 100.0, "wrist": 40.0}


def _cmd(seq: int, tick: int, targets: dict[str, float], expect: str | None = None) -> dict[str, Any]:
    command: dict[str, Any] = {
        "student_id": None,  # 由构建函数填充
        "seq": seq,
        "tick": tick,
        "targets": dict(targets),
    }
    if expect is not None:
        command["_expect_rejection"] = expect
    return command


def _student_plan() -> dict[str, dict[str, Any]]:
    """返回每名学员的原始指令块（含刻意注入的非法指令）与丢包区间。"""
    return {
        "stu_a": {
            "commands": [
                _cmd(1, 0, dict(ALL_FINAL)),
                _cmd(2, 10, {"wrist": 42.0}),
                _cmd(3, 20, {"elbow": 102.5}),
                _cmd(4, 40, {"base": 116.0}),
            ],
            "losses": [("loss-a-1", 2, 4)],
            "delay_overrides": {},
        },
        "stu_b": {
            "commands": [
                _cmd(1, 0, {"base": 60.0, "shoulder": 0.0, "elbow": 40.0, "wrist": 0.0}),
                _cmd(2, 12, dict(ALL_FINAL)),  # 落在丢包区间 [12,15]，服务端收不到
                _cmd(3, 20, dict(ALL_FINAL)),  # 重发最终姿态
                _cmd(4, 44, {"wrist": 39.0}),
            ],
            "losses": [("loss-b-1", 12, 15)],
            "delay_overrides": {8: 9},  # 高延迟快照，使回滚段覆盖 tick16 对照点
        },
        "stu_c": {
            "commands": [
                _cmd(1, 0, dict(ALL_FINAL)),
                _cmd(2, 8, {"elbow": 99.0}),
                _cmd(3, 12, {"wrist": 40.0}),  # 丢包但目标值与末位目标相同，无影响
                _cmd(4, 30, {"shoulder": -28.0}),
            ],
            "losses": [("loss-c-1", 10, 14)],
            "delay_overrides": {},
        },
        "stu_d": {
            "commands": [
                _cmd(1, 0, dict(ALL_FINAL)),
                _cmd(2, 24, {"wrist": 41.0}),
                _cmd(3, 36, {"elbow": 101.0}),
            ],
            "losses": [("loss-d-1", 6, 8)],
            "delay_overrides": {},
        },
        "stu_e": {
            "commands": [
                _cmd(1, 0, {"base": 100.0, "shoulder": -30.0, "elbow": 100.0, "wrist": 40.0}),
                _cmd(2, 30, {"wrist": 41.0}),
            ],
            "losses": [],
            "delay_overrides": {},
        },
        "stu_f": {
            "commands": [
                _cmd(1, 0, dict(ALL_FINAL)),
                _cmd(2, 10, {"wrist": 41.5}),
                _cmd(2, 11, {"wrist": 42.0}, expect=C.CODE_DUP),
                _cmd(3, 20, {"elbow": 101.0}),
                _cmd(5, 30, {"base": 118.0}),
                _cmd(4, 31, {"base": 117.0}, expect=C.CODE_ORDER),
                _cmd(6, 40, {"shoulder": -31.0}),
                _cmd(7, 999, {"base": 120.0}, expect=C.CODE_TICK),
                _cmd(8, 50, {"base": 200.0}, expect=C.CODE_ANGLE),
            ],
            "losses": [],
            "delay_overrides": {},
        },
    }


def _loss_tick_set(losses: list[tuple[str, int, int]]) -> set[int]:
    lost: set[int] = set()
    for _event_id, start, end in losses:
        for tick in range(start, end + 1):
            lost.add(tick)
    return lost


def _server_trajectory(
    level: dict[str, Any],
    valid_commands: list[dict[str, Any]],
    lost_ticks: set[int],
) -> dict[int, dict[str, float]]:
    """服务端模型：只积分实际收到（不在丢包区间）的指令。"""
    joint_ids = [joint["id"] for joint in level["joints"]]
    step = float(level["step_deg"])
    end_tick = int(level["time_window"]["end_tick"])
    angles = {joint["id"]: float(joint["init_deg"]) for joint in level["joints"]}
    targets = dict(angles)
    commands_at_tick: dict[int, list[dict[str, Any]]] = {}
    for command in valid_commands:
        if int(command["tick"]) in lost_ticks:
            continue
        commands_at_tick.setdefault(int(command["tick"]), []).append(command)

    trajectory: dict[int, dict[str, float]] = {}
    for tick in range(0, end_tick + 1):
        for command in commands_at_tick.get(tick, []):
            for joint_id, value in command["targets"].items():
                targets[joint_id] = float(value)
        angles = {
            joint_id: move_toward(angles[joint_id], targets[joint_id], step)
            for joint_id in joint_ids
        }
        trajectory[tick] = dict(angles)
    return trajectory


def generate_scenario(
    seed: int = DEFAULT_SEED,
    out_dir: str | Path = "data/sample",
    tick_end: int = 60,
) -> dict[str, Any]:
    """生成整套场景并写入 ``out_dir``，返回 manifest 字典。"""
    rng = random.Random(int(seed))
    out_path = Path(out_dir)
    out_path.mkdir(parents=True, exist_ok=True)

    level = copy.deepcopy(LEVEL_TEMPLATE)
    level["time_window"]["end_tick"] = int(tick_end)
    end_tick = int(tick_end)
    snapshot_ticks = [tick for tick in SNAPSHOT_TICKS if tick <= end_tick]
    if end_tick not in snapshot_ticks:
        snapshot_ticks.append(end_tick)

    plan = _student_plan()
    student_order = list(LEVEL_TEMPLATE["students"])
    student_ids = [member["student_id"] for member in student_order]

    commands_payload: list[dict[str, Any]] = []
    network_events: list[dict[str, Any]] = []
    snapshots_payload: list[dict[str, Any]] = []

    tier_delays = [int(tier["delay_ticks"]) for tier in LATENCY_TIERS]

    for student_id in student_ids:
        spec = plan[student_id]
        block = spec["commands"]
        losses = spec["losses"]
        overrides = spec["delay_overrides"]

        for command in block:
            clean = {
                "student_id": student_id,
                "seq": int(command["seq"]),
                "tick": int(command["tick"]),
                "targets": {jid: float(value) for jid, value in command["targets"].items()},
            }
            commands_payload.append(clean)

        tier_id = rng.choice(["t1", "t2", "t3"])
        network_events.append(
            {
                "type": "latency",
                "id": f"lat-{student_id}-0",
                "student_id": student_id,
                "tier_id": tier_id,
                "start_tick": 0,
                "end_tick": end_tick,
            }
        )
        for event_id, start, end in losses:
            network_events.append(
                {
                    "type": "loss_interval",
                    "id": event_id,
                    "student_id": student_id,
                    "start_tick": start,
                    "end_tick": min(end, end_tick),
                    "note": "确定性基线场景注入的丢包区间",
                }
            )

        valid_commands = [command for command in block if "_expect_rejection" not in command]
        server_trajectory = _server_trajectory(
            level, valid_commands, _loss_tick_set(losses)
        )

        for arrival_index, tick in enumerate(snapshot_ticks):
            snapshot_id = f"snap-{student_id}-{tick}"
            snapshots_payload.append(
                {
                    "id": snapshot_id,
                    "student_id": student_id,
                    "tick": int(tick),
                    "kind": "authoritative",
                    "angles": {
                        joint_id: round(server_trajectory[tick][joint_id], 10)
                        for joint_id in [joint["id"] for joint in level["joints"]]
                    },
                }
            )

            if tick in overrides:
                delay = int(overrides[tick])
            elif tick >= end_tick:
                delay = 0
            else:
                candidates = [d for d in tier_delays if tick + d <= end_tick]
                delay = rng.choice(candidates if candidates else [0])
            arrival_tick = tick + delay
            network_events.append(
                {
                    "type": "snapshot_arrival",
                    "id": f"arr-{student_id}-{arrival_index}",
                    "student_id": student_id,
                    "snapshot_id": snapshot_id,
                    "confirm_tick": int(tick),
                    "arrival_tick": int(arrival_tick),
                    "delay_ticks": int(delay),
                }
            )

    commands_doc = {
        "schema": C.COMMANDS_SCHEMA,
        "seed": int(seed),
        "commands": commands_payload,
    }
    network_doc = {
        "schema": C.NETWORK_SCHEMA,
        "latency_tiers": LATENCY_TIERS,
        "events": network_events,
    }
    snapshots_doc = {
        "schema": C.SNAPSHOTS_SCHEMA,
        "snapshots": snapshots_payload,
    }

    write_json(out_path / "level.json", level)
    write_json(out_path / "commands.json", commands_doc)
    write_json(out_path / "network.json", network_doc)
    write_json(out_path / "snapshots.json", snapshots_doc)

    manifest = {
        "schema": C.MANIFEST_SCHEMA,
        "seed": int(seed),
        "params": {
            "tick_end": end_tick,
            "snapshot_ticks": snapshot_ticks,
            "step_deg": float(level["step_deg"]),
            "replay_tol_deg": float(level["replay_tol_deg"]),
            "residual_limit_deg": float(level["residual_limit_deg"]),
            "short_hole_max_length": int(level["gap_policy"]["short_hole_max_length"]),
        },
        "files": {
            name: sha256_file(out_path / name)
            for name in C.INPUT_FILES
        },
    }
    write_json(out_path / "manifest.json", manifest)
    return manifest
