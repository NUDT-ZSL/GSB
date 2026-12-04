"""时钟模型最小二乘拟合、MAD 离群剔除与残差分析。"""
import numpy as np

# 时钟模型：以配对事件的（振动时刻 - 画面时刻）为观测量 d，
# 拟合 d = offset_ms + drift * t_video，drift 无量纲，输出换算为 ppm。
# 统一时间基取视频时钟：t_unified = (t_vib - offset_ms) / (1 + drift)


def fit_linear(x, y):
    """最小二乘拟合 y = c0 + c1 * x，返回 (c0, c1)。"""
    a = np.column_stack([np.ones_like(x), x])
    coef, _, _, _ = np.linalg.lstsq(a, y, rcond=None)
    return float(coef[0]), float(coef[1])


def fit_clock_model(pairs, mad_k, mad_floor_ms):
    """拟合时钟模型，先按残差 MAD 剔除离群配对再重新拟合。"""
    x = np.array([p["video_time_ms"] for p in pairs], dtype=np.float64)
    d = np.array([p["observation_ms"] for p in pairs], dtype=np.float64)
    c0, c1 = fit_linear(x, d)
    resid = d - (c0 + c1 * x)
    med = float(np.median(resid))
    mad = float(np.median(np.abs(resid - med)))
    scale = max(1.4826 * mad, mad_floor_ms)
    limit = mad_k * scale
    keep = [i for i in range(len(pairs))
            if abs(resid[i] - med) <= limit]
    drop = [i for i in range(len(pairs)) if i not in set(keep)]
    if keep:
        c0, c1 = fit_linear(x[keep], d[keep])
    return {
        "offset_ms": c0,
        "drift": c1,
        "drift_ppm": c1 * 1e6,
        "keep": keep,
        "drop": drop,
        "mad_ms": round(mad, 6),
        "reject_limit_ms": round(limit, 6),
    }


def correct_vib_time(time_ms, offset_ms, drift):
    """把振动设备时刻映射到统一整数毫秒时间基（视频时钟）。"""
    return int(round((time_ms - offset_ms) / (1.0 + drift)))


def residual_stats(residuals):
    """残差分布统计与固定宽度直方图。"""
    arr = np.asarray(residuals, dtype=np.float64)
    med = float(np.median(arr))
    stats = {
        "count": int(arr.size),
        "mean_ms": round(float(np.mean(arr)), 6),
        "std_ms": round(float(np.std(arr)), 6),
        "median_ms": round(med, 6),
        "mad_ms": round(float(np.median(np.abs(arr - med))), 6),
        "min_ms": int(np.min(arr)),
        "max_ms": int(np.max(arr)),
    }
    bin_width = 10
    lo = int(np.floor(arr.min() / bin_width)) * bin_width
    hi = int(np.ceil(arr.max() / bin_width)) * bin_width
    edges = list(range(lo, hi + bin_width, bin_width))
    counts, _ = np.histogram(arr, bins=np.array(edges, dtype=np.float64))
    stats["histogram"] = {
        "bin_width_ms": bin_width,
        "edges_ms": edges,
        "counts": [int(c) for c in counts],
    }
    return stats


def build_out_of_tolerance(timeline, tolerance_ms):
    """按配置容差把连续超差配对归并为片段并分类。

    残差 r = 校正后振动时刻 - 画面时刻；r > 0 画面超前，r < 0 振动超前。
    片段内残差随里程近似常数判为固定偏移型，显著单调增长判为漂移型。
    """
    flagged = [t for t in timeline if abs(t["residual_ms"]) > tolerance_ms]
    segments = []
    current = []
    for entry in flagged:
        if current and entry["pair_seq"] != current[-1]["pair_seq"] + 1:
            segments.append(current)
            current = []
        current.append(entry)
    if current:
        segments.append(current)
    result = []
    for seq, group in enumerate(segments, start=1):
        residuals = np.array([g["residual_ms"] for g in group],
                             dtype=np.float64)
        times = np.array([g["corrected_video_ms"] for g in group],
                         dtype=np.float64)
        mean_resid = float(np.mean(residuals))
        if len(group) >= 2 and times[-1] > times[0]:
            _, slope = fit_linear(times, residuals)
            change = abs(slope) * (times[-1] - times[0])
            kind = "drift" if change > tolerance_ms else "constant_offset"
        else:
            kind = "constant_offset"
        result.append({
            "segment_id": "S%03d" % seq,
            "pair_ids": [g["pair_id"] for g in group],
            "start_unified_ms": int(min(
                g["corrected_video_ms"] for g in group)),
            "end_unified_ms": int(max(
                g["corrected_video_ms"] for g in group)),
            "count": len(group),
            "mean_residual_ms": round(mean_resid, 6),
            "residual_sign": "positive" if mean_resid > 0 else "negative",
            "direction": ("video_ahead" if mean_resid > 0
                          else "vib_ahead"),
            "type": kind,
        })
    return result
