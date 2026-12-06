"""检测曲线的谱峰读数。

流程（对应业务要求 4）：
1. Savitzky-Golay 滑动多项式平滑；
2. 以峰高与 prominence 门限用 ``find_peaks`` 稳健候选，再在候选附近的
   一阶导数过零点（正→负）上线性插值，亚样本定位局部极大值；
3. 相邻峰之间以区间最小点作为共享谷底；首/尾峰外侧以基线 5% 高度
   交叉作为基线侧谷底，据此计算谷-谷峰宽与半高宽；
4. 计算相邻峰之间的谷深与色谱分离度 ``Rs = 2Δt / (w左 + w右)``。
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass, asdict
from typing import Any

import numpy as np
from scipy.signal import find_peaks, peak_prominences, savgol_filter


@dataclass
class PeakRecord:
    peak_index: int
    time_s: float
    height: float
    amplitude_above_baseline: float
    sample_position: float
    left_valley_s: float
    right_valley_s: float
    width_valley_s: float
    width_fwhm_s: float | None
    valley_depth: float | None
    valley_depth_ratio: float | None
    resolution_prev: float | None
    prominence: float
    confidence: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def odd_window_samples(window_s: float, fs: float, polyorder: int, n_samples: int) -> int:
    window = int(round(window_s * fs))
    if window % 2 == 0:
        window += 1
    minimum = polyorder + 2
    if minimum % 2 == 0:
        minimum += 1
    window = max(window, minimum)
    max_window = n_samples if n_samples % 2 == 1 else n_samples - 1
    return max(5, min(window, max_window))


def smooth_signal(y: np.ndarray, fs: float, window_s: float, polyorder: int) -> np.ndarray:
    y = np.asarray(y, dtype=np.float64)
    window = odd_window_samples(window_s, fs, polyorder, len(y))
    return savgol_filter(y, window, polyorder, mode="interp")


def _zero_crossings(dy: np.ndarray, kind: str) -> list[tuple[float, float]]:
    """返回导数过零点的样本坐标（浮点）。"""

    crossings: list[tuple[float, float]] = []
    for i in range(len(dy) - 1):
        a, b = dy[i], dy[i + 1]
        if kind == "max" and a > 0.0 and b <= 0.0:
            denom = a - b
            if abs(denom) < 1e-15:
                continue
            crossings.append((i + a / denom, 0.0))
        elif kind == "min" and a < 0.0 and b >= 0.0:
            denom = b - a
            if abs(denom) < 1e-15:
                continue
            crossings.append((i + (-a) / denom, 0.0))
    return crossings


def _interp_at(y: np.ndarray, position: float) -> float:
    return float(np.interp(position, np.arange(len(y)), y))


def _level_crossing(y_s: np.ndarray, center_pos: float, level: float,
                    search_lo: int, search_hi: int) -> float | None:
    """在搜索区间内找 y_s 与 level 的交叉点，返回距 center_pos 最近者。"""

    lo = max(0, search_lo)
    hi = min(len(y_s) - 1, search_hi)
    best: float | None = None
    best_dist = np.inf
    for i in range(lo, hi):
        y0, y1 = y_s[i], y_s[i + 1]
        if y1 == y0:
            continue
        if (y0 - level) * (y1 - level) <= 0 and not (y0 == level == y1):
            pos = i + (level - y0) / (y1 - y0)
            dist = abs(pos - center_pos)
            if dist < best_dist:
                best_dist = dist
                best = float(pos)
    return best


def _refine_to_crossing(index: int, crossings: list[tuple[float, float]],
                        max_distance: float = 6.0) -> float:
    """把整数峰索引吸附到附近最近的导数过零亚样本位置。"""

    best = float(index)
    best_distance = max_distance
    for position, _ in crossings:
        distance = abs(position - index)
        if distance <= max_distance and distance < best_distance:
            best_distance = distance
            best = float(position)
    return best


def detect_peaks(
    t: np.ndarray,
    y: np.ndarray,
    *,
    smooth_window_s: float = 0.24,
    polyorder: int = 3,
    min_prominence_sigma: float = 4.0,
    min_prominence_abs: float = 0.08,
    min_height_abs: float = 0.05,
    valley_prominence_frac: float = 0.015,
    valley_search_s: float = 8.0,
    baseline_level_frac: float = 0.05,
    noise_sigma: float = 0.0,
    min_fwhm_s: float = 0.0,
    return_smoothed: bool = False,
) -> list[PeakRecord] | tuple[list[PeakRecord], np.ndarray]:
    """在曲线 ``y`` 上定位谱峰并计算逐峰参数。"""

    t = np.asarray(t, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    if len(t) != len(y) or len(y) < 9:
        raise ValueError("峰检测要求 t 与 y 等长且至少 9 个样本")
    dt = float(np.median(np.diff(t))) if len(t) > 1 else 1.0 / 50.0
    fs = 1.0 / dt if dt > 0 else 50.0
    n_samples = len(y)
    y_s = smooth_signal(y, fs, smooth_window_s, polyorder)
    derivative = np.gradient(y_s, dt)

    baseline = float(np.median(y_s))
    amplitude_scale = max(float(np.max(y_s)) - baseline, 1e-9)
    prominence_threshold = max(float(min_prominence_abs),
                               float(min_prominence_sigma) * float(noise_sigma))
    height_threshold = baseline + float(min_height_abs)
    search_samples = int(round(valley_search_s / dt))

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        peak_idx, peak_props = find_peaks(
            y_s, prominence=prominence_threshold, height=height_threshold
        )
    max_crossings = _zero_crossings(derivative, "max")
    min_crossings = _zero_crossings(derivative, "min")

    candidates: list[dict[str, Any]] = []
    for order, index in enumerate(peak_idx):
        position = _refine_to_crossing(int(index), max_crossings)
        height = _interp_at(y_s, position)
        candidates.append({
            "position": position,
            "time_s": float(np.interp(position, np.arange(n_samples), t)),
            "height": height,
            "amplitude": height - baseline,
            "prominence": float(peak_props["prominences"][order]),
        })
    candidates.sort(key=lambda item: item["time_s"])

    records: list[PeakRecord] = []
    for order, cand in enumerate(candidates):
        position = cand["position"]
        amplitude = cand["amplitude"]

        # 左侧谷底：与前一峰共享的区间最小点；首峰用基线水平交叉。
        if order > 0:
            left_index = int(round(candidates[order - 1]["position"]))
            right_index = int(round(position))
            segment = y_s[left_index:right_index + 1]
            valley_index = left_index + int(np.argmin(segment))
            left_valley_pos = _refine_to_crossing(valley_index, min_crossings, max_distance=3.0)
        else:
            level = baseline + baseline_level_frac * amplitude
            crossing = _level_crossing(
                y_s, position, level,
                int(position) - search_samples, int(position),
            )
            left_valley_pos = crossing if crossing is not None else max(0.0, position - search_samples)

        # 右侧谷底：与后一峰共享的区间最小点；尾峰用基线水平交叉。
        if order < len(candidates) - 1:
            left_index = int(round(position))
            right_index = int(round(candidates[order + 1]["position"]))
            segment = y_s[left_index:right_index + 1]
            valley_index = left_index + int(np.argmin(segment))
            right_valley_pos = _refine_to_crossing(valley_index, min_crossings, max_distance=3.0)
        else:
            level = baseline + baseline_level_frac * amplitude
            crossing = _level_crossing(
                y_s, position, level,
                int(position), int(position) + search_samples,
            )
            right_valley_pos = crossing if crossing is not None else min(
                float(n_samples - 1), position + search_samples)

        left_time = float(np.interp(left_valley_pos, np.arange(n_samples), t))
        right_time = float(np.interp(right_valley_pos, np.arange(n_samples), t))
        width_valley = max(right_time - left_time, 1e-6)

        half_level = baseline + 0.5 * amplitude
        fwhm_left = _level_crossing(
            y_s, position, half_level,
            int(left_valley_pos), int(position),
        )
        fwhm_right = _level_crossing(
            y_s, position, half_level,
            int(position), int(right_valley_pos) + 1,
        )
        width_fwhm: float | None = None
        if fwhm_left is not None and fwhm_right is not None:
            width_fwhm = float(
                np.interp(fwhm_right, np.arange(n_samples), t)
                - np.interp(fwhm_left, np.arange(n_samples), t)
            )

        valley_depth: float | None = None
        valley_depth_ratio: float | None = None
        resolution_prev: float | None = None
        if order > 0:
            previous = records[order - 1]
            valley_height = _interp_at(y_s, left_valley_pos)
            valley_depth = float(min(previous.height, cand["height"]) - valley_height)
            valley_depth_ratio = float(
                valley_depth / max(min(previous.height, cand["height"]), 1e-9))
            if previous.width_valley_s > 0 and width_valley > 0:
                resolution_prev = float(
                    2.0 * (cand["time_s"] - previous.time_s)
                    / (previous.width_valley_s + width_valley)
                )

        confidence = float(np.clip(cand["prominence"] / max(prominence_threshold, 1e-9),
                                   0.0, 1.0))
        records.append(PeakRecord(
            peak_index=order,
            time_s=cand["time_s"],
            height=cand["height"],
            amplitude_above_baseline=float(amplitude),
            sample_position=float(position),
            left_valley_s=left_time,
            right_valley_s=right_time,
            width_valley_s=width_valley,
            width_fwhm_s=width_fwhm,
            valley_depth=valley_depth,
            valley_depth_ratio=valley_depth_ratio,
            resolution_prev=resolution_prev,
            prominence=cand["prominence"],
            confidence=confidence,
        ))

    # 宽度门限：滤除泵脉冲/气泡尖峰残留的窄刺峰（真实色谱峰 FWHM 显著更宽）。
    if min_fwhm_s > 0.0:
        records = [
            record for record in records
            if record.width_fwhm_s is None or record.width_fwhm_s >= min_fwhm_s
        ]
    records.sort(key=lambda r: r.time_s)
    for index, record in enumerate(records):
        record.peak_index = index
        if index > 0:
            previous = records[index - 1]
            if previous.width_valley_s > 0 and record.width_valley_s > 0:
                record.resolution_prev = float(
                    2.0 * (record.time_s - previous.time_s)
                    / (previous.width_valley_s + record.width_valley_s)
                )

    if return_smoothed:
        return records, y_s
    return records


def measure_peaks(t: np.ndarray, y: np.ndarray, **kwargs: Any) -> list[PeakRecord]:
    """``detect_peaks`` 的语义别名（真值几何度量使用）。"""

    return detect_peaks(t, y, **kwargs)


def match_peaks(pre: list[PeakRecord], post: list[PeakRecord],
                tolerance_s: float) -> list[dict[str, Any]]:
    """按保留时间做全局最优一一匹配（匈牙利分配 + 距离门限）。

    密集峰表下贪心最近匹配会把干扰尖峰错配到真实峰；这里用
    ``scipy.optimize.linear_sum_assignment`` 最小化总时间距离，
    超过 ``tolerance_s`` 的分配视为未匹配。
    """

    from scipy.optimize import linear_sum_assignment

    pre_sorted = sorted(pre, key=lambda r: r.time_s)
    post_sorted = sorted(post, key=lambda r: r.time_s)
    matches: list[dict[str, Any]] = []
    if not pre_sorted:
        for post_record in post_sorted:
            matches.append({"pre": None, "post": post_record, "distance_s": None})
        return matches
    if not post_sorted:
        for pre_record in pre_sorted:
            matches.append({"pre": pre_record, "post": None, "distance_s": None})
        return matches

    cost = np.abs(
        np.asarray([p.time_s for p in pre_sorted], dtype=float)[:, None]
        - np.asarray([p.time_s for p in post_sorted], dtype=float)[None, :]
    )
    row_ind, col_ind = linear_sum_assignment(cost)
    matched_pre: set[int] = set()
    matched_post: set[int] = set()
    assigned_pre: set[int] = set()
    assigned_post: set[int] = set()
    for i, j in zip(row_ind, col_ind):
        assigned_pre.add(int(i))
        assigned_post.add(int(j))
        distance = float(cost[i, j])
        if distance <= tolerance_s:
            matched_pre.add(int(i))
            matched_post.add(int(j))
            matches.append({
                "pre": pre_sorted[i], "post": post_sorted[j],
                "distance_s": distance,
            })
        else:
            matches.append({
                "pre": pre_sorted[i], "post": None, "distance_s": distance,
            })
    for i, pre_record in enumerate(pre_sorted):
        if i not in assigned_pre:
            matches.append({"pre": pre_record, "post": None, "distance_s": None})
    for j, post_record in enumerate(post_sorted):
        if j not in assigned_post:
            matches.append({"pre": None, "post": post_record, "distance_s": None})
    matches.sort(key=lambda m: (
        m["pre"].time_s if m["pre"] is not None else m["post"].time_s))
    return matches
