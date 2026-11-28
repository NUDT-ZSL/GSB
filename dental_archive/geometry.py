"""仿射几何与栅格化工具。

所有影像与掩码都使用同一套整数像素坐标 (row=y, col=x)，
反向扭曲统一在该网格上采样，从机制上杜绝半像素错位。
"""

from __future__ import annotations

import numpy as np


def affine_fit(src_pts: np.ndarray, dst_pts: np.ndarray) -> np.ndarray:
    """由对应点最小二乘估计 2x3 仿射矩阵 dst = A @ [src; 1]。

    参数为 (N, 2) 数组，列顺序为 (x, y)。至少需要 3 个非共线点。
    """
    src = np.asarray(src_pts, dtype=np.float64)
    dst = np.asarray(dst_pts, dtype=np.float64)
    if src.ndim != 2 or src.shape[1] != 2 or src.shape != dst.shape:
        raise ValueError("对应点必须是形状一致的 (N,2) 数组")
    if src.shape[0] < 3:
        raise ValueError("仿射拟合至少需要 3 个对应点")
    ones = np.ones((src.shape[0], 1), dtype=np.float64)
    design = np.concatenate([src, ones], axis=1)
    matrix, *_ = np.linalg.lstsq(design, dst, rcond=None)
    return matrix.T


def affine_apply(matrix: np.ndarray, pts: np.ndarray) -> np.ndarray:
    """对 (N,2) 的 (x,y) 点应用 2x3 仿射矩阵。"""
    pts = np.asarray(pts, dtype=np.float64)
    ones = np.ones((pts.shape[0], 1), dtype=np.float64)
    return (np.concatenate([pts, ones], axis=1) @ matrix.T)


def invert_affine(matrix: np.ndarray) -> np.ndarray:
    """求 2x3 仿射矩阵的逆（用于反向扭曲）。"""
    full = np.eye(3, dtype=np.float64)
    full[:2, :] = matrix
    inv = np.linalg.inv(full)
    return inv[:2, :]


def warp_image(image: np.ndarray, inv_matrix: np.ndarray, out_shape: tuple[int, int]) -> np.ndarray:
    """双线性反向扭曲。out_shape 为 (rows, cols)，与目标影像逐像素对齐。"""
    rows, cols = out_shape
    grid_x, grid_y = np.meshgrid(np.arange(cols), np.arange(rows))
    coords = np.stack([grid_x.ravel(), grid_y.ravel(), np.ones(rows * cols)], axis=0)
    src = inv_matrix @ coords
    src_x = src[0].reshape(rows, cols)
    src_y = src[1].reshape(rows, cols)
    return _bilinear_sample(image, src_x, src_y)


def warp_mask(mask: np.ndarray, inv_matrix: np.ndarray, out_shape: tuple[int, int]) -> np.ndarray:
    """最近邻反向扭曲掩码，输出仍是整数类别，不做插值混合。"""
    rows, cols = out_shape
    grid_x, grid_y = np.meshgrid(np.arange(cols), np.arange(rows))
    coords = np.stack([grid_x.ravel(), grid_y.ravel(), np.ones(rows * cols)], axis=0)
    src = inv_matrix @ coords
    src_x = src[0].reshape(rows, cols)
    src_y = src[1].reshape(rows, cols)
    x0 = np.rint(src_x).astype(np.int64)
    y0 = np.rint(src_y).astype(np.int64)
    valid = (x0 >= 0) & (x0 < mask.shape[1]) & (y0 >= 0) & (y0 < mask.shape[0])
    out = np.zeros(out_shape, dtype=mask.dtype)
    out[valid] = mask[y0[valid], x0[valid]]
    return out


def _bilinear_sample(image: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    rows, cols = image.shape[:2]
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = x0 + 1
    y1 = y0 + 1
    valid = (x0 >= 0) & (y0 >= 0) & (x1 < cols) & (y1 < rows)
    wx = (x - x0)[..., None] if image.ndim == 3 else (x - x0)
    wy = (y - y0)[..., None] if image.ndim == 3 else (y - y0)
    x0c = np.clip(x0, 0, cols - 1)
    x1c = np.clip(x1, 0, cols - 1)
    y0c = np.clip(y0, 0, rows - 1)
    y1c = np.clip(y1, 0, rows - 1)
    top = image[y0c, x0c] * (1 - wx) + image[y0c, x1c] * wx
    bottom = image[y1c, x0c] * (1 - wx) + image[y1c, x1c] * wx
    sampled = top * (1 - wy) + bottom * wy
    if image.ndim == 3:
        sampled[~valid] = 0
    else:
        sampled[~valid] = 0
    return sampled.astype(image.dtype, copy=False)


def rasterize_polylines(
    polylines: list[np.ndarray],
    shape: tuple[int, int],
    thickness: int = 1,
    labels: list[int] | None = None,
) -> np.ndarray:
    """把若干 (K,2) 的 (x,y) 折线栅格化为整数掩码。

    thickness 为半宽（像素），labels 给出每条折线写入的区域编号，默认 1。
    """
    mask = np.zeros(shape, dtype=np.uint8)
    rows, cols = shape
    for idx, line in enumerate(polylines):
        label = labels[idx] if labels is not None else 1
        pts = np.asarray(line, dtype=np.float64)
        for p0, p1 in zip(pts[:-1], pts[1:]):
            length = max(np.hypot(*(p1 - p0)), 1e-9)
            steps = int(np.ceil(length * 2)) + 1
            for t in np.linspace(0.0, 1.0, steps):
                px, py = p0 + (p1 - p0) * t
                for dy in range(-thickness, thickness + 1):
                    for dx in range(-thickness, thickness + 1):
                        gx = int(round(px)) + dx
                        gy = int(round(py)) + dy
                        if 0 <= gx < cols and 0 <= gy < rows:
                            mask[gy, gx] = label
    return mask


def polyline_normals(polyline: np.ndarray) -> np.ndarray:
    """返回折线各顶点的单位法向量 (N,2)，按 (nx, ny) 排列（切线逆时针旋转 90°）。"""
    pts = np.asarray(polyline, dtype=np.float64)
    tangents = np.gradient(pts, axis=0)
    norms = np.linalg.norm(tangents, axis=1, keepdims=True)
    tangents = tangents / np.maximum(norms, 1e-12)
    normals = np.stack([-tangents[:, 1], tangents[:, 0]], axis=1)
    return normals
