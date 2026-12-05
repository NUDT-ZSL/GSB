"""解析公式独立核对与能量守恒检查。

这里的方位旋转使用标量 ``math`` 逐分量展开公式，与 :mod:`signmath.spatial`
中的向量化矩阵路径相互独立，用于验收“解析声源方位公式”。
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .config import Config
from .spatial import focal_pixels


def analytical_pixel_angles_scalar(cx: float, cy: float, cfg: Config) -> tuple[float, float]:
    """由像素框中心直接解析计算世界方位角/仰角（独立于 spatial 的向量实现）。"""
    f_px = focal_pixels(cfg)
    dx = cx - cfg.width / 2.0
    dy_up = cfg.height / 2.0 - cy
    az = math.degrees(math.atan2(dx, f_px))  # Z=-f_px，故 atan2(X, -Z)=atan2(dx, f)
    el = math.degrees(math.atan2(dy_up, math.hypot(dx, f_px)))
    return az, el


def analytical_rotate_angles_scalar(az_world_deg: float, el_world_deg: float,
                                   yaw_deg: float, pitch_deg: float) -> tuple[float, float]:
    """解析地把世界方位/仰角按头部姿态旋转到头部坐标系。

    先由角度重建世界单位向量，再显式展开 ``R_x(-φ) R_y(-ψ)``：

    ``x_h = cψ x - sψ z``
    ``y_h = cφ y + sφ (sψ x + cψ z)``
    ``z_h = -sφ y + cφ (sψ x + cψ z)``

    最后用 ``az=atan2(x_h,-z_h)``、``el=atan2(y_h,hypot(x_h,z_h))`` 取回角度。
    """
    az = math.radians(az_world_deg)
    el = math.radians(el_world_deg)
    x = math.cos(el) * math.sin(az)
    y = math.sin(el)
    z = -math.cos(el) * math.cos(az)

    psi = math.radians(yaw_deg)
    phi = math.radians(pitch_deg)
    cpsi, spsi = math.cos(psi), math.sin(psi)
    cphi, sphi = math.cos(phi), math.sin(phi)

    z1 = spsi * x + cpsi * z
    x_h = cpsi * x - spsi * z
    y_h = cphi * y + sphi * z1
    z_h = -sphi * y + cphi * z1

    az_head = math.degrees(math.atan2(x_h, -z_h))
    el_head = math.degrees(math.atan2(y_h, math.hypot(x_h, z_h)))
    return az_head, el_head


def check_azimuth_consistency(sample, boxes: np.ndarray, spatial: dict[str, Any],
                              cfg: Config) -> dict[str, Any]:
    """核对像素->世界方位公式与头部旋转后的方位角/仰角。"""
    angle_violations: list[dict[str, Any]] = []
    pixel_checks = 0
    rotation_checks = 0
    max_world_diff = 0.0
    max_rotation_diff = 0.0

    for row, frame_index in enumerate(spatial["frame_indices"]):
        yaw = float(sample.head[int(frame_index), 0])
        pitch = float(sample.head[int(frame_index), 1])
        for obj_index in range(boxes.shape[0]):
            box = boxes[obj_index, int(frame_index)]
            if int(box[0]) < 0:
                continue
            cx = float(box[0] + box[2] / 2.0)
            cy = float(box[1] + box[3] / 2.0)

            expected_world_az, expected_world_el = analytical_pixel_angles_scalar(cx, cy, cfg)
            actual_world_az = float(spatial["world_az"][row, obj_index])
            actual_world_el = float(spatial["world_el"][row, obj_index])
            pixel_checks += 1
            world_diff = max(abs(actual_world_az - expected_world_az),
                             abs(actual_world_el - expected_world_el))
            max_world_diff = max(max_world_diff, world_diff)
            if world_diff > cfg.angle_tol_deg:
                angle_violations.append({
                    "frame": int(frame_index), "object_index": obj_index,
                    "kind": "world_angle", "field": "az/el",
                    "expected": [expected_world_az, expected_world_el],
                    "actual": [actual_world_az, actual_world_el],
                    "diff_deg": world_diff,
                })

            expected_head_az, expected_head_el = analytical_rotate_angles_scalar(
                expected_world_az, expected_world_el, yaw, pitch
            )
            actual_head_az = float(spatial["head_az"][row, obj_index])
            actual_head_el = float(spatial["head_el"][row, obj_index])
            rotation_checks += 1
            rot_diff = max(
                abs(_wrap_angle_diff(actual_head_az, expected_head_az)),
                abs(actual_head_el - expected_head_el),
            )
            max_rotation_diff = max(max_rotation_diff, rot_diff)
            if rot_diff > cfg.angle_tol_deg:
                angle_violations.append({
                    "frame": int(frame_index), "object_index": obj_index,
                    "kind": "head_rotation", "field": "az/el",
                    "yaw_deg": yaw, "pitch_deg": pitch,
                    "expected": [expected_head_az, expected_head_el],
                    "actual": [actual_head_az, actual_head_el],
                    "diff_deg": rot_diff,
                })

    return {
        "pixel_angle_checks": pixel_checks,
        "rotation_angle_checks": rotation_checks,
        "max_world_angle_diff_deg": max_world_diff,
        "max_rotation_angle_diff_deg": max_rotation_diff,
        "tolerance_deg": cfg.angle_tol_deg,
        "violations": angle_violations,
    }


def _wrap_angle_diff(a: float, b: float) -> float:
    return abs((a - b + 180.0) % 360.0 - 180.0)


def check_energy_conservation(spatial: dict[str, Any], cfg: Config) -> dict[str, Any]:
    """核对每个时刻每个声源的 VBAP 平方和为 1，且最终增益平方和等于 (w·att)^2。"""
    violations: list[dict[str, Any]] = []
    checks = 0
    max_pan_rel_err = 0.0
    max_gain_rel_err = 0.0
    out_of_bounds_times: list[dict[str, Any]] = []

    pan = spatial["pan"]
    gains = spatial["gains"]
    weights = spatial["weights"]
    attenuations = spatial["attenuation"]
    frame_indices = spatial["frame_indices"]

    for row, frame_index in enumerate(frame_indices):
        time_s = round(float(frame_index) / cfg.fps, 6)
        for obj_index in range(pan.shape[1]):
            pan_energy = float(np.sum(pan[row, obj_index] ** 2))
            gain_energy = float(np.sum(gains[row, obj_index] ** 2))
            expected_gain_energy = float((weights[row, obj_index] * attenuations[row, obj_index]) ** 2)
            checks += 1

            direction_valid = not np.isnan(spatial["world_az"][row, obj_index])
            if direction_valid:
                pan_err = abs(pan_energy - 1.0)
                max_pan_rel_err = max(max_pan_rel_err, pan_err)
                if pan_err > cfg.energy_tol_rel:
                    item = {
                        "frame": int(frame_index), "time_s": time_s,
                        "object_index": obj_index, "check": "vbap_sum_squares",
                        "actual": pan_energy, "expected": 1.0, "abs_error": pan_err,
                    }
                    violations.append(item)
                    out_of_bounds_times.append(item)

            scale = max(1.0, expected_gain_energy)
            gain_err = abs(gain_energy - expected_gain_energy) / scale
            max_gain_rel_err = max(max_gain_rel_err, gain_err)
            if gain_err > cfg.energy_tol_rel:
                item = {
                    "frame": int(frame_index), "time_s": time_s,
                    "object_index": obj_index, "check": "channel_gain_sum_squares",
                    "actual": gain_energy, "expected": expected_gain_energy,
                    "rel_error": gain_err,
                }
                violations.append(item)
                out_of_bounds_times.append(item)

    return {
        "energy_checks": checks,
        "pan_sum_squares_max_abs_error": max_pan_rel_err,
        "gain_energy_max_rel_error": max_gain_rel_err,
        "tolerance_rel": cfg.energy_tol_rel,
        "violation_count": len(violations),
        "violations": violations,
        "out_of_bounds_times": out_of_bounds_times,
    }
