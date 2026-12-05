"""灯位姿态与光束方向向量计算（NumPy 实现）。

坐标轴约定（与 ``fixtures.json`` 的 ``coordinate_convention`` 一致，右手系，单位米）：
* ``+X``：舞台右侧（观众视角右手）
* ``+Y``：朝向观众（downstage）
* ``+Z``：竖直向上

姿态定义：
* 光束方向单位向量 ``d = normalize(target - position)``；
* 方位角 ``az = atan2(d.y, d.x)``，角度制并归一化到 ``[0, 360)``，零位为 ``+X``，
  向 ``+Y`` 为正；
* 俯仰角 ``el = asin(d.z)``（等价 ``atan2(d.z, hypot(d.x, d.y))``），
  零位为 XY 平面，向 ``+Z`` 为正，范围 ``[-90, 90]``。

本模块是解析侧实现；``truthmath.pose_independent`` 用纯 ``math`` 独立复算，
``verify`` 会逐采样点比对两者（容差 1e-9）。
"""
from __future__ import annotations

from typing import Any, Dict, Optional, Tuple

import numpy as np


AXIS_CONVENTION = {
    "units": "meter",
    "axes": {"x": "stage-right", "y": "toward-audience", "z": "up"},
    "handedness": "right-handed",
    "azimuth": "degrees, atan2(dy,dx) normalized to [0,360); zero=+X, positive toward +Y",
    "elevation": "degrees, asin(dz/|d|); zero=XY plane, positive toward +Z",
}


def vec_from_point(point: Dict[str, Any]) -> np.ndarray:
    return np.array(
        [float(point["x"]), float(point["y"]), float(point["z"])], dtype=np.float64
    )


def compute_pose(
    position: Dict[str, Any], target: Dict[str, Any]
) -> Dict[str, Any]:
    """由灯位坐标与瞄准目标计算方位角、俯仰角与光束单位向量。"""
    pos = vec_from_point(position)
    tgt = vec_from_point(target)
    delta = tgt - pos
    norm = float(np.linalg.norm(delta))
    if norm == 0.0:
        raise ValueError("灯位坐标与瞄准目标重合，光束方向未定义")
    direction = delta / norm
    direction = direction / np.linalg.norm(direction)  # 消除浮点归一化误差

    azimuth = float(np.degrees(np.arctan2(direction[1], direction[0]))) % 360.0
    elevation = float(
        np.degrees(np.arcsin(np.clip(direction[2], -1.0, 1.0)))
    )
    return {
        "azimuth_deg": azimuth,
        "elevation_deg": elevation,
        "direction_unit": {
            "x": float(direction[0]),
            "y": float(direction[1]),
            "z": float(direction[2]),
        },
        "distance_m": norm,
    }


def resolve_aim_target(
    cue: Dict[str, Any], fixture: Dict[str, Any]
) -> Optional[Dict[str, Any]]:
    """按 cue 级覆盖 -> cue 通用目标 -> 灯具台账默认目标的优先级取瞄准点。"""
    overrides = cue.get("aim_overrides") or {}
    override = overrides.get(fixture["fixture_id"])
    if override:
        return override
    if cue.get("aim_target"):
        return cue["aim_target"]
    beam = fixture.get("beam") or {}
    return beam.get("aim_target")


def missing_coordinate_fields(fixture: Dict[str, Any]) -> list[str]:
    """返回灯具缺失/为空的坐标字段名列表（可定位缺参记录用）。"""
    position = fixture.get("position")
    if position is None:
        return ["position"]
    missing = []
    for axis in ("x", "y", "z"):
        if position.get(axis) is None:
            missing.append(f"position.{axis}")
    return missing


def pose_tuple(pose: Dict[str, Any]) -> Tuple[float, float, float, float, float]:
    d = pose["direction_unit"]
    return (
        pose["azimuth_deg"],
        pose["elevation_deg"],
        d["x"],
        d["y"],
        d["z"],
    )
