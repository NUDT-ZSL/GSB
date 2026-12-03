"""光谱曲线合成与反事实曲线重建（高斯峰 + 线性基线 + 确定性噪声）。"""

from __future__ import annotations

from typing import Dict, Iterable, Sequence

import numpy as np

from .config import HEIGHT_FEATURES, FWHM_FEATURES, POSITION_FEATURES


def x_grid(x_min: float, x_max: float, step: float) -> np.ndarray:
    points = np.arange(x_min, x_max + step * 0.5, step)
    return np.round(points, 6)


def _peak_slot(slot: str) -> tuple[str, str, str]:
    return (
        f"peak_pos_{slot}",
        f"peak_height_{slot}",
        f"fwhm_{slot}",
    )


def spectrum_curve(
    params: Dict[str, float],
    x: np.ndarray,
    *,
    curve_seed: int | None = None,
    noise_sigma: float = 0.0,
    background: float = 0.03,
    slope_reference: float = 900.0,
) -> np.ndarray:
    """按特征参数重建光谱曲线。

    两个高斯峰的标准差由 FWHM 换算；基线为绕 slope_reference 的线性倾斜；
    给定 curve_seed 时加入确定性高斯噪声，保证原图与反事实图使用同一噪声 realization。
    """
    y = np.full(shape=x.shape, fill_value=background, dtype=float)
    slope = float(params["baseline_slope"])
    y = y + slope * (x - slope_reference)
    for slot in ("hi", "lo"):
        pos_key, height_key, fwhm_key = _peak_slot(slot)
        mu = float(params[pos_key])
        amplitude = float(params[height_key])
        fwhm = max(float(params[fwhm_key]), 1e-6)
        sigma = fwhm / 2.3548200450309493
        y = y + amplitude * np.exp(-0.5 * ((x - mu) / sigma) ** 2)
    if curve_seed is not None and noise_sigma > 0:
        rng = np.random.default_rng(curve_seed)
        y = y + rng.normal(loc=0.0, scale=noise_sigma, size=x.shape)
    return y


def curve_to_json(x: np.ndarray, y: np.ndarray) -> Dict[str, list]:
    return {"x": [round(float(v), 4) for v in x], "y": [round(float(v), 6) for v in y]}


def feature_params(row: Dict[str, float]) -> Dict[str, float]:
    """从样本行中抽取曲线重建所需的 7 个特征。"""
    return {
        key: float(row[key])
        for key in (*POSITION_FEATURES, *HEIGHT_FEATURES, *FWHM_FEATURES, "baseline_slope")
    }
