"""自适应异常判定：形态距离/特征证据分布 + 高斯核局部密度估计。

逐批形态异常分数 ``anomaly_score`` 由四类来自函数型表示的形态证据
经本批样本稳健标准化（中位数 + 1.4826·MAD）后取最大通道值得到：

* ``D_base``：带权重时间域距离的外缘基线通道 RMSE（基线偏移/漂移）；
* ``D_peak``：峰区通道 RMSE（整体峰形畸变）；
* ``|log(FWHM_b / FWHM_std)|``：半高全宽的对数偏离（峰宽展宽）；
* ``secondary_prominence / A_std``：多候选峰中最强次级峰相对突出度（肩峰）。

阈值不是固定常数：先由本批分数的稳健散布给出围栏
``T_fence = med(S) + k_fence·s_rob``，再用 Silverman 带宽的一维高斯
KDE 估计局部密度；若主簇与尾部之间存在显著密度谷，则把阈值吸附到
扫描到的第一个显著密度谷（簇间空隙），否则使用稳健围栏。
所有阈值、稳健尺度与 KDE 参数均写入批次档案与汇总清单。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from . import config as C

# 各证据分量的稳健尺度下限（分量自身量纲），防止样本过紧时尺度退化
CHANNEL_SCALE_FLOOR = {
    "baseline_distance": 0.004,    # 无量纲归一化 RMSE（约 0.036 RU）
    "peak_distance": 0.010,        # 无量纲归一化 RMSE（约 0.09 RU）
    "fwhm_log_deviation": 0.020,  # |log 比值|，约 2% FWHM
    "shoulder_rel_prominence": 0.020,  # 相对标准峰幅的突出度（约 0.18 RU）
}
KDE_GRID_POINTS = 600
VALLEY_DENSITY_REL = 0.60        # 密度谷密度 ≤ 主模式密度 × 该系数视为显著
VALLEY_SCAN_START_K = 0.5        # 谷扫描起点 = med + 0.5·s


def robust_center_scale(values: np.ndarray, floor: float = 0.0) -> tuple[float, float]:
    values = np.asarray(values, dtype=float)
    center = float(np.median(values))
    mad = float(np.median(np.abs(values - center)))
    scale = 1.4826 * mad
    if scale < floor:
        scale = floor
    return center, float(scale)


def silverman_bandwidth(values: np.ndarray, robust_scale: float) -> float:
    n = values.shape[0]
    std = float(np.std(values, ddof=1)) if n > 1 else robust_scale
    spread = min(std, robust_scale) if robust_scale > 0 else std
    bandwidth = 0.9 * max(spread, 1e-9) * n ** (-1.0 / 5.0)
    return float(max(bandwidth, 1e-6))


def gaussian_kde(values: np.ndarray, grid: np.ndarray, bandwidth: float) -> np.ndarray:
    """一维高斯核密度估计（NumPy 实现，无 scipy 依赖）。"""
    values = np.asarray(values, dtype=float)
    grid = np.asarray(grid, dtype=float)
    z = (grid[None, :] - values[:, None]) / bandwidth
    return np.exp(-0.5 * z ** 2).sum(axis=0) / (values.shape[0] * bandwidth * np.sqrt(2.0 * np.pi))


def _density_at(points: np.ndarray, values: np.ndarray, bandwidth: float) -> np.ndarray:
    z = (points[:, None] - values[None, :]) / bandwidth
    return np.exp(-0.5 * z ** 2).sum(axis=1) / (values.shape[0] * bandwidth * np.sqrt(2.0 * np.pi))


def _evidence_matrix(cohort_rows: list[dict[str, Any]], std_features: dict[str, Any]) -> dict[str, np.ndarray]:
    fwhm_s = max(float(std_features["fwhm_min"]), 1e-9)
    amp_s = max(float(std_features["peak_amplitude_ru"]), 1e-9)
    return {
        "baseline_distance": np.array(
            [row["distance"]["baseline_channel_distance"] for row in cohort_rows], dtype=float
        ),
        "peak_distance": np.array(
            [row["distance"]["peak_channel_distance"] for row in cohort_rows], dtype=float
        ),
        "fwhm_log_deviation": np.array(
            [abs(np.log(float(row["features"]["fwhm_min"]) / fwhm_s)) for row in cohort_rows], dtype=float
        ),
        "shoulder_rel_prominence": np.array(
            [float(row["features"]["max_secondary_prominence_ru"]) / amp_s for row in cohort_rows], dtype=float
        ),
    }


def detect_cohort(
    cohort_rows: list[dict[str, Any]],
    std_features: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """对整批样本执行自适应阈值判定，返回逐批结果与阈值/密度参数。"""
    batch_ids = [row["batch_id"] for row in cohort_rows]
    n = len(batch_ids)
    if std_features is None:
        std_features = {"fwhm_min": 5.42, "peak_amplitude_ru": 9.0}

    components = _evidence_matrix(cohort_rows, std_features)
    d_weighted = np.array([row["distance"]["morph_distance_weighted"] for row in cohort_rows], dtype=float)

    z_by_component: dict[str, np.ndarray] = {}
    component_params: dict[str, dict[str, float]] = {}
    for name, values in components.items():
        center, scale = robust_center_scale(values, CHANNEL_SCALE_FLOOR[name])
        z_by_component[name] = (values - center) / scale
        component_params[name] = {
            "center": round(center, 6),
            "robust_scale": round(scale, 6),
            "scale_floor": CHANNEL_SCALE_FLOOR[name],
        }

    z_matrix = np.vstack(list(z_by_component.values()))
    anomaly_score = np.max(z_matrix, axis=0)

    med_d, scale_d = robust_center_scale(d_weighted, floor=1e-6)
    z_weighted = (d_weighted - med_d) / scale_d

    med_s, scale_s = robust_center_scale(anomaly_score, floor=1e-6)
    t_fence = med_s + C.ROBUST_K_FENCE * scale_s
    t_watch = med_s + C.ROBUST_K_WATCH * scale_s

    bandwidth = silverman_bandwidth(anomaly_score, scale_s)
    grid_lo = max(-1.0, float(anomaly_score.min()) - 1.5 * bandwidth)
    grid_hi = float(anomaly_score.max()) + 1.5 * bandwidth
    kde_grid = np.linspace(grid_lo, grid_hi, KDE_GRID_POINTS)
    rho_grid = gaussian_kde(anomaly_score, kde_grid, bandwidth)
    rho_i = _density_at(anomaly_score, anomaly_score, bandwidth)

    # 主簇密度模式（中位数附近），随后从左向右找第一个显著密度谷作为簇间分界。
    mode_region = kde_grid <= med_s + scale_s
    main_mode_rho = float(np.max(rho_grid[mode_region])) if np.any(mode_region) else float(np.max(rho_grid))
    scan_start = med_s + VALLEY_SCAN_START_K * scale_s
    valley_t = None
    valley_rho = None
    for j in range(1, KDE_GRID_POINTS - 1):
        x = float(kde_grid[j])
        if x < scan_start:
            continue
        if rho_grid[j] <= rho_grid[j - 1] and rho_grid[j] <= rho_grid[j + 1]:
            if rho_grid[j] <= VALLEY_DENSITY_REL * main_mode_rho:
                valley_t = x
                valley_rho = float(rho_grid[j])
                break

    threshold_method = "robust_fence"
    threshold = float(t_fence)
    if valley_t is not None and valley_t >= med_s + 0.8 * scale_s and valley_t <= t_fence * 1.6:
        threshold = float(valley_t)
        threshold_method = "kde_valley_snap"

    per_batch: dict[str, dict[str, Any]] = {}
    for i, bid in enumerate(batch_ids):
        is_anomaly = bool(anomaly_score[i] >= threshold)
        per_batch[bid] = {
            "anomaly_score": round(float(anomaly_score[i]), 4),
            "score_components": {name: round(float(z_by_component[name][i]), 4) for name in components},
            "robust_z_weighted_distance": round(float(z_weighted[i]), 4),
            "local_density": round(float(rho_i[i]), 6),
            "score_over_threshold": round(float(anomaly_score[i] / threshold), 4) if threshold > 0 else None,
            "is_anomaly": is_anomaly,
            "conclusion": "异常" if is_anomaly else "正常",
        }

    cohort_params = {
        "score_definition": (
            "anomaly_score = max over 4 evidence channels of robust z=(x-median)/(1.4826*MAD, floor); "
            "channels=[baseline RMSE D_base, peak RMSE D_peak, |log(FWHM ratio)|, max secondary prominence/A_std]"
        ),
        "threshold": round(threshold, 4),
        "threshold_method": threshold_method,
        "threshold_robust_fence": round(float(t_fence), 4),
        "threshold_watch_band": round(float(t_watch), 4),
        "robust_k_fence": C.ROBUST_K_FENCE,
        "robust_k_watch": C.ROBUST_K_WATCH,
        "robust_center_score": round(med_s, 4),
        "robust_scale_score": round(scale_s, 4),
        "component_params": component_params,
        "weighted_distance_center": round(med_d, 6),
        "weighted_distance_robust_scale": round(scale_d, 6),
        "density": {
            "kernel": C.KDE_KERNEL,
            "bandwidth_method": C.KDE_BANDWIDTH_METHOD,
            "bandwidth": round(bandwidth, 6),
            "grid_points": KDE_GRID_POINTS,
            "grid_range": [round(grid_lo, 4), round(grid_hi, 4)],
            "valley_threshold_candidate": round(valley_t, 4) if valley_t is not None else None,
            "valley_density": round(valley_rho, 6) if valley_rho is not None else None,
            "main_mode_density": round(main_mode_rho, 6),
            "valley_density_rel_limit": VALLEY_DENSITY_REL,
        },
        "cohort_size": n,
        "anomaly_count": int(sum(1 for v in per_batch.values() if v["is_anomaly"])),
    }
    return {"per_batch": per_batch, "cohort_params": cohort_params}
