"""恢复帧的分块清晰度核验与拖影残留归属。

按固定分块计算梯度能量与 Tenengrad 边缘锐度；低于阈值的块判为
拖影残留区域，并用结构张量估计残留主方向：
  - 残留方向与该位置轨迹核方向一致 -> 核估计偏差；
  - 方向不一致 -> 噪声放大。
"""

from dataclasses import dataclass

import numpy as np

from .config import THRESH


@dataclass
class BlockResult:
    frame: int
    bbox: tuple                  # (x0, y0, x1, y1)
    gradient_energy: float
    sharpness: float
    ok: bool
    residual_direction_deg: float
    matched_kernel_direction_deg: float
    cause: str                   # "ok" / "kernel_bias" / "noise_amplification"


def _sobel(patch: np.ndarray):
    kx = np.array([[-1, 0, 1], [-2, 0, 2], [-1, 0, 1]], dtype=np.float64)
    ky = kx.T
    p = patch.astype(np.float64)
    gx = np.zeros_like(p)
    gy = np.zeros_like(p)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            shifted = np.roll(np.roll(p, -dy, axis=0), -dx, axis=1)
            gx += shifted * kx[dy + 1, dx + 1]
            gy += shifted * ky[dy + 1, dx + 1]
    return gx, gy


def _dominant_direction(gx, gy):
    """结构张量主特征向量方向（边缘方向，弧度）。"""
    jxx = float(np.sum(gx * gx))
    jyy = float(np.sum(gy * gy))
    jxy = float(np.sum(gx * gy))
    if jxx + jyy < 1e-9:
        return 0.0
    angle = 0.5 * np.arctan2(2 * jxy, jxx - jyy)
    return float(angle)


def _angle_diff_deg(a, b):
    d = abs((a - b + np.pi / 2) % np.pi - np.pi / 2)
    d = min(d, np.pi - d)
    return float(np.degrees(d))


def assess_frame(restored: np.ndarray, residual: np.ndarray,
                 frame_idx: int, psf_items: list):
    """对单帧做分块核验，返回 BlockResult 列表。"""
    h, w = restored.shape
    block = THRESH.block
    results = []
    for y0 in range(0, h, block):
        y1 = min(y0 + block, h)
        for x0 in range(0, w, block):
            x1 = min(x0 + block, w)
            patch = restored[y0:y1, x0:x1]
            gx, gy = _sobel(patch)
            grad_energy = float(np.sum(gx ** 2 + gy ** 2) / patch.size)
            # 局部对比度归一化：平坦背景的噪声梯度不应当作清晰边缘
            contrast = float(patch.std()) + 1e-6
            sharpness = grad_energy / contrast
            # 仅对含动物热信号的分块做清晰度核验
            has_subject = contrast >= THRESH.subject_contrast
            ok = (not has_subject) or sharpness >= THRESH.sharp_block_tol
            res_patch = residual[y0:y1, x0:x1]
            rgx, rgy = _sobel(res_patch)
            res_dir = _dominant_direction(rgx, rgy)
            # 找覆盖该块中心的轨迹核方向
            cx, cy = (x0 + x1) / 2.0, (y0 + y1) / 2.0
            kernel_dir, best_d = 0.0, np.inf
            for item in psf_items:
                center = (item["start"] + item["end"]) / 2.0
                d = np.hypot(center[0] - cx, center[1] - cy)
                if d < best_d:
                    best_d, kernel_dir = d, item["angle"]
            ang_err = _angle_diff_deg(res_dir, kernel_dir)
            if ok:
                cause = "ok"
            elif not has_subject:
                cause = "background"
            else:
                cause = ("kernel_bias" if ang_err <=
                         THRESH.kernel_angle_tol_deg
                         else "noise_amplification")
            results.append(BlockResult(
                frame=frame_idx, bbox=(x0, y0, x1, y1),
                gradient_energy=grad_energy, sharpness=sharpness, ok=ok,
                residual_direction_deg=float(np.degrees(res_dir)),
                matched_kernel_direction_deg=float(np.degrees(kernel_dir)),
                cause=cause))
    return results


def assess_sequence(restored, residuals, psf_by_track, frames=None):
    """全序列分块核验；frames 给定时只评估这些帧。"""
    n = restored.shape[0]
    target = sorted(frames) if frames is not None else list(range(n))
    out = {}
    for f in target:
        items = [m[f] for m in psf_by_track.values() if f in m]
        out[f] = assess_frame(restored[f], residuals[f], f, items)
    return out

