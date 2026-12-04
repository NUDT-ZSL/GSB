"""相机成像不均的解析模型（生成器真值与校正算法共用同一套定义）。

画面上的总乘性衰减为两部分：
1. 偏心径向暗角 ``attenuation_radial``：镜头偏心导致的径向增益衰减，
   对称中心 ``(cx_ratio*W, cy_ratio*H)`` 相对画面中心偏移，使左上角最远最暗；
2. 标定板照度场 ``light_atten``：沿输送方向（图像 y 轴，远端在 y=0 一侧）
   照明距离拉长造成的整体变暗，叠加温和的横向灯照曲率。

``gain_radial = 1 / attenuation_radial`` 即平场除法使用的径向校正增益，
其全场峰值 ``gain_peak`` 用于限制估计增益上限（真值峰值的 1.2 倍）。
"""
from __future__ import annotations

import math
from typing import Any, Dict

import numpy as np


def default_camera_specs() -> Dict[str, Dict[str, Any]]:
    """两台相机的暗角/照度真值参数（固定种子数据集的一部分）。"""
    return {
        "cam_main": {
            "cx_ratio": 0.72,
            "cy_ratio": 0.66,
            "p2": 0.36,
            "p4": 0.16,
        "light_d1": 0.07,
            "light_d2": 0.00,
        "light_lx": 0.02,
            "light_cx_ratio": 0.50,
            "illum_scale": 900.0,
        },
        "cam_side": {
            "cx_ratio": 0.30,
            "cy_ratio": 0.42,
            "p2": 0.26,
            "p4": 0.10,
        "light_d1": 0.06,
            "light_d2": 0.02,
        "light_lx": 0.03,
            "light_cx_ratio": 0.50,
            "illum_scale": 880.0,
        },
    }


def radial_coordinates(width: int, height: int, params: Dict[str, Any]) -> Dict[str, np.ndarray]:
    cx = params["cx_ratio"] * width
    cy = params["cy_ratio"] * height
    r0 = 0.5 * math.hypot(width, height)
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
    rx = (xs - cx) / r0
    ry = (ys - cy) / r0
    r2 = rx * rx + ry * ry
    return {"x": xs, "y": ys, "rx": rx, "ry": ry, "r2": r2, "r": np.sqrt(r2), "r0": r0, "cx": cx, "cy": cy}


def camera_fields(width: int, height: int, params: Dict[str, Any]) -> Dict[str, np.ndarray | float]:
    """计算给定相机参数下的全部真值场（H×W 浮点数组）与标量峰值。"""
    coords = radial_coordinates(width, height, params)
    r2 = coords["r2"]
    p2 = float(params.get("p2", 0.0))
    p4 = float(params.get("p4", 0.0))

    attenuation_radial = 1.0 / (1.0 + p2 * r2 + p4 * r2 * r2)
    gain_radial = 1.0 / attenuation_radial

    ys = coords["y"]
    xs = coords["x"]
    t_dist = (height - 1 - ys) / max(height - 1, 1)  # 远端(y=0)=1，近端(y=H-1)=0
    dist = 1.0 - float(params.get("light_d1", 0.0)) * t_dist - float(params.get("light_d2", 0.0)) * t_dist ** 2
    lcx = float(params.get("light_cx_ratio", 0.5)) * width
    xn = (xs - lcx) / (0.5 * width)
    x_curve = 1.0 - float(params.get("light_lx", 0.0)) * xn * xn
    light_atten = dist * x_curve
    illuminance = float(params.get("illum_scale", 900.0)) * light_atten

    combined = attenuation_radial * light_atten
    gain_peak = float(np.max(gain_radial))
    return {
        "attenuation_radial": attenuation_radial.astype(np.float64),
        "gain_radial": gain_radial.astype(np.float64),
        "light_atten": light_atten.astype(np.float64),
        "illuminance": illuminance.astype(np.float64),
        "combined_attenuation": combined.astype(np.float64),
        "gain_peak": gain_peak,
        "cx_px": float(coords["cx"]),
        "cy_px": float(coords["cy"]),
        "r0": float(coords["r0"]),
    }


def illuminance_at(points_xy: np.ndarray, width: int, height: int, params: Dict[str, Any]) -> np.ndarray:
    """对标定板测量点坐标直接解析求值照度真值（向量化）。"""
    pts = np.asarray(points_xy, dtype=np.float64)
    x = pts[:, 0]
    y = pts[:, 1]
    t_dist = (height - 1 - y) / max(height - 1, 1)
    dist = 1.0 - float(params.get("light_d1", 0.0)) * t_dist - float(params.get("light_d2", 0.0)) * t_dist ** 2
    lcx = float(params.get("light_cx_ratio", 0.5)) * width
    xn = (x - lcx) / (0.5 * width)
    x_curve = 1.0 - float(params.get("light_lx", 0.0)) * xn * xn
    return float(params.get("illum_scale", 900.0)) * dist * x_curve


def event_params_merge(base: Dict[str, Any], changes: Dict[str, Any]) -> Dict[str, Any]:
    """把事件中的参数变更合并进相机暗角参数副本。"""
    merged = dict(base)
    for key, value in changes.items():
        if key.startswith("_"):
            continue
        merged[key] = value
    return merged
