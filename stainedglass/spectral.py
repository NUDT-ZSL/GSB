"""光谱加权积分着色（业务要求 3）。

物理模型：

1. 色片采样光谱先线性插值到统一积分波长网格（严格限定在采样区间内，
   不做区间外推）；
2. 厚度吸收按 Beer–Lambert 定律从参考厚度折算到实际厚度；
3. 两个空气-玻璃界面的 Fresnel 反射损失按正入射近似一次性扣除；
4. 用输入给定的可见光权重（亮度 + 三通道相机响应）做梯形加权积分。

同一输入严格逐字节复现：波长网格、求和顺序、舍入路径全部固定。
"""

from __future__ import annotations

import math
from typing import Sequence

import numpy as np

from .models import GlassPieceInput, PieceColor, SpectralConfig

DEFAULT_WL_MIN = 380.0
DEFAULT_WL_MAX = 780.0
DEFAULT_WL_STEP = 10.0


def default_spectral_config() -> SpectralConfig:
    """确定性的默认可见光权重（亮度 + RGB 相机响应，均为高斯响应）。

    亮度响应峰值在 555nm（明视觉峰值附近），三通道峰值分别取
    600/550/460nm；权重不做归一化归一到面积 1，由积分口径统一处理。
    """
    wavelengths = tuple(round(DEFAULT_WL_MIN + i * DEFAULT_WL_STEP, 6) for i in range(41))
    lum = tuple(round(math.exp(-0.5 * ((w - 555.0) / 45.0) ** 2), 12) for w in wavelengths)
    red = tuple(round(math.exp(-0.5 * ((w - 600.0) / 38.0) ** 2), 12) for w in wavelengths)
    green = tuple(round(math.exp(-0.5 * ((w - 550.0) / 36.0) ** 2), 12) for w in wavelengths)
    blue = tuple(round(math.exp(-0.5 * ((w - 460.0) / 34.0) ** 2), 12) for w in wavelengths)
    return SpectralConfig(
        wavelengths=wavelengths,
        luminance_weight=lum,
        red_weight=red,
        green_weight=green,
        blue_weight=blue,
        reference_thickness_mm=3.0,
    )


def fresnel_interface_transmittance(refractive_index: float) -> float:
    """正入射近似下两个空气-玻璃界面的综合透射率。"""
    n = float(refractive_index)
    r = ((n - 1.0) / (n + 1.0)) ** 2
    return (1.0 - r) ** 2


def resample_transmittance(
    spectrum: Sequence[tuple[float, float]],
    wavelengths: Sequence[float],
) -> np.ndarray:
    """将采样光谱线性插值到统一波长网格，越界点截断到最近端点。"""
    sample_wl = np.asarray([point[0] for point in spectrum], dtype=np.float64)
    sample_tr = np.asarray([point[1] for point in spectrum], dtype=np.float64)
    grid = np.asarray(wavelengths, dtype=np.float64)
    return np.interp(grid, sample_wl, sample_tr, left=sample_tr[0], right=sample_tr[-1])


def piece_transmittance_spectrum(
    piece: GlassPieceInput, config: SpectralConfig
) -> np.ndarray:
    """单块色片在统一波长网格上的实际透射光谱（厚度 + 界面衰减）。"""
    base = resample_transmittance(piece.spectrum, config.wavelengths)
    ratio = piece.thickness_mm / config.reference_thickness_mm
    eps = 1e-12
    bulk = np.power(np.clip(base, eps, 1.0), ratio)
    interface = fresnel_interface_transmittance(piece.refractive_index)
    return np.clip(bulk * interface, 0.0, 1.0)


def _weighted_integral(values: np.ndarray, weights: Sequence[float], step: float) -> float:
    w = np.asarray(weights, dtype=np.float64)
    return float(np.trapezoid(values * w, dx=step))


def _linear_to_srgb(value: float) -> float:
    value = float(np.clip(value, 0.0, 1.0))
    if value <= 0.0031308:
        return 12.92 * value
    return 1.055 * (value ** (1.0 / 2.4)) - 0.055


def colorize_piece(piece: GlassPieceInput, config: SpectralConfig) -> PieceColor:
    """计算单块色片的透射亮度初值与线性/sRGB 三通道颜色。"""
    grid = np.asarray(config.wavelengths, dtype=np.float64)
    step = float(grid[1] - grid[0]) if len(grid) > 1 else DEFAULT_WL_STEP
    spectrum = piece_transmittance_spectrum(piece, config)

    luminance = _weighted_integral(spectrum, config.luminance_weight, step)
    channels = np.asarray(
        [
            _weighted_integral(spectrum, config.red_weight, step),
            _weighted_integral(spectrum, config.green_weight, step),
            _weighted_integral(spectrum, config.blue_weight, step),
        ],
        dtype=np.float64,
    )
    weight_areas = np.asarray(
        [
            np.trapezoid(np.asarray(config.red_weight, dtype=np.float64), dx=step),
            np.trapezoid(np.asarray(config.green_weight, dtype=np.float64), dx=step),
            np.trapezoid(np.asarray(config.blue_weight, dtype=np.float64), dx=step),
        ],
        dtype=np.float64,
    )
    rgb_linear = np.clip(channels / np.maximum(weight_areas, 1e-12), 0.0, 1.0)
    rgb_srgb = np.asarray([_linear_to_srgb(v) for v in rgb_linear], dtype=np.float64)

    interface = fresnel_interface_transmittance(piece.refractive_index)
    base = resample_transmittance(piece.spectrum, config.wavelengths)
    ratio = piece.thickness_mm / config.reference_thickness_mm
    bulk_mean = float(np.mean(np.power(np.clip(base, 1e-12, 1.0), ratio)))

    return PieceColor(
        piece_id=piece.piece_id,
        luminance0=float(luminance),
        rgb_linear=tuple(float(v) for v in rgb_linear),
        rgb_srgb=tuple(float(round(v, 12)) for v in rgb_srgb),
        interface_transmittance=float(interface),
        mean_bulk_transmittance=bulk_mean,
    )


def colorize_all(
    pieces: dict[str, GlassPieceInput], config: SpectralConfig
) -> dict[str, PieceColor]:
    """对全部有效色片按编号排序着色，保证确定性。"""
    return {pid: colorize_piece(pieces[pid], config) for pid in sorted(pieces)}
