"""以标准样函数型表示为参考的带权重时间域形态距离。

距离在统一评估网格上计算，残差先按标准样主峰幅归一化为无量纲量；
时间权重按“外缘基线区 / 过渡区 / 峰区（并按标准斜率加权）”声明，
并同时输出基线通道 ``D_base`` 与峰形通道 ``D_peak``，
使基线偏移与峰形畸变可被区分、不会被单一尺度淹没。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from . import config as C


def build_time_weights(t: np.ndarray, standard_y: np.ndarray) -> np.ndarray:
    """构造只依赖统一网格与标准样形态的固定时间权重。"""
    t = np.asarray(t, dtype=float)
    g = np.asarray(standard_y, dtype=float)
    d1 = np.gradient(g, t)
    slope_norm = np.abs(d1) / max(float(np.max(np.abs(d1))), 1e-12)

    weights = np.full(t.shape, C.W_TRANSITION_ZONE, dtype=float)
    base_mask = (t <= C.BASELINE_EDGE_LEFT_MAX_T) | (t >= C.BASELINE_EDGE_RIGHT_MIN_T)
    peak_mask = (t >= C.PEAK_ZONE_LO_T) & (t <= C.PEAK_ZONE_HI_T)
    weights[base_mask] = C.W_BASE_ZONE
    weights[peak_mask] = C.W_PEAK_ZONE * (1.0 + C.W_SLOPE_SHAPE * slope_norm[peak_mask])
    return weights


def region_masks(t: np.ndarray) -> dict[str, np.ndarray]:
    base_mask = (t <= C.BASELINE_EDGE_LEFT_MAX_T) | (t >= C.BASELINE_EDGE_RIGHT_MIN_T)
    peak_mask = (t >= C.PEAK_ZONE_LO_T) & (t <= C.PEAK_ZONE_HI_T)
    return {"baseline": base_mask, "peak": peak_mask, "transition": ~(base_mask | peak_mask)}


def weighted_shape_distance(
    batch_y: np.ndarray,
    standard_y: np.ndarray,
    t: np.ndarray,
    standard_features: dict[str, Any],
    weights: np.ndarray,
    batch_features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """计算加权时间域距离及通道分解与基线端偏差证据。"""
    t = np.asarray(t, dtype=float)
    f = np.asarray(batch_y, dtype=float)
    g = np.asarray(standard_y, dtype=float)
    masks = region_masks(t)

    amplitude_s = float(standard_features["peak_amplitude_ru"])
    if amplitude_s <= 1e-9:
        amplitude_s = float(np.max(g) - np.median(np.r_[g[t <= 3], g[t >= 27]]))
    residual_norm = (f - g) / amplitude_s

    denom = float(np.sum(weights))
    d_weighted = float(np.sqrt(np.sum(weights * residual_norm ** 2) / denom))
    d_baseline = float(np.sqrt(np.mean(residual_norm[masks["baseline"]] ** 2)))
    d_peak = float(np.sqrt(np.mean(residual_norm[masks["peak"]] ** 2)))
    d_transition = float(np.sqrt(np.mean(residual_norm[masks["transition"]] ** 2))) if masks["transition"].any() else 0.0

    base_dev_left = float(
        np.median(f[t <= C.BASELINE_EDGE_LEFT_MAX_T])
        - np.median(g[t <= C.BASELINE_EDGE_LEFT_MAX_T])
    )
    base_dev_right = float(
        np.median(f[t >= C.BASELINE_EDGE_RIGHT_MIN_T])
        - np.median(g[t >= C.BASELINE_EDGE_RIGHT_MIN_T])
    )
    edge_slope_dev = None
    if batch_features is not None:
        edge_slope_dev = float(
            batch_features["edge_slope_ru_per_min"] - standard_features["edge_slope_ru_per_min"]
        )

    peak_zone_max_abs_residual = float(np.max(np.abs(f[masks["peak"]] - g[masks["peak"]])))

    return {
        "morph_distance_weighted": round(d_weighted, 6),
        "baseline_channel_distance": round(d_baseline, 6),
        "peak_channel_distance": round(d_peak, 6),
        "transition_channel_distance": round(d_transition, 6),
        "normalization": {
            "by": C.DISTANCE_NORMALIZE_BY,
            "standard_peak_amplitude_ru": round(amplitude_s, 6),
        },
        "weights_spec": {
            "formula": "w(t)=1.0(外缘基线区); 1.25(过渡区); 2.0*(1+0.75*|g'(t)|/max|g'|)(峰区)",
            "w_base_zone": C.W_BASE_ZONE,
            "w_transition_zone": C.W_TRANSITION_ZONE,
            "w_peak_zone": C.W_PEAK_ZONE,
            "w_slope_shape": C.W_SLOPE_SHAPE,
            "baseline_windows_min": [[C.T_MIN, C.BASELINE_EDGE_LEFT_MAX_T], [C.BASELINE_EDGE_RIGHT_MIN_T, C.T_MAX]],
            "peak_window_min": [C.PEAK_ZONE_LO_T, C.PEAK_ZONE_HI_T],
        },
        "baseline_deviation_left_ru": round(base_dev_left, 5),
        "baseline_deviation_right_ru": round(base_dev_right, 5),
        "edge_slope_deviation_ru_per_min": round(edge_slope_dev, 6) if edge_slope_dev is not None else None,
        "peak_zone_max_abs_residual_ru": round(peak_zone_max_abs_residual, 5),
    }
