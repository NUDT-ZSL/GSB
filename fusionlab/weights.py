"""逐像素融合权重：局部声学强度窗口统计 + 可见光梯度窗口统计。

对每一级金字塔近似层分别求解：
- 声学显著性 ``s_a``：强度场局部 RMS 偏离（窗口均值/标准差 + 相对全局
  背景的均值抬升），刻画强回波结构边与声学异常；
- 可见光显著性 ``s_v``：可见光梯度幅值的窗口均值，刻画真实纹理/结构边。

    二者经分位归一化与幂次 shaping 后，先在两波段间按证据比值归一，
    再用总证据置信度把门控到 ``[flat_default, ratio]``：

    ratio = s_a^γa / (s_a^γa + b·s_v^γv)
    conf  = 1 - exp(-(s_a^γa + b·s_v^γv) / τ)
    w_a   = conf·ratio + (1-conf)·flat_default

其中 ``b = visible_bias`` 使强可见光结构边处偏向可见光（压制声学伪彩
过渡带晕染）；声学异常/强回波处 s_a 高、s_v 低则 w_a 趋近 1。两证据
都接近 0 的平坦海床置信度为 0，取 ``flat_default_acoustic``（默认以可见
光为底图），避免噪声比值导致的全局声学染色与 0/0 抖动。
"""
from __future__ import annotations

from typing import Dict, List, Tuple

import numpy as np

from .config import FusionConfig
from .filters import box_window_mean, gradient_magnitude


def robust_normalize(values: np.ndarray, percentile: float = 98.0) -> np.ndarray:
    """按高分位截断归一到 [0,1]，抑制个别极端响应。"""
    high = float(np.percentile(values, percentile))
    if not np.isfinite(high) or high < 1e-12:
        return np.zeros_like(values, dtype=np.float64)
    return np.clip(values / high, 0.0, 1.0)


def level_window_radius(config: FusionConfig, level: int) -> int:
    """第 level 级（0 为原图）对应的窗口半径，随分辨率减半并保下限。"""
    radius = int(round(config.weight_window_radius / (2 ** level)))
    return max(config.weight_window_min_radius, radius)


def compute_level_weight(
    visible_approx: np.ndarray,
    acoustic_approx: np.ndarray,
    config: FusionConfig,
    level: int,
) -> Tuple[np.ndarray, Dict[str, np.ndarray]]:
    """计算单级声学权重图 ``w_a``（与该级近似同尺寸，[0,1]）。"""
    radius = level_window_radius(config, level)

    # ---- 声学局部强度窗口统计 ----
    mean_a = box_window_mean(acoustic_approx, radius)
    mean_sq_a = box_window_mean(acoustic_approx * acoustic_approx, radius)
    var_a = np.maximum(mean_sq_a - mean_a * mean_a, 0.0)
    std_a = np.sqrt(var_a)
    background_a = float(np.median(acoustic_approx))
    local_excess = np.maximum(mean_a - background_a, 0.0)
    acoustic_energy = np.sqrt(std_a * std_a + local_excess * local_excess)
    s_a = robust_normalize(acoustic_energy, config.salience_percentile) ** config.acoustic_gamma

    # ---- 可见光梯度幅值窗口统计 ----
    gradient_v = gradient_magnitude(visible_approx, blur_sigma=0.0)
    gradient_window = box_window_mean(gradient_v, radius)
    s_v = robust_normalize(gradient_window, config.salience_percentile) ** config.visible_gamma

    acoustic_score = s_a
    visible_score = config.visible_bias * s_v
    total_evidence = acoustic_score + visible_score
    ratio = acoustic_score / np.maximum(total_evidence, 1e-12)
    confidence = 1.0 - np.exp(-total_evidence / max(config.weight_confidence_tau, 1e-6))
    w_a = confidence * ratio + (1.0 - confidence) * config.flat_default_acoustic
    w_a = np.clip(w_a, 0.0, 1.0)

    diagnostics = {
        "acoustic_energy": acoustic_energy,
        "visible_gradient_window": gradient_window,
        "salience_acoustic": s_a,
        "salience_visible": s_v,
        "window_radius": np.array(radius, dtype=np.int64),
    }
    return w_a.astype(np.float64), diagnostics


def compute_all_weights(
    visible_approx: List[np.ndarray],
    acoustic_approx: List[np.ndarray],
    config: FusionConfig,
) -> Tuple[List[np.ndarray], List[Dict[str, np.ndarray]]]:
    """对全部 ``levels+1`` 个近似层（含顶层粗近似）求权重。"""
    weights: List[np.ndarray] = []
    diagnostics: List[Dict[str, np.ndarray]] = []
    for level, (vis_a, ac_a) in enumerate(zip(visible_approx, acoustic_approx)):
        w_a, diag = compute_level_weight(vis_a, ac_a, config, level)
        weights.append(w_a)
        diagnostics.append(diag)
    return weights, diagnostics


def contribution_stats(w_a: np.ndarray) -> Dict[str, float | int]:
    """逐像素求和的波段贡献占比；占比与权重图求和严格一致。"""
    w_a = np.asarray(w_a, dtype=np.float64)
    pixels = int(w_a.size)
    sum_acoustic = float(w_a.sum())
    sum_visible = float((1.0 - w_a).sum())
    share_acoustic = sum_acoustic / pixels
    share_visible = sum_visible / pixels
    return {
        "pixels": pixels,
        "weight_sum_acoustic": sum_acoustic,
        "weight_sum_visible": sum_visible,
        "share_acoustic": share_acoustic,
        "share_visible": share_visible,
        "mean_weight_acoustic": float(w_a.mean()),
        "mean_weight_visible": float((1.0 - w_a).mean()),
        "normalization_max_err": float(np.max(np.abs(w_a + (1.0 - w_a) - 1.0))),
        "share_sum_err": abs((share_acoustic + share_visible) - 1.0),
        "share_vs_sum_err": abs(share_acoustic - w_a.sum() / pixels),
    }


def all_levels_contribution(weights: List[np.ndarray]) -> List[Dict[str, float | int]]:
    rows: List[Dict[str, float | int]] = []
    for level, w_a in enumerate(weights):
        row = {"level": level, **contribution_stats(w_a)}
        rows.append(row)
    return rows
