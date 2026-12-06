"""逐关节角度裁决与骨骼链正向运动学。

钳制约定（业务要求 2）：
- ``angle_clamped = clip(angle_input, limit_min, limit_max)``；
- 越界方向：输入 < 下界为 ``below_lower``，输入 > 上界为 ``above_upper``；
- 有符号越界量 ``overflow_signed_deg = angle_input - angle_clamped``
  （钳制前减钳制后）：越过下界时为负，越过上界时为正；
- 未越限关节 ``angle_clamped == angle_input`` 且越限量恰为 0，
  因此后续投影使用的角度与钳制结果严格一致。

正向运动学（业务要求 3）采用标准骨骼累乘变换：
``W_j = W_parent · T(offset_j) · Rz(theta_j_clamped)``，
根关节 ``W_root = T(position_root) · Rz(theta_root)``。
关节世界位置取 ``W_j`` 的平移分量；关节角即该枢轴相对父帧的旋转，
沿链累乘得到各关节世界位姿。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def clamp_angle(
    angle_input: float, limit_min: float, limit_max: float
) -> dict[str, float | str]:
    """对单个关节做限位钳制，返回裁决明细。"""
    angle = float(angle_input)
    lo = float(limit_min)
    hi = float(limit_max)
    if angle < lo:
        clamped = lo
        direction = "below_lower"
    elif angle > hi:
        clamped = hi
        direction = "above_upper"
    else:
        clamped = angle
        direction = "within_limit"
    overflow_signed = angle - clamped
    return {
        "angle_input_deg": angle,
        "angle_clamped_deg": float(clamped),
        "direction": direction,
        "overflow_signed_deg": float(overflow_signed),
        "overflow_abs_deg": float(abs(overflow_signed)),
    }


def _rot2(angle_deg: float) -> np.ndarray:
    rad = math.radians(angle_deg)
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    return np.array([[cos_a, -sin_a], [sin_a, cos_a]], dtype=float)


def forward_kinematics(
    joints: list[dict[str, Any]], angles_by_id: dict[str, float]
) -> tuple[dict[str, np.ndarray], dict[str, np.ndarray], dict[str, float]]:
    """沿骨骼链累乘变换，返回 (世界XY位置, 3x3齐次矩阵, 累计旋转角)。"""
    by_id = {joint["id"]: joint for joint in joints}
    matrices: dict[str, np.ndarray] = {}
    cumulative_rotation: dict[str, float] = {}

    def resolve(joint_id: str) -> np.ndarray:
        if joint_id in matrices:
            return matrices[joint_id]
        joint = by_id[joint_id]
        theta = float(angles_by_id[joint_id])
        rotation = _rot2(theta)
        homogeneous_rot = np.eye(3, dtype=float)
        homogeneous_rot[:2, :2] = rotation

        parent = joint["parent"]
        if parent is None:
            position = np.asarray(joint.get("position", [0.0, 0.0]), dtype=float)
            matrix = np.eye(3, dtype=float)
            matrix[:2, :2] = rotation
            matrix[:2, 2] = position
            cumulative_rotation[joint_id] = theta
        else:
            parent_matrix = resolve(parent)
            offset = np.asarray(joint.get("offset", [0.0, 0.0]), dtype=float)
            translate = np.eye(3, dtype=float)
            translate[:2, 2] = offset
            # W_j = W_parent @ T(offset) @ Rz(theta_j)
            matrix = parent_matrix @ translate @ homogeneous_rot
            cumulative_rotation[joint_id] = (
                cumulative_rotation[parent] + theta
            )
        matrices[joint_id] = matrix
        return matrix

    for joint in joints:
        resolve(joint["id"])

    positions = {
        joint_id: matrix[:2, 2].copy() for joint_id, matrix in matrices.items()
    }
    return positions, matrices, cumulative_rotation


def evaluate_posture(sample: dict[str, Any]) -> dict[str, Any]:
    """对全部关节执行钳制 + 两套 FK（钳制后 / 未钳制初始角度）。"""
    joints = sample["joints"]
    depth = {joint["id"]: 0 for joint in joints}
    # 深度直接由 schema 摘要给出更权威；这里按 parent 链兜底计算
    by_id = {joint["id"]: joint for joint in joints}

    def depth_of(joint_id: str) -> int:
        chain = 0
        current = by_id[joint_id]
        seen: set[str] = set()
        while current["parent"] is not None:
            if current["id"] in seen:
                break
            seen.add(current["id"])
            chain += 1
            current = by_id[current["parent"]]
        return chain

    clamp_records: dict[str, dict[str, float | str]] = {}
    clamped_angles: dict[str, float] = {}
    raw_angles: dict[str, float] = {}
    overflow_items: list[dict[str, Any]] = []

    for joint in joints:
        jid = joint["id"]
        verdict = clamp_angle(
            joint["angle_deg"],
            float(joint["limit_min_deg"]),
            float(joint["limit_max_deg"]),
        )
        clamp_records[jid] = verdict
        clamped_angles[jid] = float(verdict["angle_clamped_deg"])
        raw_angles[jid] = float(joint["angle_deg"])
        if verdict["direction"] != "within_limit":
            overflow_items.append(
                {
                    "joint_id": jid,
                    "joint_name": joint.get("name", ""),
                    "parent_id": joint["parent"],
                    "depth": depth_of(jid),
                    "direction": verdict["direction"],
                    "angle_input_deg": verdict["angle_input_deg"],
                    "angle_clamped_deg": verdict["angle_clamped_deg"],
                    "limit_min_deg": float(joint["limit_min_deg"]),
                    "limit_max_deg": float(joint["limit_max_deg"]),
                    "overflow_signed_deg": verdict["overflow_signed_deg"],
                    "overflow_abs_deg": verdict["overflow_abs_deg"],
                    "region_id": None,
                    "pixel_xy": None,
                    "unclamped_pixel_xy": None,
                }
            )

    clamped_positions, clamped_matrices, clamped_beta = forward_kinematics(
        joints, clamped_angles
    )
    raw_positions, raw_matrices, raw_beta = forward_kinematics(
        joints, raw_angles
    )

    joint_reports = []
    for joint in joints:
        jid = joint["id"]
        verdict = clamp_records[jid]
        joint_reports.append(
            {
                "joint_id": jid,
                "joint_name": joint.get("name", ""),
                "parent_id": joint["parent"],
                "depth": depth_of(jid),
                "angle_input_deg": verdict["angle_input_deg"],
                "angle_clamped_deg": verdict["angle_clamped_deg"],
                "limit_interval": [
                    float(joint["limit_min_deg"]),
                    float(joint["limit_max_deg"]),
                ],
                "direction": verdict["direction"],
                "overflow_signed_deg": verdict["overflow_signed_deg"],
                "overflow_abs_deg": verdict["overflow_abs_deg"],
                "world_xy_clamped": [
                    float(clamped_positions[jid][0]),
                    float(clamped_positions[jid][1]),
                ],
                "world_xy_unclamped": [
                    float(raw_positions[jid][0]),
                    float(raw_positions[jid][1]),
                ],
                "cumulative_rotation_clamped_deg": float(clamped_beta[jid]),
                "bone_width": float(joint.get("bone_width", 6.0)),
                "radius": float(joint.get("radius", 4.0)),
            }
        )

    return {
        "joint_reports": joint_reports,
        "overflow_items": overflow_items,
        "clamped_positions": clamped_positions,
        "raw_positions": raw_positions,
        "clamped_angles": clamped_angles,
        "raw_angles": raw_angles,
    }
