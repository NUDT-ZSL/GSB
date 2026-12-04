"""频域陷波掩码构造与掩码/谱对照数据。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Sequence, Tuple

import numpy as np


@dataclass
class NotchCenter:
    uy: int          # 未 shift 的 DFT 行频 bin（0..H-1）
    ux: int          # 未 shift 的 DFT 列频 bin（0..W-1）
    order: int
    role: str        # fundamental / harmonic_k / ...

    def shifted(self, h: int, w: int) -> Tuple[int, int]:
        return (self.uy + h // 2) % h, (self.ux + w // 2) % w


def _circ_distance_grid(shape: Tuple[int, int], cy: float, cx: float) -> np.ndarray:
    h, w = shape
    yi, xi = np.mgrid[0:h, 0:w]
    dy = np.abs(yi - cy)
    dx = np.abs(xi - cx)
    dy = np.minimum(dy, h - dy)
    dx = np.minimum(dx, w - dx)
    return dy * dy + dx * dx


def build_notch_mask(
    shape: Tuple[int, int],
    centers: Sequence[NotchCenter],
    radius_bins: float = 3.0,
    symmetric: bool = True,
) -> Tuple[np.ndarray, List[Dict]]:
    """构造 1=通带 / 0=陷波 的实数掩码（未 shift 的 DFT 坐标）。

    每个中心同时覆盖其关于零频的对称点，保证掩码满足
    ``M[k] == M[-k mod N]``；陷波为半径 ``radius_bins`` 的圆盘。
    """
    h, w = shape
    mask = np.ones((h, w), dtype=np.float64)
    coverages: List[Dict] = []

    for center in centers:
        targets = [(center.uy, center.ux, "self")]
        if symmetric:
            targets.append(((-center.uy) % h, (-center.ux) % w, "symmetric"))
        for ty, tx, member in targets:
            distance_sq = _circ_distance_grid(shape, ty, tx)
            hit = distance_sq <= float(radius_bins) ** 2
            mask[hit] = 0.0
            coverages.append({
                "center_unshifted_yx": [int(ty), int(tx)],
                "center_shifted_yx": [(ty + h // 2) % h, (tx + w // 2) % w],
                "order": center.order,
                "role": center.role,
                "member": member,
                "radius_bins": float(radius_bins),
                "zero_bin_count": int(hit.sum()),
            })

    return mask, coverages


def centers_from_detection(
    analysis: Dict,
    harmonic_orders: Sequence[int] = (1, 2),
) -> List[NotchCenter]:
    """依据主峰整数 bin 与谐波阶数生成陷波中心（未 shift 坐标）。"""
    main = analysis["main_peak"]
    dy, dx = main["signed_bin_offset_yx"]
    h = analysis["height"]
    w = analysis["width"]
    centers: List[NotchCenter] = []
    for order in harmonic_orders:
        uy = (order * int(dy)) % h
        ux = (order * int(dx)) % w
        role = "fundamental" if order == 1 else f"harmonic_{order}"
        centers.append(NotchCenter(uy=uy, ux=ux, order=order, role=role))
    return centers


def mask_symmetry_error(mask: np.ndarray) -> float:
    """检查 DFT 对称 M[y,x] == M[(-y)%H, (-x)%W] 的最大绝对差。"""
    h, w = mask.shape
    reflected = mask[(-np.arange(h)) % h][:, (-np.arange(w)) % w]
    return float(np.max(np.abs(mask - reflected)))


def shifted_mask(mask_unshifted: np.ndarray) -> np.ndarray:
    return np.fft.fftshift(mask_unshifted)


def mask_spectrum_comparison(
    mag_shifted: np.ndarray,
    mask_unshifted: np.ndarray,
    coverages: Sequence[Dict],
    h: int,
    w: int,
) -> Dict:
    """掩码与幅值谱的对照数据：每个陷波中心抑制前后的谱幅值。"""
    mask_shifted = shifted_mask(mask_unshifted)
    comparison = []
    for cov in coverages:
        cy, cx = cov["center_shifted_yx"]
        before = float(mag_shifted[cy, cx])
        after_mask_value = float(mask_shifted[cy, cx])
        comparison.append({
            "role": cov["role"],
            "order": cov["order"],
            "center_shifted_yx": [cy, cx],
            "center_unshifted_yx": cov["center_unshifted_yx"],
            "radius_bins": cov["radius_bins"],
            "spectrum_magnitude_before": before,
            "spectrum_amplitude_gray_before": 2.0 * before / (h * w),
            "mask_value_at_center": after_mask_value,
            "center_zeroed": bool(after_mask_value == 0.0),
        })
    return {
        "mask_shape": [h, w],
        "passband_min_value": float(mask_shifted[mask_shifted > 0].min())
        if np.any(mask_shifted > 0) else 0.0,
        "notch_bin_count": int((mask_shifted == 0).sum()),
        "passband_bin_count": int((mask_shifted == 1).sum()),
        "symmetry_max_abs_error": mask_symmetry_error(mask_unshifted),
        "coverages": comparison,
        "_mask_shifted": mask_shifted,
    }
