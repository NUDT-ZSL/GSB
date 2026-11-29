"""sRGB、CIELAB 与 CIEDE2000 色彩运算。"""

from __future__ import annotations

import numpy as np

D65_WHITE = np.array([0.95047, 1.00000, 1.08883], dtype=np.float64)

_SRGB_TO_XYZ = np.array(
    [
        [0.4124564, 0.3575761, 0.1804375],
        [0.2126729, 0.7151522, 0.0721750],
        [0.0193339, 0.1191920, 0.9503041],
    ],
    dtype=np.float64,
)
_XYZ_TO_SRGB = np.linalg.inv(_SRGB_TO_XYZ)


def srgb_to_linear(value: np.ndarray | float) -> np.ndarray:
    value = np.asarray(value, dtype=np.float64)
    return np.where(value <= 0.04045, value / 12.92, ((value + 0.055) / 1.055) ** 2.4)


def linear_to_srgb(value: np.ndarray | float) -> np.ndarray:
    value = np.clip(np.asarray(value, dtype=np.float64), 0.0, 1.0)
    return np.where(value <= 0.0031308, value * 12.92, 1.055 * value ** (1.0 / 2.4) - 0.055)


def srgb_to_linear_rgb(rgb: np.ndarray) -> np.ndarray:
    return srgb_to_linear(np.asarray(rgb, dtype=np.float64))


def linear_rgb_to_srgb(rgb: np.ndarray) -> np.ndarray:
    return linear_to_srgb(np.asarray(rgb, dtype=np.float64))


def linear_rgb_to_xyz(rgb: np.ndarray) -> np.ndarray:
    rgb = np.asarray(rgb, dtype=np.float64)
    return rgb @ _SRGB_TO_XYZ.T


def xyz_to_linear_rgb(xyz: np.ndarray) -> np.ndarray:
    xyz = np.asarray(xyz, dtype=np.float64)
    return xyz @ _XYZ_TO_SRGB.T


def _f_lab(t: np.ndarray) -> np.ndarray:
    delta = 6.0 / 29.0
    return np.where(t > delta**3, np.cbrt(t), t / (3.0 * delta**2) + 4.0 / 29.0)


def _f_inv_lab(t: np.ndarray) -> np.ndarray:
    delta = 6.0 / 29.0
    return np.where(t > delta, t**3, 3.0 * delta**2 * (t - 4.0 / 29.0))


def linear_rgb_to_lab(rgb: np.ndarray) -> np.ndarray:
    """线性 sRGB（D65）转 CIELAB，支持任意前导维度。"""
    rgb = np.asarray(rgb, dtype=np.float64)
    xyz = linear_rgb_to_xyz(np.clip(rgb, 0.0, None)) / D65_WHITE
    fxyz = _f_lab(xyz)
    lab = np.empty_like(fxyz)
    lab[..., 0] = 116.0 * fxyz[..., 1] - 16.0
    lab[..., 1] = 500.0 * (fxyz[..., 0] - fxyz[..., 1])
    lab[..., 2] = 200.0 * (fxyz[..., 1] - fxyz[..., 2])
    return lab


def lab_to_linear_rgb(lab: np.ndarray) -> np.ndarray:
    lab = np.asarray(lab, dtype=np.float64)
    fy = (lab[..., 0] + 16.0) / 116.0
    fx = fy + lab[..., 1] / 500.0
    fz = fy - lab[..., 2] / 200.0
    xyz = np.stack([_f_inv_lab(fx), _f_inv_lab(fy), _f_inv_lab(fz)], axis=-1)
    return np.clip(xyz_to_linear_rgb(xyz * D65_WHITE), 0.0, 1.0)


def lab_to_srgb8(lab: np.ndarray) -> np.ndarray:
    rgb = linear_rgb_to_srgb(lab_to_linear_rgb(lab))
    return np.rint(np.clip(rgb, 0.0, 1.0) * 255.0).astype(np.uint8)


def delta_e_76(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    lab1 = np.asarray(lab1, dtype=np.float64)
    lab2 = np.asarray(lab2, dtype=np.float64)
    return np.linalg.norm(lab1 - lab2, axis=-1)


def delta_e_00(lab1: np.ndarray, lab2: np.ndarray) -> np.ndarray:
    """CIEDE2000 色差，支持单个或批量 Lab 数组。"""
    lab1 = np.asarray(lab1, dtype=np.float64)
    lab2 = np.asarray(lab2, dtype=np.float64)
    lab1, lab2 = np.broadcast_arrays(lab1, lab2)
    L1, a1, b1 = np.moveaxis(lab1, -1, 0)
    L2, a2, b2 = np.moveaxis(lab2, -1, 0)

    C1 = np.hypot(a1, b1)
    C2 = np.hypot(a2, b2)
    C_bar = (C1 + C2) / 2.0
    G = 0.5 * (1.0 - np.sqrt(C_bar**7 / (C_bar**7 + 25.0**7)))
    a1p = (1.0 + G) * a1
    a2p = (1.0 + G) * a2
    C1p = np.hypot(a1p, b1)
    C2p = np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360.0
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360.0

    dLp = L2 - L1
    dCp = C2p - C1p
    dh = h2p - h1p
    dh = np.where(dh > 180.0, dh - 360.0, np.where(dh < -180.0, dh + 360.0, dh))
    dHp = 2.0 * np.sqrt(C1p * C2p) * np.sin(np.radians(dh / 2.0))

    Lp_bar = (L1 + L2) / 2.0
    Cp_bar = (C1p + C2p) / 2.0
    hsum = h1p + h2p
    hdiff = np.abs(h1p - h2p)
    hp_bar = np.where(
        C1p * C2p == 0.0,
        hsum,
        np.where(hdiff <= 180.0, hsum / 2.0, np.where(hsum < 360.0, (hsum + 360.0) / 2.0, (hsum - 360.0) / 2.0)),
    )

    T = (
        1.0
        - 0.17 * np.cos(np.radians(hp_bar - 30.0))
        + 0.24 * np.cos(np.radians(2.0 * hp_bar))
        + 0.32 * np.cos(np.radians(3.0 * hp_bar + 6.0))
        - 0.20 * np.cos(np.radians(4.0 * hp_bar - 63.0))
    )
    d_theta = 30.0 * np.exp(-((hp_bar - 275.0) / 25.0) ** 2)
    R_C = 2.0 * np.sqrt(Cp_bar**7 / (Cp_bar**7 + 25.0**7))
    S_L = 1.0 + (0.015 * (Lp_bar - 50.0) ** 2) / np.sqrt(20.0 + (Lp_bar - 50.0) ** 2)
    S_C = 1.0 + 0.045 * Cp_bar
    S_H = 1.0 + 0.015 * Cp_bar * T
    R_T = -np.sin(np.radians(2.0 * d_theta)) * R_C

    term_l = dLp / S_L
    term_c = dCp / S_C
    term_h = dHp / S_H
    return np.sqrt(np.maximum(term_l**2 + term_c**2 + term_h**2 + R_T * term_c * term_h, 0.0))


def delta_e_00_scalar(lab1: np.ndarray, lab2: np.ndarray) -> float:
    return float(delta_e_00(np.asarray(lab1), np.asarray(lab2)))


def lab_dispersion(labs: np.ndarray) -> float:
    """三点或多样本 Lab 的平均两两 CIEDE2000 离散度。"""
    labs = np.asarray(labs, dtype=np.float64)
    if len(labs) < 2:
        return 0.0
    values = []
    for i in range(len(labs)):
        for j in range(i + 1, len(labs)):
            values.append(delta_e_00_scalar(labs[i], labs[j]))
    return float(np.mean(values))


def hue_angle_deg(lab_delta: np.ndarray) -> float:
    delta = np.asarray(lab_delta, dtype=np.float64)
    return float(np.degrees(np.arctan2(delta[2], delta[1])) % 360.0)

