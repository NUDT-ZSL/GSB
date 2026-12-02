"""同种子重放校验与局部调整后的重算。"""

from __future__ import annotations

import copy

import numpy as np

from .scene import Scene, load_scene_file
from .simulator import CrowdSimulator, FrameOutput, state_hash


def replay_check(scene: Scene) -> dict:
    """同一固定种子独立运行两次，逐帧比对位置、速度、事件与摘要。"""
    first_sim = CrowdSimulator(copy.deepcopy(scene))
    first_frames = first_sim.run()
    second_sim = CrowdSimulator(copy.deepcopy(scene))
    second_frames = second_sim.run()

    mismatches: list[dict] = []
    if len(first_frames) != len(second_frames):
        mismatches.append(
            {
                "frame": -1,
                "reason": f"帧数不一致 {len(first_frames)} vs {len(second_frames)}",
            }
        )
    for frame_a, frame_b in zip(first_frames, second_frames):
        if frame_a.frame != frame_b.frame:
            mismatches.append({"frame": frame_a.frame, "reason": "帧编号不一致"})
        for rid in sorted(frame_a.positions):
            if not np.allclose(frame_a.positions[rid], frame_b.positions[rid], atol=1e-12):
                mismatches.append({"frame": frame_a.frame, "agent_id": rid, "reason": "位置不一致"})
            if not np.allclose(frame_a.velocities[rid], frame_b.velocities[rid], atol=1e-12):
                mismatches.append({"frame": frame_a.frame, "agent_id": rid, "reason": "速度不一致"})
        if [event.to_dict() for event in frame_a.events] != [
            event.to_dict() for event in frame_b.events
        ]:
            mismatches.append({"frame": frame_a.frame, "reason": "事件清单不一致"})

    hash_a = state_hash(first_frames)
    hash_b = state_hash(second_frames)
    return {
        "identical": not mismatches and hash_a == hash_b,
        "frame_count": len(first_frames),
        "hash_a": hash_a,
        "hash_b": hash_b,
        "mismatches": mismatches,
    }


def adjust_scene(scene: Scene, adjustments: dict) -> Scene:
    """对场景做局部参数调整后返回可重新推演的新场景。

    支持：
    - recorder.<ID>.position/target/max_speed/avoid_radius/accel_limit
    - formation.kind/spacing/strength/break_tolerance
    - dt
    """
    adjusted = copy.deepcopy(scene)
    for key, value in adjustments.items():
        if key == "dt":
            adjusted.dt = float(value)
            continue
        if key == "formation":
            for field_name, field_value in value.items():
                setattr(adjusted.formation, field_name, field_value)
            continue
        if key.startswith("recorder."):
            _, agent_id, field_name = key.split(".", 2)
            recorder = next((item for item in adjusted.recorders if item.rid == agent_id), None)
            if recorder is None:
                raise KeyError(f"未知记录员标识 {agent_id}")
            if field_name in ("position", "target"):
                setattr(recorder, field_name, np.asarray(value, dtype=float))
            else:
                setattr(recorder, field_name, float(value))
            continue
        raise KeyError(f"不支持的调整项 {key}")
    # 重新校验；非法调整直接报错并拒绝推进。
    from .scene import validate_scene

    validate_scene(adjusted)
    return adjusted


def recompute(scene: Scene, adjustments: dict) -> tuple[Scene, CrowdSimulator, list[FrameOutput]]:
    adjusted = adjust_scene(scene, adjustments)
    simulator = CrowdSimulator(adjusted)
    frames = simulator.run()
    return adjusted, simulator, frames


def replay_scene_file(path: str) -> dict:
    return replay_check(load_scene_file(path))
