"""按频率通道在时间方向估计滑动基线，并定位相邻帧突变。

基线采用居中滑动中位数（对短时强信号稳健），窗口在批次首尾做截断处理：
边界帧只使用实际存在的窗口样本，不做零填充或边缘值复制，因此不会在首尾
制造额外的阶跃突变。
"""
from __future__ import annotations

from typing import Any

import numpy as np


def sliding_median_baseline(intensity: np.ndarray, window_frames: int) -> np.ndarray:
    """返回与 intensity 同形状的滑动中位数基线 B[t, f]。"""
    n_time = intensity.shape[0]
    window = int(window_frames)
    if window % 2 == 0:
        window += 1
    half = window // 2
    baseline = np.empty_like(intensity, dtype=float)
    for t in range(n_time):
        lo = max(0, t - half)
        hi = min(n_time, t + half + 1)
        baseline[t, :] = np.median(intensity[lo:hi, :], axis=0)
    return baseline


def robust_noise_sigma(deviation: np.ndarray) -> np.ndarray:
    """逐通道 MAD 稳健噪声底 (1.4826 * MAD)，形状 (n_freq,)。"""
    center = np.median(deviation, axis=0)
    mad = np.median(np.abs(deviation - center[None, :]), axis=0)
    return 1.4826 * mad + 1e-9


def _robust_z(values: np.ndarray) -> np.ndarray:
    med = float(np.median(values))
    mad = float(np.median(np.abs(values - med)))
    scale = 1.4826 * mad + 1e-9
    return 0.6745 * (values - med) / scale


def compute_change_frames(
    intensity: np.ndarray,
    baseline: np.ndarray,
    baseline_cfg: dict[str, Any],
    time_s: np.ndarray | None = None,
) -> dict[str, Any]:
    """相邻帧差分定位强度突变帧。

    返回逐帧汇总（长度 n_time）与突变帧索引/聚类。第 0 帧没有前一帧差分，
    其差分相关字段记为 0 / None。
    """
    n_time, n_freq = intensity.shape
    deviation = intensity - baseline

    frame_delta = np.diff(intensity, axis=0)  # frame_delta[k] = I[k+1]-I[k]
    diff_max = np.max(np.abs(frame_delta), axis=1)
    diff_median = np.median(np.abs(frame_delta), axis=1)
    diff_energy = np.mean(frame_delta**2, axis=1)
    z = _robust_z(diff_max)

    z_thr = float(baseline_cfg.get("change_z_threshold", 6.0))
    min_abs = float(baseline_cfg.get("change_min_abs_delta", 4.0))

    change_score = np.zeros(n_time, dtype=float)
    change_z = np.zeros(n_time, dtype=float)
    diff_max_full = np.zeros(n_time, dtype=float)
    diff_median_full = np.zeros(n_time, dtype=float)
    diff_energy_full = np.zeros(n_time, dtype=float)
    change_score[1:] = z
    change_z[1:] = z
    diff_max_full[1:] = diff_max
    diff_median_full[1:] = diff_median
    diff_energy_full[1:] = diff_energy

    is_change = np.zeros(n_time, dtype=bool)
    is_change[1:] = (z >= z_thr) & (diff_max >= min_abs)
    change_indices = [int(i) for i in np.flatnonzero(is_change)]

    clusters: list[dict[str, Any]] = []
    for idx in change_indices:
        if clusters and idx - clusters[-1]["end_frame"] <= 2:
            clusters[-1]["end_frame"] = idx
            clusters[-1]["frames"].append(idx)
            clusters[-1]["max_score"] = max(clusters[-1]["max_score"], float(change_score[idx]))
        else:
            clusters.append(
                {"start_frame": idx, "end_frame": idx, "frames": [idx], "max_score": float(change_score[idx])}
            )
    for cluster in clusters:
        cluster["score"] = round(cluster.pop("max_score"), 3)

    dev_median = np.median(deviation, axis=1)
    dev_p95 = np.percentile(deviation, 95, axis=1)
    dev_max = np.max(deviation, axis=1)

    frame_rows = []
    for t in range(n_time):
        frame_rows.append(
            {
                "frame_index": t,
                "time_s": round(float(time_s[t] if time_s is not None else t), 3),
                "baseline_dev_median": round(float(dev_median[t]), 4),
                "baseline_dev_p95": round(float(dev_p95[t]), 4),
                "baseline_dev_max": round(float(dev_max[t]), 4),
                "frame_diff_max": round(float(diff_max_full[t]), 4),
                "frame_diff_median": round(float(diff_median_full[t]), 4),
                "frame_diff_energy": round(float(diff_energy_full[t]), 4),
                "change_z": round(float(change_z[t]), 3),
                "is_change_frame": bool(is_change[t]),
            }
        )

    return {
        "frame_rows": frame_rows,
        "change_frame_indices": change_indices,
        "change_clusters": clusters,
        "thresholds": {"change_z_threshold": z_thr, "change_min_abs_delta": min_abs},
        "change_z_series": change_z,
    }


def edge_truncation_check(intensity: np.ndarray, window_frames: int) -> dict[str, Any]:
    """自检：边缘截断基线形状正确且不引入 NaN；首尾半窗内基线仍有限。"""
    baseline = sliding_median_baseline(intensity, window_frames)
    half = window_frames // 2
    edge_band = min(half, intensity.shape[0] // 4)
    return {
        "shape_ok": baseline.shape == intensity.shape,
        "no_nan": bool(np.isfinite(baseline).all()),
        "edge_window_frames": int(edge_band),
        "edge_baseline_std": float(np.std(baseline[:edge_band, :])),
        "tail_baseline_std": float(np.std(baseline[-edge_band:, :])),
    }
