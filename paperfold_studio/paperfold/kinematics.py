"""Forward kinematics along the fold joint chain.

For a facet whose root-to-facet ancestor folds are ``[L0, L1, ..., Lk]``,
the net-to-world transform is

    M_f = J_L0(theta0) @ J_L1(theta1) @ ... @ J_Lk(thetak)

where each ``J_L`` is a rotation about the fold's net-plane crease line.
The derivation for nested hinges: rotating a child subtree about a crease
that has itself been transformed by earlier joints is exactly represented by
this ordered product (see module docstring in the project README).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .geometry3d import (
    angle_deg_to_rad,
    apply_transform,
    identity_matrix,
    rotation_about_line,
)
from .topology import Topology, facet_vertex_points


@dataclass
class FoldPose:
    angles_deg: dict[str, float]
    joint_matrices: dict[str, np.ndarray]
    facet_matrices: dict[str, np.ndarray]
    facet_points: dict[str, np.ndarray]
    vertex_positions: dict[str, np.ndarray]

    def facet_triangle(self, facet_id: str) -> np.ndarray:
        return self.facet_points[facet_id]


def joint_transform(joint, angle_deg: float) -> np.ndarray:
    return rotation_about_line(
        joint.axis_point, joint.axis_dir, angle_deg_to_rad(float(angle_deg))
    )


def build_joint_matrices(
    topology: Topology, angles_deg: dict[str, float]
) -> dict[str, np.ndarray]:
    matrices: dict[str, np.ndarray] = {}
    for joint in topology.folds:
        angle = angles_deg.get(joint.fold_id)
        if angle is None:
            raise KeyError(f"missing angle for fold line {joint.fold_id}")
        matrices[joint.fold_id] = joint_transform(joint, angle)
    return matrices


def forward_kinematics(
    topology: Topology, angles_deg: dict[str, float]
) -> FoldPose:
    joint_matrices = build_joint_matrices(topology, angles_deg)
    facet_matrices: dict[str, np.ndarray] = {}
    facet_points: dict[str, np.ndarray] = {}
    vertex_positions: dict[str, np.ndarray] = {}

    for facet_id in topology.facet_ids:
        matrix = identity_matrix()
        for fold_id in topology.facet_ancestors[facet_id]:
            matrix = matrix @ joint_matrices[fold_id]
        facet_matrices[facet_id] = matrix
        facet_index = topology.facet_index_by_id[facet_id]
        net_points = facet_vertex_points(topology, facet_index)
        world_points = apply_transform(matrix, net_points)
        facet_points[facet_id] = world_points
        facet = topology.dataset["facets"][facet_index]
        for vid, point in zip(facet["vertices"], world_points):
            vid_str = str(vid)
            if vid_str in vertex_positions:
                # Shared crease/vertex must map to the same world point.
                if np.linalg.norm(vertex_positions[vid_str] - point) > 1e-7:
                    raise RuntimeError(
                        f"inconsistent FK for shared vertex {vid_str}: "
                        f"{vertex_positions[vid_str]} vs {point}"
                    )
            else:
                vertex_positions[vid_str] = point

    return FoldPose(
        angles_deg=dict(angles_deg),
        joint_matrices=joint_matrices,
        facet_matrices=facet_matrices,
        facet_points=facet_points,
        vertex_positions=vertex_positions,
    )


def target_actual_position(
    topology: Topology, pose: FoldPose, target: dict[str, Any]
) -> np.ndarray:
    facet_id = str(target["facet"])
    vertex_id = str(target["vertex"])
    return pose.vertex_positions[vertex_id]


def evaluate_targets(
    topology: Topology, pose: FoldPose, targets: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Return per-target distance errors against requested positions."""
    results: list[dict[str, Any]] = []
    for target in targets:
        actual = target_actual_position(topology, pose, target)
        requested = np.asarray(target["position_mm"], dtype=np.float64)
        error = float(np.linalg.norm(actual - requested))
        results.append(
            {
                "target_id": str(target["id"]),
                "facet_id": str(target["facet"]),
                "vertex_id": str(target["vertex"]),
                "requested_mm": [float(x) for x in requested],
                "actual_mm": [float(x) for x in actual],
                "distance_error_mm": error,
                "weight": float(target.get("weight", 1.0)),
            }
        )
    return results


def max_target_error(target_results: list[dict[str, Any]]) -> float:
    if not target_results:
        return 0.0
    return max(item["distance_error_mm"] for item in target_results)


def rms_target_error(target_results: list[dict[str, Any]]) -> float:
    if not target_results:
        return 0.0
    return float(
        np.sqrt(
            sum(item["distance_error_mm"] ** 2 for item in target_results)
            / len(target_results)
        )
    )
