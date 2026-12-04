"""泽尼克多项式（Noll 归一化）投影拟合与斯特列尔比。"""
from __future__ import annotations

from math import factorial, sqrt

import numpy as np

# (名称, n, m, 类型)  类型: "z"=旋转对称, "cos"/"sin"=方位分量
TERMS = [
    ("piston",    0, 0, "z"),
    ("tilt_x",    1, 1, "cos"),
    ("tilt_y",    1, 1, "sin"),
    ("defocus",   2, 0, "z"),
    ("astig_x",   2, 2, "cos"),
    ("astig_y",   2, 2, "sin"),
    ("coma_x",    3, 1, "cos"),
    ("coma_y",    3, 1, "sin"),
    ("trefoil_x", 3, 3, "cos"),
    ("trefoil_y", 3, 3, "sin"),
    ("spherical", 4, 0, "z"),
    ("astig2_x",  4, 2, "cos"),
    ("astig2_y",  4, 2, "sin"),
    ("quadra_x",  4, 4, "cos"),
    ("quadra_y",  4, 4, "sin"),
]


def _radial(n, m, r):
    R = np.zeros_like(r, dtype=np.float64)
    for k in range((n - m) // 2 + 1):
        c = ((-1) ** k * factorial(n - k)
             / (factorial(k) * factorial((n + m) // 2 - k)
                * factorial((n - m) // 2 - k)))
        R = R + c * r ** (n - 2 * k)
    return R


def zernike_value(j, x, y):
    """第 j 项（0 起）Noll 归一化泽尼克值，x/y 为单位圆坐标。"""
    _, n, m, kind = TERMS[j]
    r = np.hypot(x, y)
    theta = np.arctan2(y, x)
    if m == 0:
        return sqrt(n + 1) * _radial(n, 0, r)
    base = sqrt(2 * (n + 1)) * _radial(n, m, r)
    return base * (np.cos(m * theta) if kind == "cos" else np.sin(m * theta))


def zernike_basis(x, y, n_terms):
    return np.stack([zernike_value(j, x, y) for j in range(n_terms)], axis=-1)


def zernike_projection(x, y, w, n_terms):
    """密采样单位圆上的正交投影：c_j = <W, Z_j> / <Z_j, Z_j>。"""
    Z = zernike_basis(x, y, n_terms)
    denom = np.mean(Z ** 2, axis=0)
    denom[denom == 0] = 1.0
    return np.mean(w[:, None] * Z, axis=0) / denom


def zernike_fit(x, y, w, n_terms):
    """散射光线点的最小二乘拟合。返回 (系数, 残差RMS, 秩)。"""
    Z = zernike_basis(x, y, n_terms)
    coeffs, _, rank, _ = np.linalg.lstsq(Z, w, rcond=None)
    fit = Z @ coeffs
    rms = float(np.sqrt(np.mean((w - fit) ** 2)))
    return coeffs, rms, int(rank)


def strehl_ratio(sigma_opd, wavelength):
    """Marechal 近似：S = exp(-(2*pi*sigma/lambda)^2)。"""
    return float(np.exp(-((2 * np.pi * sigma_opd / wavelength) ** 2)))


def piston_tilt_removed_std(x, y, w):
    """去除活塞与倾斜后的波前 RMS（斯特列尔比口径）。"""
    A = np.stack([np.ones_like(x), x, y], axis=-1)
    coeffs, _, _, _ = np.linalg.lstsq(A, w, rcond=None)
    return float(np.std(w - A @ coeffs))
