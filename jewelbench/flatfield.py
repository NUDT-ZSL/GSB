"""平场校正：大尺度形态学闭运算提取照明背景，低阶径向多项式拟合偏心暗角。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import Config
from .geometry import coordinate_grid
from .morphology import gray_closing


@dataclass
class FlatFieldResult:
    corrected: np.ndarray        # (H,W,3) uint8 平场校正图
    gain_field: np.ndarray       # (H,W) 最终增益场（已施加峰值上限）
    raw_gain_field: np.ndarray   # (H,W) 拟合后、截断前的增益场
    coeffs: np.ndarray           # 径向多项式系数（低阶到高阶）
    center: tuple                # 拟合的暗角中心 (cx, cy)
    background: np.ndarray      # 闭运算得到的低频背景 (H,W,3)
    gain_peak: float             # 最终增益峰值
    raw_gain_peak: float
    gain_cap: float              # 本次允许的增益上限
    n_capped: int                # 被峰值上限截断的像素数
    nu_before: float             # 平场前亮度不均匀度
    nu_after: float              # 平场后亮度不均匀度


def _nonuniformity(luma: np.ndarray, valid: np.ndarray) -> float:
    """亮度不均匀度 = 有效像素亮度的标准差 / 均值。"""
    vals = luma[valid]
    mean = vals.mean()
    if mean <= 1e-9:
        return 0.0
    return float(vals.std() / mean)


def _fit_radial_gain(background: np.ndarray, cfg: Config, fit_valid: np.ndarray):
    """对闭运算背景做以估计中心为原点的低阶径向多项式拟合。

    背景 B(x) = L * v(x)，归一化后 1/(B/B_ref) 即增益；用多项式
    g(r) = sum a_k r^(2k) 拟合，允许暗角中心偏心（网格搜索粗估 + 固定中心最小二乘）。
    """
    h, w = background.shape[:2]
    yy, xx = coordinate_grid(w, h)
    luma = 0.299 * background[..., 0] + 0.587 * background[..., 1] + 0.114 * background[..., 2]
    valid = fit_valid & (luma > 1e-6)
    ref = float(np.median(luma[valid]))  # 参考照度（近中心、受暗角影响小）

    # 粗估偏心中心：在配置中心附近网格搜索，使归一化背景的径向平滑度最好
    best_center = (cfg.center_x, cfg.center_y)
    best_score = np.inf
    for dcx in np.arange(-12, 12.1, 4.0):
        for dcy in np.arange(-12, 12.1, 4.0):
            cx = cfg.vignette_center_x + dcx
            cy = cfg.vignette_center_y + dcy
            rr = np.hypot(xx - cx, yy - cy)[valid]
            norm_b = (luma[valid] / ref)
            # 以 r^2 为自变量的线性拟合残差作为评分
            a = np.polyfit(rr ** 2, norm_b, min(cfg.poly_order, 2))
            pred = np.polyval(a, rr ** 2)
            score = float(np.mean((norm_b - pred) ** 2))
            if score < best_score:
                best_score = score
                best_center = (cx, cy)

    cx, cy = best_center
    rr = np.hypot(xx - cx, yy - cy)
    r_norm = (rr / max(w, h))[valid]
    target = luma[valid] / ref
    # 约束衰减场 v(0)=1：v(r)=1+sum c_k r^(2k)，仅拟合衰减系数（预期为负）
    powers = np.stack([r_norm ** (2 * k) for k in range(1, cfg.poly_order + 1)], axis=1)
    decay_coeffs, *_ = np.linalg.lstsq(powers, target - 1.0, rcond=None)
    full_r = rr / max(w, h)
    full_powers = np.stack(
        [full_r ** (2 * k) for k in range(1, cfg.poly_order + 1)], axis=-1
    )
    decay_field = 1.0 + full_powers @ decay_coeffs
    decay_field = np.clip(decay_field, 0.2, 1.0)
    raw_gain = 1.0 / decay_field
    return raw_gain, decay_coeffs, (cx, cy)


def flatfield_correct(image: np.ndarray, cfg: Config, valid_mask: np.ndarray,
                      gain_peak_truth: float) -> FlatFieldResult:
    img = image.astype(np.float64)

    # 1) 大尺度闭运算提取低频照明背景（全图受同一暗角场作用）
    background = gray_closing(img, cfg.closing_radius)
    fit_valid = np.ones(valid_mask.shape, dtype=bool)

    # 照明不均匀度在闭运算背景（低频照明分量）上度量，避免反射率差异干扰
    bg_luma = 0.299 * background[..., 0] + 0.587 * background[..., 1] + 0.114 * background[..., 2]
    nu_before = _nonuniformity(bg_luma, fit_valid)

    # 2) 低阶径向多项式拟合偏心暗角增益
    raw_gain, coeffs, center = _fit_radial_gain(background, cfg, fit_valid)
    raw_peak = float(raw_gain.max())

    # 3) 增益峰值硬上限：不得超过真值峰值的 1.2 倍
    gain_cap = gain_peak_truth * cfg.gain_peak_margin
    gain_field = np.minimum(raw_gain, gain_cap)
    n_capped = int(np.count_nonzero(raw_gain > gain_cap))
    gain_peak = float(gain_field.max())

    # 4) 平场校正
    corrected = np.clip(np.rint(img * gain_field[..., None]), 0, 255).astype(np.uint8)
    corrected_bg = background * gain_field[..., None]
    bg_luma_after = (
        0.299 * corrected_bg[..., 0]
        + 0.587 * corrected_bg[..., 1]
        + 0.114 * corrected_bg[..., 2]
    )
    nu_after = _nonuniformity(bg_luma_after, fit_valid)

    return FlatFieldResult(
        corrected=corrected,
        gain_field=gain_field,
        raw_gain_field=raw_gain,
        coeffs=coeffs,
        center=center,
        background=background,
        gain_peak=gain_peak,
        raw_gain_peak=raw_peak,
        gain_cap=gain_cap,
        n_capped=n_capped,
        nu_before=nu_before,
        nu_after=nu_after,
    )
