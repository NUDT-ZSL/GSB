"""链路段健康采样：滑动窗口聚合与劣化区间标记（全程整数运算）。"""


def health_at(series, step):
    """取某逻辑步的健康值，越界取末值（仿真视界外延用）。"""
    if step < 0:
        return series[0]
    if step >= len(series):
        return series[-1]
    return series[step]


def windowed_values(series, window, lo=0, hi=None):
    """对 [lo, hi) 步范围计算整数滑动均值（均值向下取整）。"""
    if hi is None:
        hi = len(series)
    values = []
    for i in range(lo, hi):
        start = max(0, i - window + 1)
        chunk = series[start : i + 1]
        values.append(sum(chunk) // len(chunk))
    return values


def degraded_intervals(series, window, threshold, period, lo=0, hi=None):
    """连续低于阈值的窗口合并为劣化区间，时间单位为秒。"""
    if hi is None:
        hi = len(series)
    values = windowed_values(series, window, lo, hi)
    intervals = []
    current = None
    for offset, value in enumerate(values):
        step = lo + offset
        if value < threshold:
            if current is None:
                current = {"start_step": step, "end_step": step, "values": [value]}
            else:
                current["end_step"] = step
                current["values"].append(value)
        else:
            if current is not None:
                intervals.append(_finalize(current, period))
                current = None
    if current is not None:
        intervals.append(_finalize(current, period))
    return intervals


def _finalize(current, period):
    values = current["values"]
    return {
        "start": current["start_step"] * period,
        "end": (current["end_step"] + 1) * period,
        "start_step": current["start_step"],
        "end_step": current["end_step"],
        "min_health": min(values),
        "avg_health": sum(values) // len(values),
    }


def compute_health_report(health, policy):
    """全部链路段的窗口化健康值与劣化区间。"""
    window = policy["health_window"]
    threshold = policy["health_threshold"]
    period = health["period"]
    links = {}
    for link, series in health["samples"].items():
        links[link] = {
            "windowed": windowed_values(series, window),
            "degraded_intervals": degraded_intervals(
                series, window, threshold, period
            ),
        }
    return {"period": period, "threshold": threshold, "window": window, "links": links}


def overlap_seconds(a_start, a_end, b_start, b_end):
    """两个闭开区间 [start, end) 的重叠秒数。"""
    return max(0, min(a_end, b_end) - max(a_start, b_start))
