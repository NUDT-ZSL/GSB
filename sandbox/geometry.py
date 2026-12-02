"""二维仿射变换与重采样工具。

坐标约定：x 为列、y 为行，与像素索引 ``[row, col]`` 对应。
仿射变换以 2x3 矩阵 ``A`` 表示：

    [x']   [a0 a1 a2] [x]
    [y'] = [a3 a4 a5] [y; 1]
"""

from __future__ import annotations

import numpy as np


def affine_forward(matrix: np.ndarray, x: np.ndarray, y: np.ndarray):
    """对坐标数组施加仿射变换。"""
    matrix = np.asarray(matrix, dtype=np.float64)
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    xp = matrix[0, 0] * x + matrix[0, 1] * y + matrix[0, 2]
    yp = matrix[1, 0] * x + matrix[1, 1] * y + matrix[1, 2]
    return xp, yp


def affine_inverse(matrix: np.ndarray) -> np.ndarray:
    """返回仿射变换的逆变换矩阵。"""
    matrix = np.asarray(matrix, dtype=np.float64)
    linear = matrix[:, :2]
    shift = matrix[:, 2]
    inv_linear = np.linalg.inv(linear)
    inv_shift = -inv_linear @ shift
    out = np.empty((2, 3), dtype=np.float64)
    out[:, :2] = inv_linear
    out[:, 2] = inv_shift
    return out


def solve_affine(src_xy: np.ndarray, dst_xy: np.ndarray) -> np.ndarray:
    """由 >=3 组对应点最小二乘求解 src -> dst 仿射矩阵。

    src_xy / dst_xy 形状均为 (N, 2)，列为 (x, y)。
    """
    src_xy = np.asarray(src_xy, dtype=np.float64)
    dst_xy = np.asarray(dst_xy, dtype=np.float64)
    n = src_xy.shape[0]
    # 整体线性最小二乘同时解 x' 与 y' 两个映射
    x_design = np.zeros((2 * n, 6), dtype=np.float64)
    rhs = np.empty(2 * n, dtype=np.float64)
    for i in range(n):
        x, y = src_xy[i]
        x_design[2 * i] = (x, y, 1.0, 0.0, 0.0, 0.0)
        x_design[2 * i + 1] = (0.0, 0.0, 0.0, x, y, 1.0)
        rhs[2 * i] = dst_xy[i, 0]
        rhs[2 * i + 1] = dst_xy[i, 1]
    params, *_ = np.linalg.lstsq(x_design, rhs, rcond=None)
    return params.reshape(2, 3)


def point_residuals(matrix: np.ndarray, src_xy: np.ndarray, dst_xy: np.ndarray) -> np.ndarray:
    """逐控制点计算变换后到目标点的欧氏距离残差。"""
    pred_x, pred_y = affine_forward(matrix, src_xy[:, 0], src_xy[:, 1])
    return np.sqrt((pred_x - dst_xy[:, 0]) ** 2 + (pred_y - dst_xy[:, 1]) ** 2)


def resample_nearest(cat_tile: np.ndarray, inv_matrix: np.ndarray,
                     block_w: int, block_h: int,
                     origin=(0, 0)) -> np.ndarray:
    """用全局逆变换把统一网格区块坐标映射回分块像素，最近邻重采样类别。

    origin 为区块左上角在统一网格中的 (x=列, y=行) 全局坐标。
    """
    gx0, gy0 = origin
    gx, gy = np.meshgrid(np.arange(block_w) + gx0, np.arange(block_h) + gy0)
    sx, sy = affine_forward(inv_matrix, gx, gy)
    col = np.rint(sx).astype(np.int64)
    row = np.rint(sy).astype(np.int64)
    h, w = cat_tile.shape
    col = np.clip(col, 0, w - 1)
    row = np.clip(row, 0, h - 1)
    return cat_tile[row, col]


def resample_bilinear(elev_tile: np.ndarray, inv_matrix: np.ndarray,
                      block_w: int, block_h: int,
                      origin=(0, 0)) -> np.ndarray:
    """双线性重采样连续高程，坐标约定同 :func:`resample_nearest`。"""
    gx0, gy0 = origin
    gx, gy = np.meshgrid(np.arange(block_w) + gx0, np.arange(block_h) + gy0)
    sx, sy = affine_forward(inv_matrix, gx, gy)
    h, w = elev_tile.shape
    x0 = np.floor(sx).astype(np.int64)
    y0 = np.floor(sy).astype(np.int64)
    x1 = x0 + 1
    y1 = y0 + 1
    xc = np.clip(x0, 0, w - 1)
    x1c = np.clip(x1, 0, w - 1)
    yc = np.clip(y0, 0, h - 1)
    y1c = np.clip(y1, 0, h - 1)
    wx = np.clip(sx - x0, 0.0, 1.0)
    wy = np.clip(sy - y0, 0.0, 1.0)
    v00 = elev_tile[yc, xc]
    v01 = elev_tile[yc, x1c]
    v10 = elev_tile[y1c, xc]
    v11 = elev_tile[y1c, x1c]
    top = v00 * (1 - wx) + v01 * wx
    bottom = v10 * (1 - wx) + v11 * wx
    return (top * (1 - wy) + bottom * wy).astype(elev_tile.dtype)
