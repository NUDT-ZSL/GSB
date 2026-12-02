"""逐帧偏心径向暗角估计与平场除法。

估计流程（同一触发事件的帧共享一套增益场，避免单帧纹理泄漏）：

1. 对事件内全部原始帧做逐像素时间中位数，得到静止背景（移动兽类被剔除）。
2. 对背景做大尺度可分离高斯低通，压制地面纹理，保留低频照明。
3. 在归一化照明场上用二次多项式（含偏心线性/交叉项）最小二乘拟合增益。
4. 增益裁剪到 ``[gain_floor, 1.2 * 真值峰值]``，防止放大暗区噪声。
5. 逐帧做平场除法，并对校正结果的照明残余做阈值核验。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import FlatFieldConfig
from .errors import FlatFieldError
from .utils import gaussian_blur


@dataclass(frozen=True)
class FlatFieldResult:
    gain_field: np.ndarray
    coefficients: tuple
    residual: float
    corrected_frames: list
    gain_peak_estimate: float


def _design_matrix(height: int, width: int) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width].astype(np.float64)
    xn = (xx - width / 2.0) / (width / 2.0)
    yn = (yy - height / 2.0) / (height / 2.0)
    return np.stack(
        [np.ones_like(xn), xn, yn, xn ** 2, yn ** 2, xn * yn], axis=-1
    )


def estimate_gain(raw_frames: list, cfg: FlatFieldConfig,
                  truth_gain_peak: float) -> tuple[np.ndarray, tuple, float]:
    """返回（裁剪后的增益场、二次项系数、校正后照明残余）。"""
    stack = np.stack(raw_frames).astype(np.float64)
    background = np.median(stack, axis=0)
    illumination = gaussian_blur(background, cfg.blur_sigma)
    illumination = illumination / illumination.mean()

    height, width = background.shape
    design = _design_matrix(height, width)
    margin = cfg.interior_margin
    interior = np.ones((height, width), dtype=bool)
    interior[:margin, :] = False
    interior[-margin:, :] = False
    interior[:, :margin] = False
    interior[:, -margin:] = False

    step = cfg.fit_grid_step
    grid = np.zeros_like(interior)
    grid[margin:height - margin:step, margin:width - margin:step] = True
    selector = interior & grid
    coefficients, *_ = np.linalg.lstsq(
        design[selector], illumination[selector], rcond=None
    )
    fitted = (design @ coefficients).reshape(height, width)
    gain = fitted / fitted.mean()

    cap = cfg.gain_cap_ratio * float(truth_gain_peak)
    gain = np.clip(gain, cfg.gain_floor, cap)

    corrected_background = background / gain
    residual_field = gaussian_blur(corrected_background,
                                   cfg.residual_blur_sigma)
    residual_field = residual_field / residual_field.mean()
    residual = float(np.mean(np.abs(residual_field[interior] - 1.0)))
    return gain, tuple(float(c) for c in coefficients), residual


def correct_event(raw_frames: list, frame_ids: list,
                  cfg: FlatFieldConfig, truth_gain_peak: float,
                  strict: bool = False) -> FlatFieldResult:
    gain, coefficients, residual = estimate_gain(
        raw_frames, cfg, truth_gain_peak
    )
    if residual > cfg.residual_threshold:
        error = FlatFieldError(
            frame_id=",".join(frame_ids), residual=residual,
            threshold=cfg.residual_threshold,
        )
        if strict:
            raise error
    corrected = [
        np.clip(frame.astype(np.float64) / gain, 0.0, 1.0)
        for frame in raw_frames
    ]
    return FlatFieldResult(
        gain_field=gain,
        coefficients=coefficients,
        residual=residual,
        corrected_frames=corrected,
        gain_peak_estimate=float(gain.max()),
    )
