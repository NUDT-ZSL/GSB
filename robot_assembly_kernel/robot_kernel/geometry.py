"""机械臂关节的固定步长运动学与区间工具（纯函数，无状态）。

所有角度单位均为度，逻辑时刻为整数 tick。推进规则在全项目（生成器服务端
模型、客户端预测器、回滚重演、独立参考预测器）中保持同一定义：

``move_toward(x, g, step)`` 把关节角 ``x`` 向目标角 ``g`` 移动至多
``step`` 度；若剩余距离不超过步长则直接吸附到目标角。
"""

from __future__ import annotations

import math
from typing import Mapping, Sequence


def move_toward(current: float, target: float, step: float) -> float:
    """朝 ``target`` 以固定步长 ``step`` 推进一个逻辑时刻。"""
    current = float(current)
    target = float(target)
    step = float(step)
    delta = target - current
    if abs(delta) <= step:
        return target
    return current + math.copysign(step, delta)


def advance_angles(
    angles: Mapping[str, float],
    targets: Mapping[str, float],
    joint_ids: Sequence[str],
    step: float,
) -> dict[str, float]:
    """按固定关节顺序对所有关节执行一次固定步长推进。"""
    return {
        joint_id: move_toward(angles[joint_id], targets[joint_id], step)
        for joint_id in joint_ids
    }


def tolerance_bounds(target_deg: float, tol_deg: float) -> tuple[float, float]:
    """目标容忍闭区间 ``[target-tol, target+tol]``。"""
    target = float(target_deg)
    tol = float(tol_deg)
    return target - tol, target + tol


def angle_interval_side(
    angle: float, lower: float, upper: float
) -> tuple[str, float, float]:
    """返回角度相对闭区间的位置与边界差值。

    返回 ``(side, boundary_delta, outside_distance)``：
    - 区间内（含端点）：``side="inside"``，两个差值均为 0；
    - 低于下端点：``boundary_delta = angle - lower``（<=0）；
    - 高于上端点：``boundary_delta = angle - upper``（>=0）。
    端点按包含处理，``angle == lower/upper`` 视为达标。
    """
    angle = float(angle)
    lower = float(lower)
    upper = float(upper)
    if lower <= angle <= upper:
        return "inside", 0.0, 0.0
    if angle < lower:
        return "below_lower", angle - lower, lower - angle
    return "above_upper", angle - upper, angle - upper


def max_abs_diff(
    left: Mapping[str, float],
    right: Mapping[str, float],
    joint_ids: Sequence[str],
) -> tuple[float, str]:
    """按固定关节顺序返回最大绝对偏差及其首个达到该最大值的关节。"""
    worst_value = -1.0
    worst_joint = joint_ids[0]
    for joint_id in joint_ids:
        delta = abs(float(left[joint_id]) - float(right[joint_id]))
        if delta > worst_value:
            worst_value = delta
            worst_joint = joint_id
    return worst_value, worst_joint
