"""二维 DFT 分析：幅值谱、非零频点排序、主峰/对称峰坐标、周期与方向。

坐标与角度约定（生成器、检测器、陷波设计共用，保证真值可核对）：
- 图像数组行轴为 y（向下），列轴为 x（向右），尺寸 H×W。
- 对图像做 ``np.fft.fft2`` 后 ``fftshift``，零频位于 ``(H//2, W//2)``。
- 条纹用整数/连续频率向量 ``(fy, fx)``（单位：周期/像素）描述，
  相位为 ``2*pi*(fy*y + fx*x)``；条纹法线沿 ``(fx, fy)``，
  条纹线本身与法线垂直。
- 条纹线方向角 ``alpha`` 以 x 轴（向右）为 0°，向 y 轴（向下）为正，
  取值 [0,180)：``alpha = atan2(fx, -fy) mod 180``。
- 周期 ``T = 1 / hypot(fy, fx)``（像素/周期）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

import numpy as np


ANGLE_CONVENTION = (
    "alpha(度,[0,180)) 为条纹线相对图像 x 轴(列向右)、向 y 轴(行向下)顺时针的夹角; "
    "phase=2*pi*(fy*y+fx*x), alpha=atan2(fx,-fy) mod 180, T=1/hypot(fy,fx)"
)


@dataclass
class Peak:
    rank: int
    shifted_coord: Tuple[int, int]          # (cy, cx) in fftshift 数组坐标
    refined_shifted: Tuple[float, float]    # 亚 bin 精修后的 (cy, cx)
    signed_bins: Tuple[int, int]            # (dy, dx) 相对零频的整数 bin 偏移
    freq_cycles_per_px: Tuple[float, float] # (fy, fx)
    period_px: float
    angle_deg: float
    amplitude_gray: float                   # 折算到灰度值域的单峰幅值估计 2|F|/(H W)
    magnitude: float
    role: str = "other"
    symmetric_shifted: Optional[Tuple[int, int]] = None

    def to_dict(self) -> dict:
        h = getattr(self, "_h", 0)
        w = getattr(self, "_w", 0)
        return {
            "rank": self.rank,
            "role": self.role,
            "shifted_coord_yx": list(self.shifted_coord),
            "refined_shifted_yx": [round(v, 4) for v in self.refined_shifted],
            "signed_bin_offset_yx": list(self.signed_bins),
            "unshifted_index_yx": [self.signed_bins[0] % h if h else None,
                                   self.signed_bins[1] % w if w else None],
            "freq_cycles_per_px_yx": [self.freq_cycles_per_px[0],
                                      self.freq_cycles_per_px[1]],
            "period_px": self.period_px,
            "angle_deg": self.angle_deg,
            "amplitude_gray": self.amplitude_gray,
            "spectrum_magnitude": self.magnitude,
            "symmetric_shifted_coord_yx": (list(self.symmetric_shifted)
                                          if self.symmetric_shifted else None),
        }


def fft_spectrum(image: np.ndarray) -> Tuple[np.ndarray, np.ndarray, np.ndarray]:
    """返回 (F_unshifted 复数, F_shifted 复数, mag_shifted 实数)。"""
    img = np.asarray(image, dtype=np.float64)
    if img.ndim != 2:
        raise ValueError(f"二维灰度图才能做 DFT，收到 {img.shape}")
    f_unshifted = np.fft.fft2(img)
    f_shifted = np.fft.fftshift(f_unshifted)
    mag = np.abs(f_shifted)
    return f_unshifted, f_shifted, mag


def period_angle_from_freq(fy: float, fx: float) -> Tuple[float, float]:
    period = 1.0 / math.hypot(fy, fx) if math.hypot(fy, fx) > 0 else math.inf
    angle = math.degrees(math.atan2(fx, -fy)) % 180.0
    return period, angle


def period_angle_from_bins(ky: int, kx: int, h: int, w: int) -> Tuple[float, float]:
    return period_angle_from_freq(ky / h, kx / w)


def _parabolic_offset(values: np.ndarray, index: int) -> float:
    """三点抛物线亚 bin 偏移，钳制到 [-1, 1]。"""
    if index <= 0 or index >= len(values) - 1:
        return 0.0
    left, center, right = float(values[index - 1]), float(values[index]), float(values[index + 1])
    denom = left - 2.0 * center + right
    if abs(denom) < 1e-300:
        return 0.0
    delta = 0.5 * (left - right) / denom
    return float(np.clip(delta, -1.0, 1.0))


def rank_peaks(
    mag_shifted: np.ndarray,
    top_k: int = 12,
    dc_exclude_bins: int = 4,
    nms_radius: int = 5,
) -> List[Tuple[int, int, float]]:
    """在幅值谱上找局部极大并做非极大抑制，按幅值降序返回 (cy, cx, mag)。"""
    h, w = mag_shifted.shape
    work = mag_shifted.astype(np.float64).copy()
    cy0, cx0 = h // 2, w // 2
    r = max(1, dc_exclude_bins)
    work[cy0 - r:cy0 + r + 1, cx0 - r:cx0 + r + 1] = 0.0

    local_max = np.full_like(work, -1.0)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            shifted = np.roll(np.roll(work, dy, axis=0), dx, axis=1)
            local_max = np.maximum(local_max, shifted)
    candidates_y, candidates_x = np.where((work == local_max) & (work > 0.0))
    ordered = sorted(
        ((float(work[y, x]), int(y), int(x)) for y, x in zip(candidates_y, candidates_x)),
        reverse=True,
    )
    selected: List[Tuple[int, int, float]] = []
    for magnitude, y, x in ordered:
        if all((y - sy) ** 2 + (x - sx) ** 2 > nms_radius ** 2
               for _, sy, sx in selected):
            selected.append((y, x, magnitude))
        if len(selected) >= top_k:
            break
    return [(y, x, m) for y, x, m in selected]


def analyze_spectrum(
    image: np.ndarray,
    top_k: int = 12,
    dc_exclude_bins: int = 4,
    nms_radius: int = 5,
    harmonic_orders: Tuple[int, ...] = (1, 2),
) -> Dict[str, object]:
    """完整谱分析：排名峰、主峰/对称峰、频率周期角度幅值。"""
    h, w = image.shape
    _, _, mag = fft_spectrum(image)
    raw_peaks = rank_peaks(mag, top_k=top_k, dc_exclude_bins=dc_exclude_bins,
                          nms_radius=nms_radius)
    cy0, cx0 = h // 2, w // 2
    peaks: List[Peak] = []
    for rank, (cy, cx, magnitude) in enumerate(raw_peaks, start=1):
        dy_offset = _parabolic_offset(mag[:, cx], cy)
        dx_offset = _parabolic_offset(mag[cy, :], cx)
        cyr, cxr = cy + dy_offset, cx + dx_offset
        dy_bin = cy - cy0
        dx_bin = cx - cx0
        fy, fx = (cyr - cy0) / h, (cxr - cx0) / w
        period, angle = period_angle_from_freq(fy, fx)
        amplitude_gray = 2.0 * magnitude / (h * w)
        sym = (h - cy, w - cx)
        peak = Peak(
            rank=rank,
            shifted_coord=(cy, cx),
            refined_shifted=(cyr, cxr),
            signed_bins=(dy_bin, dx_bin),
            freq_cycles_per_px=(fy, fx),
            period_px=period,
            angle_deg=angle,
            amplitude_gray=amplitude_gray,
            magnitude=magnitude,
            role="other",
            symmetric_shifted=sym,
        )
        peak._h = h
        peak._w = w
        peaks.append(peak)

    main = peaks[0] if peaks else None
    if main is not None:
        main.role = "main"
        main.symmetric_shifted = (h - main.shifted_coord[0],
                                  w - main.shifted_coord[1])
        main_dy, main_dx = main.signed_bins
        expected = []
        for order in harmonic_orders:
            for sign, label in ((1, ""), (-1, "symmetric_")):
                ey = sign * order * main_dy
                ex = sign * order * main_dx
                if order == 1 and sign == 1:
                    role = "main"
                elif order == 1:
                    role = "symmetric_of_main"
                elif sign == 1:
                    role = f"harmonic_{order}"
                else:
                    role = f"symmetric_harmonic_{order}"
                expected.append((ey, ex, role))
        for peak in peaks[1:]:
            pdy, pdx = peak.signed_bins
            best_role, best_dist = "weave_or_other", 10**9
            for ey, ex, role in expected:
                dy_circ = min(abs(pdy - ey), h - abs(pdy - ey))
                dx_circ = min(abs(pdx - ex), w - abs(pdx - ex))
                dist = math.hypot(dy_circ, dx_circ)
                if dist < best_dist:
                    best_dist, best_role = dist, role
            if best_dist <= 3.0:
                peak.role = best_role

    return {
        "height": h,
        "width": w,
        "angle_convention": ANGLE_CONVENTION,
        "dc_shifted_coord": [cy0, cx0],
        "peaks": [p.to_dict() for p in peaks],
        "main_peak": main.to_dict() if main else None,
        "mag_shifted": mag,
    }


def main_frequency_bins(analysis: Dict[str, object]) -> Tuple[int, int]:
    """返回主峰有符号整数 bin 偏移 (dy, dx)。"""
    main = analysis["main_peak"]
    if main is None:
        raise ValueError("谱中未检测到非零主峰")
    return tuple(main["signed_bin_offset_yx"])
