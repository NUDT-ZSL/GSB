"""测试用最小场景文件构造器（仅标准库 + 内核确定性写盘工具）。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from robot_kernel.io_utils import write_json  # noqa: E402


def hand_level() -> dict[str, Any]:
    """手算边界场景关卡：窗口 0..4，步长 10，两个关节。"""
    return {
        "schema": "robot-arm-level/v1",
        "level_id": "HAND-BOUNDARY",
        "name": "手算边界关卡",
        "time_window": {"start_tick": 0, "end_tick": 4},
        "step_deg": 10.0,
        "replay_tol_deg": 1.0,
        "residual_limit_deg": 4.0,
        "gap_policy": {"short_hole_max_length": 2, "long_hole_fill": "hold_last_target"},
        "students": [
            {"student_id": "hand_res", "name": "残差手算"},
            {"student_id": "hand_edge", "name": "端点包含"},
            {"student_id": "hand_fail", "name": "越界失败"},
            {"student_id": "hand_wait", "name": "短洞等待"},
            {"student_id": "hand_down", "name": "补齐降级"},
        ],
        "joints": [
            {"id": "j1", "name": "关节一", "init_deg": 0.0,
             "min_deg": -180.0, "max_deg": 180.0, "target_deg": 100.0, "tol_deg": 2.0},
            {"id": "j2", "name": "关节二", "init_deg": 0.0,
             "min_deg": -180.0, "max_deg": 180.0, "target_deg": 0.0, "tol_deg": 1.0},
        ],
    }


def write_scenario(
    root: str | Path,
    level: dict[str, Any] | None = None,
    commands: list[dict[str, Any]] | None = None,
    network: list[dict[str, Any]] | None = None,
    snapshots: list[dict[str, Any]] | None = None,
    seed: int = 7,
) -> Path:
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    level = level or hand_level()
    write_json(root / "level.json", level)
    write_json(
        root / "commands.json",
        {"schema": "robot-arm-commands/v1", "seed": seed, "commands": commands or []},
    )
    write_json(
        root / "network.json",
        {
            "schema": "robot-arm-network/v1",
            "latency_tiers": [{"id": "t0", "label": "直连", "delay_ticks": 0}],
            "events": network or [],
        },
    )
    write_json(
        root / "snapshots.json",
        {"schema": "robot-arm-snapshots/v1", "snapshots": snapshots or []},
    )
    return root


def cmd(student_id: str, seq: int, tick: int, targets: dict[str, float]) -> dict[str, Any]:
    return {"student_id": student_id, "seq": seq, "tick": tick, "targets": targets}


def snap(student_id: str, tick: int, angles: dict[str, float],
         snapshot_id: str | None = None) -> dict[str, Any]:
    return {
        "id": snapshot_id or f"snap-{student_id}-{tick}",
        "student_id": student_id,
        "tick": tick,
        "kind": "authoritative",
        "angles": angles,
    }


def loss_event(student_id: str, start: int, end: int, event_id: str | None = None) -> dict[str, Any]:
    return {
        "type": "loss_interval",
        "id": event_id or f"loss-{student_id}-{start}",
        "student_id": student_id,
        "start_tick": start,
        "end_tick": end,
    }
