from __future__ import annotations

import math
from typing import Any

import numpy as np

from .schema import Scene


def independent_forward_kinematics(
    scene: Scene,
    angles: dict[str, float],
    *,
    end_effector_bone: str | None = None,
) -> dict[str, np.ndarray | list[float] | str]:
    """Recompute planar FK directly from raw offsets and angle sums.

    This intentionally does not call the solver's kinematic helpers.  For a
    planar hierarchy every world rotation is the sum of relative Z angles on
    its root-to-bone path, so the endpoint can be reconstructed with ordinary
    trigonometry.
    """
    selected = end_effector_bone or scene.end_effector_bone
    positions: dict[str, tuple[float, float]] = {}
    absolute_angles: dict[str, float] = {}
    for name in scene.order:
        bone = scene.bones[name]
        parent_angle = absolute_angles[bone.parent] if bone.parent is not None else 0.0
        absolute_angles[name] = parent_angle + float(angles[name])
        if bone.parent is None:
            positions[name] = (float(bone.offset[0]), float(bone.offset[1]))
        else:
            parent_position = positions[bone.parent]
            px, py = parent_position
            ox, oy = float(bone.offset[0]), float(bone.offset[1])
            positions[name] = (
                px + math.cos(parent_angle) * ox - math.sin(parent_angle) * oy,
                py + math.sin(parent_angle) * ox + math.cos(parent_angle) * oy,
            )
    px, py = positions[selected]
    angle = absolute_angles[selected]
    tx, ty = float(scene.tip_offset[0]), float(scene.tip_offset[1])
    endpoint = (
        px + math.cos(angle) * tx - math.sin(angle) * ty,
        py + math.sin(angle) * tx + math.cos(angle) * ty,
    )
    return {
        "end_effector": [endpoint[0], endpoint[1], 0.0],
        "joint_positions": {
            name: [position[0], position[1], 0.0]
            for name, position in positions.items()
        },
        "end_effector_bone": selected,
        "absolute_angles_rad": dict(absolute_angles),
    }


def recompute_solution(
    scene: Scene,
    solution: dict[str, Any],
) -> dict[str, Any]:
    angles = {
        str(name): float(value)
        for name, value in solution["final_angles_rad"].items()
    }
    recomputed = independent_forward_kinematics(
        scene,
        angles,
        end_effector_bone=solution.get("end_effector_bone"),
    )
    endpoint = np.asarray(recomputed["end_effector"], dtype=float)
    reported = np.asarray(solution["end_effector_recomputed"], dtype=float)
    target = np.asarray(solution["target_position"], dtype=float)
    return {
        "end_effector": [float(value) for value in endpoint],
        "joint_positions": recomputed["joint_positions"],
        "absolute_angles_rad": recomputed["absolute_angles_rad"],
        "solver_vs_independent_error": float(np.linalg.norm(endpoint - reported)),
        "position_error": float(np.linalg.norm(endpoint - target)),
        "reported_position_error": float(solution["position_error"]),
        "error_difference": abs(float(np.linalg.norm(endpoint - target)) - float(solution["position_error"])),
    }


def verify_boundary(
    scene: Scene,
    target_solution: dict[str, Any],
) -> dict[str, Any] | None:
    reachability = target_solution.get("reachability")
    if not reachability:
        return None
    angles = {
        str(name): float(value)
        for name, value in reachability["boundary_angles_rad"].items()
    }
    recomputed = independent_forward_kinematics(
        scene,
        angles,
        end_effector_bone=target_solution.get("end_effector_bone"),
    )
    endpoint = np.asarray(recomputed["end_effector"], dtype=float)
    reported = np.asarray(reachability["boundary_position"], dtype=float)
    stored_recompute = np.asarray(reachability["recomputed_end_effector"], dtype=float)
    return {
        "independent_end_effector": [float(value) for value in endpoint],
        "boundary_consistency_error": float(np.linalg.norm(endpoint - reported)),
        "stored_recompute_error": float(np.linalg.norm(stored_recompute - reported)),
    }
