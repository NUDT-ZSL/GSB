"""亚像素帧间配准（业务需求 2）。

对每一帧，在给定平移搜索范围与旋转搜索范围内，结合
互相关（NCC 置信度）与相位相关（亚像素峰值定位）估计其相对
参考帧的刚体变换：先按旋转步长做角度扫描（以相位相关峰值为得分），
抛物线细化角度，再在最优角度下做限范围的相位相关平移估计并亚像素细化。

输出：3x3 变换矩阵（LR 坐标系）、NCC 置信度、逐像素残差图。
搜索范围边界处通过窗内峰值搜索 + 亚像素截断保护保持稳定。
"""

from __future__ import annotations

import numpy as np
from scipy.ndimage import gaussian_filter

from .transforms import (compose, rotation_matrix_about, translation_matrix,
                         warp_image)


def _phase_corr_surface(ref: np.ndarray, mov: np.ndarray) -> np.ndarray:
    """相位相关面，零位移位于数组中心。

    若 mov(x) = ref(x - s)（mov 为 ref 整体移动 s 后的样子），
    则峰值位于 tau = s 处。加 Hanning 窗抑制边界钳制引起的零延迟伪峰。
    """
    wy = np.hanning(ref.shape[0])[:, None]
    wx = np.hanning(ref.shape[1])[None, :]
    win = wy * wx
    Fa = np.fft.fft2(ref * win)
    Fb = np.fft.fft2(mov * win)
    cross = np.conj(Fa) * Fb
    cross /= (np.abs(cross) + 1e-12)
    pc = np.fft.ifft2(cross).real
    return np.fft.fftshift(pc)


def _parabolic(m: float, z: float, p: float) -> float:
    """三点抛物线亚像素偏移，结果截断到 [-1, 1] 保证边界稳定。"""
    denom = m - 2.0 * z + p
    if abs(denom) < 1e-12:
        return 0.0
    d = 0.5 * (m - p) / denom
    return float(np.clip(d, -1.0, 1.0))


def estimate_shift(ref: np.ndarray, mov: np.ndarray, max_shift: float):
    """估计平移 t=(ty, tx)，使 mov(x) ≈ ref(x + t)。

    峰值搜索限制在 [-max_shift, max_shift] 窗口内（边界稳定）。
    返回 (ty, tx, peak_height)。
    """
    surf = _phase_corr_surface(ref, mov)
    h, w = surf.shape
    cy, cx = h // 2, w // 2
    r = int(np.ceil(max_shift))
    y0, y1 = max(cy - r, 0), min(cy + r + 1, h)
    x0, x1 = max(cx - r, 0), min(cx + r + 1, w)
    win = surf[y0:y1, x0:x1]
    iy, ix = np.unravel_index(int(np.argmax(win)), win.shape)
    py, px = y0 + iy, x0 + ix
    dy = dx = 0.0
    if 0 < py < h - 1 and 0 < px < w - 1:
        dy = _parabolic(surf[py - 1, px], surf[py, px], surf[py + 1, px])
        dx = _parabolic(surf[py, px - 1], surf[py, px], surf[py, px + 1])
    tau_y = (py - cy) + dy
    tau_x = (px - cx) + dx
    peak = float(surf[py, px])
    # mov(x) = ref(x - s) 时峰在 tau=s，故 t = -tau
    return -tau_y, -tau_x, peak


def _ncc_after_align(ref: np.ndarray, mov: np.ndarray, M: np.ndarray) -> float:
    """按变换 M 把 mov 对齐到 ref 后计算归一化互相关系数。"""
    Minv = np.linalg.inv(M)
    warped = warp_image(mov, Minv, order=1, mode="nearest")
    foot = warp_image(np.ones_like(mov), Minv, order=1, mode="constant")
    valid = foot > 0.5
    if valid.sum() < 16:
        return -1.0
    a = warped[valid] - warped[valid].mean()
    b = ref[valid] - ref[valid].mean()
    denom = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / denom) if denom > 1e-12 else -1.0


def _angle_score(ref: np.ndarray, mov: np.ndarray, angle_deg: float,
                 max_shift: float) -> float:
    """角度得分：反向旋转 angle_deg、补偿平移后与 ref 的 NCC。"""
    h, w = ref.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    derot = warp_image(mov, rotation_matrix_about(-angle_deg, cx, cy),
                       order=1, mode="nearest")
    ty, tx, _ = estimate_shift(ref, derot, max_shift)
    M = compose(tx, ty, angle_deg, cx, cy)
    return _ncc_after_align(ref, mov, M)


def _refine_parabolic(xs, ys):
    """对三点 (x0<x1<x2) 做抛物线顶点细化。"""
    if len(xs) < 3:
        return xs[int(np.argmax(ys))]
    i = int(np.argmax(ys))
    if i == 0 or i == len(xs) - 1:
        return xs[i]
    x0, x1, x2 = xs[i - 1], xs[i], xs[i + 1]
    y0, y1, y2 = ys[i - 1], ys[i], ys[i + 1]
    denom = (y0 - 2.0 * y1 + y2)
    if abs(denom) < 1e-12:
        return x1
    d = 0.5 * (y0 - y2) / denom
    d = float(np.clip(d, -1.0, 1.0))
    return x1 + d * (x1 - x0)


def _refine_ncc(ref: np.ndarray, mov: np.ndarray,
                tx: float, ty: float, theta: float):
    """以 (tx, ty, theta) 为初值，直接最大化对齐后 NCC 的坐标下降精化。"""
    h, w = ref.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    p = [tx, ty, theta]

    def score(q):
        return _ncc_after_align(ref, mov, compose(q[0], q[1], q[2], cx, cy))

    best = score(p)
    for s_t, s_th in ((0.4, 0.30), (0.15, 0.10), (0.05, 0.03), (0.02, 0.01), (0.008, 0.004)):
        steps = (s_t, s_t, s_th)
        improved = True
        while improved:
            improved = False
            for dim in range(3):
                for d in (steps[dim], -steps[dim]):
                    q = list(p)
                    q[dim] += d
                    n = score(q)
                    if n > best + 1e-9:
                        best, p = n, q
                        improved = True
    return p[0], p[1], p[2]


def estimate_transform(mov: np.ndarray, ref: np.ndarray,
                       search_range: float, rot_range: float,
                       rot_step: float) -> dict:
    """估计 mov 相对 ref 的刚体变换（LR 像素坐标系）。

    返回 dict：
      matrix   : 3x3，m̂ 满足 mov(x) ≈ ref(m̂ @ x)
      angle_deg, tx, ty : 分解参数（LR 像素）
      ncc      : 归一化互相关系数置信度
      residual : 逐像素残差图（|warp(mov) - ref|，无效区为 0）
      valid    : 残差图有效掩膜
    """
    h, w = ref.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0

    # 预滤波抑制散粒噪声（仅用于参数估计；残差图仍基于原始帧）
    ref_s = gaussian_filter(ref, 0.8)
    mov_s = gaussian_filter(mov, 0.8)

    # 1) 粗角度扫描
    n = int(round(2.0 * rot_range / rot_step)) + 1
    angles = np.linspace(-rot_range, rot_range, n)
    scores = np.array([_angle_score(ref_s, mov_s, a, search_range) for a in angles])
    best = int(np.argmax(scores))
    theta0 = _refine_parabolic(angles.tolist(), scores.tolist())

    # 2) 细角度扫描（步长 /5）
    fine_step = rot_step / 5.0
    fine = np.linspace(theta0 - rot_step, theta0 + rot_step, 11)
    fine = fine[(fine >= -rot_range) & (fine <= rot_range)]
    if fine.size >= 3:
        fs = np.array([_angle_score(ref_s, mov_s, a, search_range) for a in fine])
        theta = _refine_parabolic(fine.tolist(), fs.tolist())
    else:
        theta = theta0
    theta = float(np.clip(theta, -rot_range, rot_range))

    # 3) 最优角度下的亚像素平移
    derot = warp_image(mov_s, rotation_matrix_about(-theta, cx, cy),
                       order=1, mode="nearest")
    ty, tx, peak = estimate_shift(ref_s, derot, search_range)

    # 4) 以 NCC 为目标做坐标下降精化（平移/旋转联合，步长递减）
    tx, ty, theta = _refine_ncc(ref_s, mov_s, tx, ty, theta)

    # 合成 m̂ = T(t) @ R_c(theta)：mov(x) ≈ ref(R_c(theta) x + t)
    M = compose(tx, ty, theta, cx, cy)

    # 5) NCC 置信度（预滤波域）与逐像素残差图（原始帧域）
    Minv = np.linalg.inv(M)
    ncc = _ncc_after_align(ref_s, mov_s, M)
    warped = warp_image(mov, Minv, order=1, mode="nearest")
    foot = warp_image(np.ones_like(mov), Minv, order=1, mode="constant")
    valid = foot > 0.5
    residual = np.abs(warped - ref) * valid

    return {
        "matrix": M,
        "angle_deg": theta,
        "tx": float(tx),
        "ty": float(ty),
        "peak": peak,
        "ncc": ncc,
        "residual": residual,
        "valid": valid,
        "residual_mean": float(residual[valid].mean()) if valid.any() else 0.0,
        "residual_max": float(residual[valid].max()) if valid.any() else 0.0,
    }


def estimate_all(lr_frames: np.ndarray, ref_frame: int,
                 search_range: float, rot_range: float,
                 rot_step: float) -> list[dict]:
    """对序列所有帧估计相对参考帧的变换。参考帧自身为单位变换。"""
    ref = lr_frames[ref_frame]
    h, w = ref.shape
    cx, cy = (w - 1) / 2.0, (h - 1) / 2.0
    results = []
    for i in range(lr_frames.shape[0]):
        if i == ref_frame:
            results.append({
                "matrix": np.eye(3),
                "angle_deg": 0.0, "tx": 0.0, "ty": 0.0,
                "peak": 1.0, "ncc": 1.0,
                "residual": np.zeros_like(ref),
                "valid": np.ones_like(ref, dtype=bool),
                "residual_mean": 0.0, "residual_max": 0.0,
            })
        else:
            results.append(estimate_transform(
                lr_frames[i], ref, search_range, rot_range, rot_step))
    return results
