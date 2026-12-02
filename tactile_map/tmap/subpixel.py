"""亚像素边缘定位（需求 3）。

对每个像素级候选点，沿梯度方向在 ±1 像素邻域内对梯度幅值做二次
（抛物线）拟合，解出极值位置作为亚像素偏移量。偏移量被钳制在半像素
范围内；同一轮廓两侧梯度方向相反，因此偏移方向天然相反。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


def _bilinear(img: np.ndarray, y: np.ndarray, x: np.ndarray) -> np.ndarray:
    h, w = img.shape
    x = np.clip(x, 0.0, w - 1.001)
    y = np.clip(y, 0.0, h - 1.001)
    x0 = np.floor(x).astype(int)
    y0 = np.floor(y).astype(int)
    x1 = np.minimum(x0 + 1, w - 1)
    y1 = np.minimum(y0 + 1, h - 1)
    fx = x - x0
    fy = y - y0
    return (
        img[y0, x0] * (1 - fx) * (1 - fy)
        + img[y0, x1] * fx * (1 - fy)
        + img[y1, x0] * (1 - fx) * fy
        + img[y1, x1] * fx * fy
    )


@dataclass
class SubpixelPoints:
    pixel_yx: np.ndarray   # (N,2) 像素级候选坐标
    sub_xy: np.ndarray     # (N,2) 亚像素坐标 (x, y)
    offset: np.ndarray     # (N,) 沿梯度方向的偏移量，范围 [-0.5, 0.5]
    grad_dir: np.ndarray   # (N,2) 单位梯度方向 (dx, dy)
    strength: np.ndarray   # (N,) 1=强边缘 0=弱边缘


def refine_subpixel(edge_result, max_offset: float = 0.5) -> SubpixelPoints:
    mag = edge_result.mag
    ang = edge_result.ang
    ys, xs = np.nonzero(edge_result.edge_mask)
    if len(ys) == 0:
        empty = np.zeros((0, 2))
        return SubpixelPoints(
            pixel_yx=np.zeros((0, 2), dtype=int),
            sub_xy=empty,
            offset=np.zeros(0),
            grad_dir=empty,
            strength=np.zeros(0, dtype=int),
        )
    theta = ang[ys, xs]
    dx = np.cos(theta)
    dy = np.sin(theta)
    g0 = mag[ys, xs]
    gp = _bilinear(mag, ys + dy, xs + dx)
    gm = _bilinear(mag, ys - dy, xs - dx)
    denom = gm - 2.0 * g0 + gp
    offset = np.zeros_like(g0)
    valid = np.abs(denom) > 1e-9
    offset[valid] = 0.5 * (gm[valid] - gp[valid]) / denom[valid]
    # 极值必须落在半像素邻域内，否则回退到像素中心
    offset = np.where(np.abs(offset) <= max_offset, offset, 0.0)
    offset = np.clip(offset, -max_offset, max_offset)
    sub_x = xs + dx * offset
    sub_y = ys + dy * offset
    strength = edge_result.strong_mask[ys, xs].astype(int)
    return SubpixelPoints(
        pixel_yx=np.stack([ys, xs], axis=1),
        sub_xy=np.stack([sub_x, sub_y], axis=1),
        offset=offset,
        grad_dir=np.stack([dx, dy], axis=1),
        strength=strength,
    )


def verify_opposite_sides(sp: SubpixelPoints, max_pairs_per_point: int = 4):
    """核验同一轮廓两侧的亚像素偏移方向相反。

    选取相距 1.5~3.5px 且梯度方向近乎相反的点对（轮廓两侧），
    检查其位移向量（梯度方向 x 偏移量）点积 <= 0。
    返回 (检查对数, 通过数)。
    """
    checked = 0
    passed = 0
    disp = sp.grad_dir * sp.offset[:, None]
    n = len(sp.sub_xy)

    def opposite_cands(i):
        d = sp.sub_xy - sp.sub_xy[i]
        dist = np.hypot(d[:, 0], d[:, 1])
        out = []
        for j in np.nonzero((dist > 1.5) & (dist < 3.5))[0]:
            if abs(sp.offset[j]) < 0.02:
                continue
            if float(sp.grad_dir[i] @ sp.grad_dir[j]) >= -0.9:
                continue
            cos_ij = abs(float(d[j] @ sp.grad_dir[i])) / max(float(dist[j]), 1e-9)
            if cos_ij < 0.7:
                continue
            out.append((float(dist[j]), int(j)))
        return sorted(out)

    for i in range(n):
        if abs(sp.offset[i]) < 0.02:
            continue  # 零偏移回退点不携带方向信息
        cands = opposite_cands(i)
        if not cands:
            continue
        # 互为最近对侧邻居才计入，排除多条平行轮廓的误配
        _, j = cands[0]
        back = opposite_cands(j)
        if not back or back[0][1] != i:
            continue
        checked += 1
        if float(disp[i] @ disp[j]) <= 1e-12:
            passed += 1
    return checked, passed
