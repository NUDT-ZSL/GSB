"""验收核查：安全间距、障碍不侵入、事件判定一致性与重放一致性。"""

from __future__ import annotations

import numpy as np

from .geometry import EPS, point_circle_clearance, point_polygon_clearance
from .replay import replay_check
from .scene import Scene
from .simulator import FrameOutput


def verify_frames(scene: Scene, frames: list[FrameOutput], tolerance: float = 1e-7) -> dict:
    """对全部帧执行硬性验收检查，返回违反项及其触发依据。"""
    radii = {rec.rid: rec.avoid_radius for rec in scene.recorders}
    ids = sorted(radii)
    violations: list[dict] = []

    for output in frames:
        for index, left_id in enumerate(ids):
            for right_id in ids[index + 1 :]:
                distance = float(
                    np.linalg.norm(output.positions[left_id] - output.positions[right_id])
                )
                safe = radii[left_id] + radii[right_id]
                if distance < safe - tolerance:
                    violations.append(
                        {
                            "frame": output.frame,
                            "kind": "agent_overlap",
                            "agents": [left_id, right_id],
                            "distance": distance,
                            "threshold": safe,
                        }
                    )

        for rid in ids:
            position = output.positions[rid]
            for pid, polygon in scene.polygons:
                clearance, _, _ = point_polygon_clearance(position, polygon)
                if clearance < radii[rid] - tolerance:
                    violations.append(
                        {
                            "frame": output.frame,
                            "kind": "polygon_intrusion",
                            "agent": rid,
                            "obstacle": pid,
                            "clearance": clearance,
                            "required": radii[rid],
                        }
                    )
            for obstacle in scene.obstacles:
                clearance, _, _ = point_circle_clearance(
                    position, obstacle.center, obstacle.radius
                )
                if clearance < radii[rid] - tolerance:
                    violations.append(
                        {
                            "frame": output.frame,
                            "kind": "circle_intrusion",
                            "agent": rid,
                            "obstacle": obstacle.oid,
                            "clearance": clearance,
                            "required": radii[rid],
                        }
                    )

    event_errors = _verify_events(scene, frames)
    replay = replay_check(scene)
    collision_events = sum(
        1 for output in frames for event in output.events if event.kind == "collision"
    )
    break_events = sum(
        1 for output in frames for event in output.events if event.kind == "break_formation"
    )
    return {
        "passed": not violations and not event_errors and replay["identical"],
        "frames": len(frames),
        "collision_events": collision_events,
        "break_formation_events": break_events,
        "spatial_violations": violations,
        "event_consistency_errors": event_errors,
        "replay": replay,
    }


def _verify_events(scene: Scene, frames: list[FrameOutput]) -> list[dict]:
    """独立重算每帧事件，与内核写入的事件逐条核对，确保记录与距离判定一致。"""
    errors: list[dict] = []
    radii = {rec.rid: rec.avoid_radius for rec in scene.recorders}
    ids = sorted(radii)
    for output in frames:
        expected_pairs: set[tuple[str, str]] = set()
        for index, left_id in enumerate(ids):
            for right_id in ids[index + 1 :]:
                distance = float(
                    np.linalg.norm(output.positions[left_id] - output.positions[right_id])
                )
                if distance < radii[left_id] + radii[right_id] - EPS:
                    expected_pairs.add((left_id, right_id))
        actual_pairs = {
            tuple(event.agent_ids)
            for event in output.events
            if event.kind == "collision"
        }
        if expected_pairs != actual_pairs:
            errors.append(
                {
                    "frame": output.frame,
                    "reason": "碰撞事件集合与独立距离判定不一致",
                    "expected": sorted(expected_pairs),
                    "actual": sorted(actual_pairs),
                }
            )
        for event in output.events:
            if event.kind == "collision":
                left_id, right_id = event.agent_ids
                recomputed = float(
                    np.linalg.norm(output.positions[left_id] - output.positions[right_id])
                )
                if abs(recomputed - event.metric) > 1e-9:
                    errors.append(
                        {
                            "frame": output.frame,
                            "event_id": event.event_id,
                            "reason": "碰撞距离字段与重算值不一致",
                            "stored": event.metric,
                            "recomputed": recomputed,
                        }
                    )
            elif event.kind == "break_formation":
                rid = event.agent_ids[0]
                recomputed = float(np.linalg.norm(output.positions[rid] - output.center))
                if abs(recomputed - event.metric) > 1e-9:
                    errors.append(
                        {
                            "frame": output.frame,
                            "event_id": event.event_id,
                            "reason": "脱队中心距离字段与重算值不一致",
                            "stored": event.metric,
                            "recomputed": recomputed,
                        }
                    )
    return errors
