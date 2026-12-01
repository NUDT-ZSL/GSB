"""形态特征提取：峰位、半高全宽、升降斜率与多候选峰记录。

输入为统一网格上的平滑函数 ``f(t)``（B 样条函数型表示的复算值）。
所有时间量均以声明时间刻度 ``config.TIME_UNIT``（min）表示。
"""
from __future__ import annotations

from typing import Any

import numpy as np

from . import config as C


def _parabolic_peak_refine(t: np.ndarray, f: np.ndarray, i: int) -> tuple[float, float]:
    """三点抛物线亚网格峰位 refinement，返回 (t_peak, y_peak)。"""
    step = float(t[1] - t[0])
    if 0 < i < len(f) - 1:
        y0, y1, y2 = float(f[i - 1]), float(f[i]), float(f[i + 1])
        denom = y0 - 2.0 * y1 + y2
        delta = 0.5 * (y0 - y2) / denom if abs(denom) > 1e-12 else 0.0
        delta = float(np.clip(delta, -1.0, 1.0))
        t_peak = float(t[i] + delta * step)
        y_peak = float(y1 - 0.25 * (y0 - y2) * delta)
        return t_peak, y_peak
    return float(t[i]), float(f[i])


def _crossing_time(t: np.ndarray, f: np.ndarray, level: float, rising: bool) -> float:
    """线性插值求 ``f`` 与 ``level`` 的穿越时刻。"""
    if rising:
        idx = int(np.argmax(f >= level))
        if idx <= 0:
            return float(t[0])
        i0, i1 = idx - 1, idx
    else:
        idx_from_right = int(np.argmax(f[::-1] >= level))
        idx = len(f) - 1 - idx_from_right
        if idx >= len(f) - 1:
            return float(t[-1])
        i0, i1 = idx, idx + 1
    y0, y1 = float(f[i0]), float(f[i1])
    if abs(y1 - y0) < 1e-12:
        return float(t[i1])
    frac = (level - y0) / (y1 - y0)
    return float(t[i0] + frac * (t[i1] - t[i0]))


def _prominence_peaks(t: np.ndarray, f: np.ndarray, prom_min: float) -> list[dict[str, Any]]:
    """列出局部极大值及其突出度（prominence），过滤低于阈值者。"""
    peaks: list[dict[str, Any]] = []
    n = len(f)
    for i in range(1, n - 1):
        if not (f[i] > f[i - 1] and f[i] >= f[i + 1]):
            continue
        # 向左走到更高点或边界，记录途中最低值
        left_min = float(f[i])
        j = i - 1
        while j >= 0 and f[j] <= f[i]:
            left_min = min(left_min, float(f[j]))
            j -= 1
        right_min = float(f[i])
        j = i + 1
        while j < n and f[j] <= f[i]:
            right_min = min(right_min, float(f[j]))
            j += 1
        prominence = float(f[i] - max(left_min, right_min))
        if prominence >= prom_min:
            t_ref, y_ref = _parabolic_peak_refine(t, f, i)
            # 排除时域边界附近的样条端点伪峰（真实峰位远离 [0, 30] 两端）
            if t_ref < C.T_MIN + 1.0 or t_ref > C.T_MAX - 1.0:
                continue
            peaks.append(
                {
                    "kind": "secondary_peak" if i != int(np.argmax(f)) else "primary_peak",
                    "time_min": round(t_ref, 4),
                    "response_ru": round(y_ref, 6),
                    "prominence_ru": round(prominence, 4),
                    "grid_index": int(i),
                }
            )
    return peaks


def _plateau_runs(t: np.ndarray, f: np.ndarray, fmax: float, amplitude: float) -> list[dict[str, Any]]:
    """检测接近峰顶的平坦段（``f >= fmax - tol`` 的连续区间）。"""
    tol = max(C.PLATEAU_ABS_TOL_RU, C.PLATEAU_REL_TOL * amplitude)
    mask = f >= (fmax - tol)
    runs: list[dict[str, Any]] = []
    i = 0
    while i < len(mask):
        if not mask[i]:
            i += 1
            continue
        j = i
        while j + 1 < len(mask) and mask[j + 1]:
            j += 1
        runs.append(
            {
                "kind": "summit_plateau",
                "time_left_min": round(float(t[i]), 3),
                "time_right_min": round(float(t[j]), 3),
                "time_center_min": round(0.5 * (float(t[i]) + float(t[j])), 3),
                "width_min": round(float(t[j] - t[i]), 3),
                "level_ru": round(float(fmax - tol), 4),
                "tolerance_ru": round(float(tol), 4),
            }
        )
        i = j + 1
    return runs


def _shoulder_markers(
    t: np.ndarray,
    f: np.ndarray,
    t_peak: float,
    t_left_half: float,
    t_right_half: float,
) -> list[dict[str, Any]]:
    """在两侧翼上定位“斜率变缓/曲率凸起”的肩峰候选点。

    肩峰（即使与主峰融合、不形成独立局部极大）会在侧翼造成一段斜率
    显著变缓与附加曲率扰动。这里在半高穿越点附近的侧翼窗口内寻找
    ``|df/dt|`` 的局部极小（变缓点），并记录其斜率与相对翼内最陡
    斜率的比值，作为可复核的肩峰位置证据。
    """
    d1 = np.gradient(f, t)
    markers: list[dict[str, Any]] = []
    step = float(t[1] - t[0])

    for flank, lo, hi, sign in (
        ("rising", max(t[0], t_left_half - 1.0), t_peak - 1.0, +1.0),
        ("falling", t_peak + 1.0, min(t[-1], t_right_half + 1.0), -1.0),
    ):
        window = (t >= lo) & (t <= hi)
        idx = np.where(window)[0]
        if idx.size < 5:
            continue
        slope_mag = np.abs(d1[idx])
        steepest = float(np.max(slope_mag))
        if steepest < 1e-6:
            continue
        # 局部斜率极小点（变缓），取变缓比例最显著者
        best = None
        for k in range(1, idx.size - 1):
            gi = int(idx[k])
            if abs(d1[gi]) > abs(d1[gi - 1]) or abs(d1[gi]) > abs(d1[gi + 1]):
                continue
            flatten_ratio = float(abs(d1[gi]) / steepest)
            # 变缓点必须明显缓于翼内最陡段
            if flatten_ratio > 0.55:
                continue
            candidate = {
                "kind": "shoulder_flattening",
                "flank": flank,
                "time_min": round(float(t[gi]), 3),
                "slope_ru_per_min": round(float(d1[gi]), 4),
                "flatten_ratio": round(flatten_ratio, 3),
                "steepest_slope_ru_per_min": round(steepest, 4),
                "grid_index": gi,
            }
            if best is None or flatten_ratio < best["flatten_ratio"]:
                best = candidate
        if best is not None:
            markers.append(best)
    return markers


def _edge_slope(t: np.ndarray, f: np.ndarray) -> tuple[float, float, float, float]:
    """在外缘基线窗口上做线性拟合，返回 (斜率, 左中位, 右中位, 联合中位)。"""
    edge_mask = (t <= C.BASELINE_EDGE_LEFT_MAX_T) | (t >= C.BASELINE_EDGE_RIGHT_MIN_T)
    slope, intercept = np.polyfit(t[edge_mask], f[edge_mask], 1)
    left = float(np.median(f[t <= C.BASELINE_EDGE_LEFT_MAX_T]))
    right = float(np.median(f[t >= C.BASELINE_EDGE_RIGHT_MIN_T]))
    return float(slope), left, right, float(np.median(np.r_[f[t <= C.BASELINE_EDGE_LEFT_MAX_T], f[t >= C.BASELINE_EDGE_RIGHT_MIN_T]]))


def extract_features(t: np.ndarray, f: np.ndarray, residual_rmse: float = 0.0) -> dict[str, Any]:
    """从平滑函数提取全部形态特征，返回 JSON 可序列化字典。"""
    t = np.asarray(t, dtype=float)
    f = np.asarray(f, dtype=float)
    dt = float(t[1] - t[0])

    edge_slope, base_left, base_right, baseline = _edge_slope(t, f)

    i_peak = int(np.argmax(f))
    t_peak, y_peak = _parabolic_peak_refine(t, f, i_peak)
    amplitude = y_peak - baseline

    half_level = baseline + 0.5 * amplitude
    t_left_half = _crossing_time(t, f, half_level, rising=True)
    t_right_half = _crossing_time(t, f, half_level, rising=False)
    fwhm = t_right_half - t_left_half
    fwhm_left = t_peak - t_left_half
    fwhm_right = t_right_half - t_peak
    asym_ratio = float(fwhm_right / fwhm_left) if fwhm_left > 1e-9 else 1.0

    # 升降段斜率：半高穿越点 -> 峰位段的最小二乘斜率（稳健、可复算）
    rise_mask = (t >= t_left_half) & (t <= t_peak)
    fall_mask = (t >= t_peak) & (t <= t_right_half)
    if rise_mask.sum() >= 2:
        rise_slope = float(np.polyfit(t[rise_mask], f[rise_mask], 1)[0])
    else:
        rise_slope = 0.0
    if fall_mask.sum() >= 2:
        fall_slope = float(np.polyfit(t[fall_mask], f[fall_mask], 1)[0])
    else:
        fall_slope = 0.0
    d1 = np.gradient(f, dt)
    rise_max = float(np.max(d1[rise_mask])) if rise_mask.any() else 0.0
    fall_min = float(np.min(d1[fall_mask])) if fall_mask.any() else 0.0

    prominence_peaks = _prominence_peaks(t, f, C.PROMINENCE_MIN_RU)
    # 确保主候选记录存在（即使突出度阈值过滤）
    if not any(p["grid_index"] == i_peak for p in prominence_peaks):
        prominence_peaks.insert(
            0,
            {
                "kind": "primary_peak",
                "time_min": round(t_peak, 4),
                "response_ru": round(y_peak, 6),
                "prominence_ru": round(float(y_peak - baseline), 4),
                "grid_index": i_peak,
            },
        )
    plateaus = _plateau_runs(t, f, float(f[i_peak]), amplitude)
    shoulder_markers = _shoulder_markers(t, f, t_peak, t_left_half, t_right_half)

    # 汇总多候选峰记录：突出度峰 + 平顶段 + 斜率变缓肩峰点
    candidates: list[dict[str, Any]] = []
    for p in prominence_peaks:
        candidates.append({k: v for k, v in p.items()})
    for run in plateaus:
        candidates.append(dict(run))
    for marker in shoulder_markers:
        candidates.append(dict(marker))
    candidates.sort(key=lambda c: float(c.get("time_min", 0.0)))
    for seq, cand in enumerate(candidates, start=1):
        cand["candidate_id"] = f"C{seq:02d}"

    secondary_peaks = [p for p in prominence_peaks if p["kind"] == "secondary_peak"]
    best_secondary_prom = max((p["prominence_ru"] for p in secondary_peaks), default=0.0)
    widest_plateau = max((p["width_min"] for p in plateaus), default=0.0)
    best_marker = None
    if shoulder_markers:
        best_marker = min(shoulder_markers, key=lambda m: m["flatten_ratio"])

    # 肩峰综合指数（0~1，仅用于分级/归因排序，阈值在 attribution/grading 中声明）
    shoulder_index = 0.0
    shoulder_index += min(1.0, best_secondary_prom / C.SHOULDER_PROMINENCE_RU) * 0.45
    shoulder_index += min(1.0, max(0.0, (widest_plateau - 0.7) / (C.SHOULDER_PLATEAU_WIDTH_MIN - 0.7))) * 0.30
    asym_dev = abs(np.log(asym_ratio))
    shoulder_index += min(1.0, asym_dev / abs(np.log(C.SHOULDER_ASYM_HI))) * 0.25
    if best_marker is not None:
        shoulder_index += (1.0 - best_marker["flatten_ratio"]) * 0.15
    shoulder_index = float(np.clip(shoulder_index, 0.0, 1.0))

    return {
        "time_unit": C.TIME_UNIT,
        "response_unit": C.RESPONSE_UNIT,
        "peak_t_min": round(t_peak, 4),
        "peak_y_ru": round(y_peak, 6),
        "baseline_left_ru": round(base_left, 6),
        "baseline_right_ru": round(base_right, 6),
        "baseline_median_ru": round(baseline, 6),
        "peak_amplitude_ru": round(amplitude, 6),
        "half_level_ru": round(half_level, 6),
        "half_left_t_min": round(t_left_half, 4),
        "half_right_t_min": round(t_right_half, 4),
        "fwhm_min": round(fwhm, 4),
        "fwhm_left_min": round(fwhm_left, 4),
        "fwhm_right_min": round(fwhm_right, 4),
        "fwhm_asym_ratio": round(asym_ratio, 4),
        "rise_slope_ru_per_min": round(rise_slope, 5),
        "fall_slope_ru_per_min": round(fall_slope, 5),
        "rise_slope_abs_ru_per_min": round(abs(rise_slope), 5),
        "fall_slope_abs_ru_per_min": round(abs(fall_slope), 5),
        "rise_slope_max_ru_per_min": round(rise_max, 5),
        "fall_slope_min_ru_per_min": round(fall_min, 5),
        "edge_slope_ru_per_min": round(edge_slope, 5),
        "n_prominence_peaks": int(len(prominence_peaks)),
        "n_secondary_peaks": int(len(secondary_peaks)),
        "max_secondary_prominence_ru": round(float(best_secondary_prom), 4),
        "widest_plateau_width_min": round(float(widest_plateau), 3),
        "shoulder_marker": best_marker,
        "shoulder_index": round(shoulder_index, 4),
        "candidate_peaks": candidates,
        "fit_residual_rmse_ru": round(float(residual_rmse), 6),
    }
