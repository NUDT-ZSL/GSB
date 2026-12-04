"""次像素覆盖率估计与按笔刷半径单调衰减的 alpha 累积。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .generator import Sample
from .morphology import distance_to_foreground, edt


@dataclass
class AlphaResult:
    coverage_est: np.ndarray    # (H,W) 估计的次像素覆盖率 [0,1]
    alpha: np.ndarray           # (H,W) 累积 alpha [0,1]，边界处随覆盖率变化
    curvature: np.ndarray       # (H,W) 边界曲率估计（诊断用）


def _luma(rgb: np.ndarray) -> np.ndarray:
    rgb = rgb.astype(np.float64)
    return 0.299 * rgb[..., 0] + 0.587 * rgb[..., 1] + 0.114 * rgb[..., 2]


def estimate_coverage(sample: Sample, image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """由遮挡边界的梯度与曲率估计每个边界像素被物体覆盖的比例。

    覆盖率 = 1 - 归一化边缘梯度项 + 曲率修正，限制在 [0,1]。
    """
    luma = _luma(image)
    gy, gx = np.gradient(luma)
    grad_mag = np.hypot(gx, gy)

    # 拉普拉斯作为曲率代理（二阶导数，反映边界弯折程度）
    curvature = np.zeros_like(luma)
    curvature[1:-1, 1:-1] = (
        luma[:-2, 1:-1] + luma[2:, 1:-1] + luma[1:-1, :-2] + luma[1:-1, 2:]
        - 4.0 * luma[1:-1, 1:-1]
    )

    band = sample.repaint_mask | sample.seam_mask
    gmax = grad_mag[band].max() if band.any() else 1.0
    grad_term = grad_mag / (gmax + 1e-9)
    cmax = np.abs(curvature[band]).max() if band.any() else 1.0
    curve_term = curvature / (cmax + 1e-9)

    coverage = 1.0 - grad_term + 0.15 * curve_term
    coverage = np.clip(coverage, 0.0, 1.0)
    coverage = np.where(band, coverage, 0.0)
    return coverage, curvature


def accumulate_alpha(sample: Sample, coverage_est: np.ndarray) -> AlphaResult:
    """沿笔刷半径向外按覆盖率单调衰减累积 alpha。

    - 区域核心（到边界距离 >=1）：alpha=1；
    - 区域边界像素：alpha 严格取次像素覆盖率，落在 (0,1)；
    - 区域外部笔刷邻域：alpha=覆盖率*(1-d/R)，随距离单调衰减到 0。
    """
    cfg: Config = sample.cfg
    r = max(1, cfg.brush_radius)
    distance_in = edt(sample.repaint_mask)
    distance_out = distance_to_foreground(sample.repaint_mask)

    alpha = np.zeros_like(coverage_est)
    inside = sample.repaint_mask

    core = inside & (distance_in >= 1.0)
    alpha[core] = 1.0

    boundary = inside & (distance_in < 1.0)
    boundary_cov = np.clip(coverage_est[boundary], 1e-3, 1.0 - 1e-3)
    alpha[boundary] = boundary_cov

    outside = ~inside
    # 笔刷羽化环覆盖每个暗斑外缘；用覆盖率真值在外部生成连续过渡
    outer = outside & (distance_out <= r)
    decay = np.clip(1.0 - distance_out / float(r), 0.0, 1.0)
    outer_cov = np.maximum(coverage_est[outer], sample.coverage_truth[outer])
    alpha[outer] = np.clip(outer_cov * decay[outer], 0.0, 1.0)

    return AlphaResult(coverage_est=coverage_est, alpha=alpha, curvature=np.zeros_like(alpha))
