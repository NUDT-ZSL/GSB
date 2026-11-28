"""二维刚体变换（亚像素平移 + 旋转）的矩阵工具。

约定：所有变换均为 3x3 齐次矩阵，作用于 (x, y) 像素坐标，
其中 x 为列号、y 为行号。warp_image(img, M) 的输出满足
out(y, x) = img(M @ (x, y))，即 M 把输出图坐标映射到输入图坐标。
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import map_coordinates


def translation_matrix(tx: float, ty: float) -> np.ndarray:
    M = np.eye(3)
    M[0, 2] = tx
    M[1, 2] = ty
    return M


def rotation_matrix_about(angle_deg: float, cx: float, cy: float) -> np.ndarray:
    """绕中心 (cx, cy) 旋转 angle_deg 度（数学正方向）的坐标变换。"""
    a = np.deg2rad(angle_deg)
    c, s = np.cos(a), np.sin(a)
    R = np.array([[c, -s, 0.0], [s, c, 0.0], [0.0, 0.0, 1.0]])
    T1 = translation_matrix(-cx, -cy)
    T2 = translation_matrix(cx, cy)
    return T2 @ R @ T1


def compose(dx: float, dy: float, angle_deg: float, cx: float, cy: float) -> np.ndarray:
    """x' = R_c(angle) @ x + (dx, dy) 形式的刚体变换。"""
    M = rotation_matrix_about(angle_deg, cx, cy)
    M[0, 2] += dx
    M[1, 2] += dy
    return M


def apply_to_points(M: np.ndarray, xs: np.ndarray, ys: np.ndarray):
    xs = np.asarray(xs, float).ravel()
    ys = np.asarray(ys, float).ravel()
    pts = np.vstack([xs, ys, np.ones(xs.size)])
    out = M @ pts
    return out[0], out[1]


def warp_image(img: np.ndarray, M: np.ndarray, out_shape=None,
               order: int = 1, mode: str = "nearest") -> np.ndarray:
    """out(y, x) = img(M @ (x, y))，双线性(order=1)或三次(order=3)采样。"""
    if out_shape is None:
        out_shape = img.shape
    h, w = out_shape
    yy, xx = np.mgrid[0:h, 0:w]
    xs, ys = apply_to_points(M, xx.astype(float), yy.astype(float))
    out = map_coordinates(img, [ys, xs], order=order, mode=mode)
    return out.reshape(h, w)


def lr_to_hr_matrix(scale: int) -> np.ndarray:
    """低分辨率像素坐标 -> 高分辨率像素坐标的相似变换。

    LR 像素 (u, v) 中心对应 HR 坐标 scale*(u+0.5)-0.5。
    """
    off = (scale - 1) / 2.0
    return np.array([[scale, 0.0, off],
                     [0.0, scale, off],
                     [0.0, 0.0, 1.0]])


def decompose(M: np.ndarray, cx: float, cy: float):
    """把 T(t) @ R_c(theta) 形式的矩阵分解为 (dx, dy, theta_deg)。"""
    R = M[:2, :2]
    theta = float(np.rad2deg(np.arctan2(R[1, 0], R[0, 0])))
    a = np.deg2rad(theta)
    c, s = np.cos(a), np.sin(a)
    Rm = np.array([[c, -s], [s, c]])
    t = M[:2, 2] - (np.eye(2) - Rm) @ np.array([cx, cy])
    return float(t[0]), float(t[1]), theta
