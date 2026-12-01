"""固定三次 B 样条基函数组。

所有批次与标准样使用同一份夹紧节点向量（见 ``config.bspline_knots``），
基函数本身不随批号、不随处理顺序变化。最小二乘系数由
``np.linalg.lstsq`` 确定性求解，给定相同输入与 NumPy 版本结果一致。
"""
from __future__ import annotations

import numpy as np


def bspline_design(t: np.ndarray, knots: list[float], degree: int = 3) -> np.ndarray:
    """计算 B 样条设计矩阵。

    返回形状 ``(len(t), len(knots) - degree - 1)`` 的矩阵 ``B``，
    其中 ``B[i, j] = N_{j,degree}(t[i])``，行和为 1（端点处理后）。
    """
    t = np.asarray(t, dtype=float)
    knots = [float(k) for k in knots]
    n_basis = len(knots) - degree - 1

    # 0 次基：半开区间 [k_i, k_{i+1})；重复节点产生的零长度区间自然为空。
    prev = np.zeros((t.shape[0], len(knots) - 1), dtype=float)
    last_nonzero_span = max(i for i in range(len(knots) - 1) if knots[i + 1] > knots[i])
    for i in range(len(knots) - 1):
        in_interval = (t >= knots[i]) & (t < knots[i + 1])
        prev[:, i] = in_interval.astype(float)
    # 右端点 t == knots[-1] 归入最后一个非零节点区间（夹紧端点约定）。
    endpoint_rows = t >= knots[-1]
    if np.any(endpoint_rows):
        prev[endpoint_rows, :] = 0.0
        prev[endpoint_rows, last_nonzero_span] = 1.0

    for d in range(1, degree + 1):
        n_cols = len(knots) - d - 1
        curr = np.zeros((t.shape[0], n_cols), dtype=float)
        for i in range(n_cols):
            den_left = knots[i + d] - knots[i]
            den_right = knots[i + d + 1] - knots[i + 1]
            if den_left > 0.0:
                left = (t - knots[i]) / den_left * prev[:, i]
            else:
                left = np.zeros_like(t)
            if den_right > 0.0:
                right = (knots[i + d + 1] - t) / den_right * prev[:, i + 1]
            else:
                right = np.zeros_like(t)
            curr[:, i] = left + right
        prev = curr

    design = prev
    if design.shape[1] != n_basis:  # 理论上不会发生，保留显式校验
        raise RuntimeError(f"B 样条基列数异常: {design.shape[1]} != {n_basis}")
    return design


def fit_bspline(
    t: np.ndarray,
    y: np.ndarray,
    knots: list[float],
    degree: int = 3,
) -> tuple[np.ndarray, np.ndarray]:
    """固定基函数组最小二乘平滑，返回 ``(系数, 设计矩阵)``。"""
    design = bspline_design(t, knots, degree)
    coef, *_ = np.linalg.lstsq(design, np.asarray(y, dtype=float), rcond=None)
    return coef, design


def eval_bspline(
    t: np.ndarray,
    knots: list[float],
    coef: np.ndarray,
    degree: int = 3,
) -> np.ndarray:
    """用系数在任意时刻网格上复算函数型表示。"""
    return bspline_design(t, knots, degree) @ np.asarray(coef, dtype=float)
