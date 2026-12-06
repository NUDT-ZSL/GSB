"""Marker-cluster inverse kinematics and ground-truth angle comparison.

Each tracked joint owns a three-marker cluster (origin + two axis markers).
The axis markers reveal the joint's local frame in world space; walking the
parent-before-child skeleton recovers each local rotation analytically.  Solved
rotations are projected onto the declared joint limits (with recorded violation
amounts) instead of extrapolating unconstrained.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .ingest import MarkerMapData, SkeletonData
from .math3d import matrix_to_rotvec, rotation_angle_between, rotvec_to_matrix
from .trajectory import TrajectoryResult


@dataclass
class IKResult:
    segment_id: str
    frame_count: int
    joint_order: list[str]
    rotvec: np.ndarray                # (F, J, 3) after limit projection (output)
    raw_rotvec: np.ndarray             # (F, J, 3) before projection
    rotations: np.ndarray              # (F, J, 3, 3) projected local rotations
    world_rotations: np.ndarray        # (F, J, 3, 3) accumulated world rotations
    limit_violations: list[dict[str, Any]] = field(default_factory=list)
    angle_errors_deg: np.ndarray | None = None   # (F, J) vs truth
    within_tolerance: np.ndarray | None = None   # (F, J) bool
    stats: dict[str, Any] = field(default_factory=dict)


def _normalize(vector: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm < 1e-12:
        return np.array([1.0, 0.0, 0.0])
    return vector / norm


def recover_joint_rotation(
    origin_position: np.ndarray,
    axis_x_position: np.ndarray,
    axis_y_position: np.ndarray,
    axis_x_offset_length: float,
    axis_y_offset_length: float,
    parent_world_rotation: np.ndarray,
) -> np.ndarray:
    """Recover the local rotation ``Q`` of one joint from its marker cluster.

    Marker geometry gives ``m_axis - p_origin = R_parent_world @ Q @ c_axis``.
    Orthonormalising the two measured directions yields the world frame
    ``D_world = R_parent_world @ Q``, hence ``Q = R_parent_world.T @ D_world``.
    """
    dx = _normalize((axis_x_position - origin_position) / max(axis_x_offset_length, 1e-9))
    dy_raw = (axis_y_position - origin_position) / max(axis_y_offset_length, 1e-9)
    dy = _normalize(dy_raw - float(dy_raw @ dx) * dx)
    dz = np.cross(dx, dy)
    dz = _normalize(dz)
    world_frame = np.column_stack([dx, dy, dz])  # columns are world basis images
    local_rotation = parent_world_rotation.T @ world_frame
    # Project the recovered frame product to SO(3) via SVD.  For M = U S Vh the
    # nearest rotation is U @ Vh (NOT V @ U.T, which is the inverse and is only
    # the Kabsch mapping formula for a cross-covariance matrix).
    u, _, vt = np.linalg.svd(local_rotation)
    rotation = u @ vt
    if np.linalg.det(rotation) < 0.0:
        correction = np.eye(3)
        correction[2, 2] = -1.0
        rotation = u @ correction @ vt
    return rotation


def project_to_limits(rotvec: np.ndarray, limits: np.ndarray) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Clamp rotation-vector components to per-axis limits; return violations."""
    projected = rotvec.copy()
    violations: list[dict[str, Any]] = []
    axis_names = ("x", "y", "z")
    for axis in range(3):
        low = float(limits[axis, 0])
        high = float(limits[axis, 1])
        value = float(projected[axis])
        if value < low:
            projected[axis] = low
            violations.append({"axis": axis_names[axis], "raw_rad": value,
                               "projected_rad": low, "violation_rad": low - value})
        elif value > high:
            projected[axis] = high
            violations.append({"axis": axis_names[axis], "raw_rad": value,
                               "projected_rad": high, "violation_rad": value - high})
    return projected, violations


def solve_segment_ik(
    trajectory: TrajectoryResult,
    marker_map: MarkerMapData,
    skeleton: SkeletonData,
    truth_angles: np.ndarray | None = None,
    tolerance_deg: float = 2.0,
) -> IKResult:
    frame_count = trajectory.frame_count
    joint_count = len(skeleton.order)
    smoothed = trajectory.smoothed

    cluster: list[dict[str, int]] = [{} for _ in range(joint_count)]
    offset_lengths: dict[int, dict[str, float]] = [{} for _ in range(joint_count)]
    for marker in marker_map.markers:
        joint_index = marker["joint_index"]
        cluster[joint_index][marker["role"]] = marker["marker_index"]
        offset_lengths[joint_index][marker["role"]] = float(np.linalg.norm(marker["local_offset_m"]))

    raw_rotvec = np.zeros((frame_count, joint_count, 3), dtype=np.float64)
    projected_rotvec = np.zeros((frame_count, joint_count, 3), dtype=np.float64)
    rotations = np.zeros((frame_count, joint_count, 3, 3), dtype=np.float64)
    world_rotations = np.zeros((frame_count, joint_count, 3, 3), dtype=np.float64)
    violations: list[dict[str, Any]] = []

    for frame in range(frame_count):
        for joint_index, joint_id in enumerate(skeleton.order):
            roles = cluster[joint_index]
            if not {"origin", "axis_x", "axis_y"} <= set(roles):
                from .errors import CorrespondenceError

                raise CorrespondenceError(
                    f"Joint {joint_id} lacks a complete marker cluster during IK.",
                    details={"joint": joint_id, "roles": roles})
            parent_index = int(skeleton.parent_indices[joint_index])
            parent_world = (world_rotations[frame, parent_index]
                            if parent_index >= 0 else np.eye(3, dtype=np.float64))
            rotation_raw = recover_joint_rotation(
                smoothed[frame, roles["origin"]],
                smoothed[frame, roles["axis_x"]],
                smoothed[frame, roles["axis_y"]],
                offset_lengths[joint_index]["axis_x"],
                offset_lengths[joint_index]["axis_y"],
                parent_world,
            )
            raw_rv = matrix_to_rotvec(rotation_raw)
            projected_rv, frame_violations = project_to_limits(raw_rv, skeleton.limits[joint_index])
            for violation in frame_violations:
                violations.append({
                    "frame": frame,
                    "joint_index": joint_index,
                    "joint_id": joint_id,
                    **violation,
                })
            projected_rotation = rotvec_to_matrix(projected_rv)
            raw_rotvec[frame, joint_index] = raw_rv
            projected_rotvec[frame, joint_index] = projected_rv
            rotations[frame, joint_index] = projected_rotation
            world_rotation = parent_world @ projected_rotation
            world_rotations[frame, joint_index] = world_rotation
            # Parent-before-child order guarantees world_rotations[parent] is filled.

    angle_errors_deg = None
    within_tolerance = None
    stats: dict[str, Any] = {
        "tolerance_deg": tolerance_deg,
        "limit_violation_count": len(violations),
        "max_limit_violation_rad": max((item["violation_rad"] for item in violations), default=0.0),
    }
    if truth_angles is not None:
        angle_errors_deg = np.zeros((frame_count, joint_count), dtype=np.float64)
        for frame in range(frame_count):
            for joint_index in range(joint_count):
                true_rotation = rotvec_to_matrix(truth_angles[frame, joint_index])
                angle_errors_deg[frame, joint_index] = np.degrees(
                    rotation_angle_between(rotations[frame, joint_index], true_rotation))
        within_tolerance = angle_errors_deg <= tolerance_deg
        arm_indices = [skeleton.order.index(name) for name in
                       ("shoulder_L", "elbow_L", "wrist_L", "hand_L",
                        "shoulder_R", "elbow_R", "wrist_R", "hand_R")]
        arm_errors = angle_errors_deg[:, arm_indices]
        stats.update({
            "angle_error_mean_deg": float(angle_errors_deg.mean()),
            "angle_error_p95_deg": float(np.percentile(angle_errors_deg, 95)),
            "angle_error_max_deg": float(angle_errors_deg.max()),
            "arm_angle_error_mean_deg": float(arm_errors.mean()),
            "arm_angle_error_p95_deg": float(np.percentile(arm_errors, 95)),
            "arm_angle_error_max_deg": float(arm_errors.max()),
            "within_tolerance_ratio": float(within_tolerance.mean()),
            "within_tolerance_frames_joints": int(within_tolerance.sum()),
            "total_frame_joints": int(within_tolerance.size),
            "per_joint_max_deg": {
                joint_id: float(angle_errors_deg[:, joint_index].max())
                for joint_index, joint_id in enumerate(skeleton.order)
            },
            "per_joint_mean_deg": {
                joint_id: float(angle_errors_deg[:, joint_index].mean())
                for joint_index, joint_id in enumerate(skeleton.order)
            },
        })

    return IKResult(
        segment_id=trajectory.segment_id, frame_count=frame_count,
        joint_order=list(skeleton.order), rotvec=projected_rotvec,
        raw_rotvec=raw_rotvec, rotations=rotations, world_rotations=world_rotations,
        limit_violations=violations, angle_errors_deg=angle_errors_deg,
        within_tolerance=within_tolerance, stats=stats,
    )


def fk_positions_per_frame(skeleton: SkeletonData, ik: IKResult) -> np.ndarray:
    """Joint world positions ``(F, J, 3)`` from the solved local rotations."""
    from .math3d import fk_world_matrices, world_joint_positions

    frame_count = ik.frame_count
    positions = np.zeros((frame_count, len(skeleton.order), 3), dtype=np.float64)
    for frame in range(frame_count):
        world_mats = fk_world_matrices(skeleton.rest_offsets, skeleton.parent_indices,
                                        ik.rotations[frame])
        positions[frame] = world_joint_positions(world_mats)
    return positions
