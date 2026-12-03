"""滑动窗口最小滤波带宽估计（业务要求 2），主实现（NumPy 向量化）。

声明口径：
  * 秒 t 的估计窗口为 [max(0, t-W+1), t]，取窗口内有效（非缺失）采样的最小值；
  * 窗口内全部缺失 -> 该秒标记为 undecidable（不可判定），估计值为 NaN；
  * 当秒 RTT > spike_factor * 前 baseline_span 秒 RTT 中位数 -> 判定时延突增，
    估计值减半并标记 rtt_spike（保守口径，宁可低估不可高估）。
"""
from __future__ import annotations

import numpy as np

FLAG_OK = "ok"
FLAG_SPIKE = "rtt_spike"
FLAG_UNDECIDABLE = "undecidable"


def estimate_link(
    bw: np.ndarray,
    rtt: np.ndarray,
    window: int,
    spike_factor: float = 2.0,
    baseline_span: int = 30,
    t0: int = 0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """返回 (est, flag, win_lo, win_hi)。仅计算 t >= t0 的部分（增量重算用），
    t < t0 的 est 为 NaN、flag 为空串，由调用方沿用上一版结果。"""
    T = bw.shape[0]
    est = np.full(T, np.nan)
    flag = np.full(T, "", dtype=object)
    win_lo = np.maximum(0, np.arange(T) - window + 1)
    win_hi = np.arange(T)
    if t0 >= T:
        return est, flag, win_lo, win_hi

    # 用 sliding_window_view 做最小滤波；缺失采样替换为 +inf 后取 min
    s0 = max(0, t0 - window + 1)
    sub = bw[s0:]
    padded = np.concatenate([np.full(window - 1, np.nan), sub])
    view = np.lib.stride_tricks.sliding_window_view(padded, window)  # 行 i 对应秒 s0+i
    rows = view[t0 - s0: T - s0]
    valid = ~np.isnan(rows)
    count = valid.sum(axis=1)
    mins = np.where(valid, rows, np.inf).min(axis=1)
    seg_est = np.where(count > 0, mins, np.nan)
    seg_flag = np.where(count > 0, FLAG_OK, FLAG_UNDECIDABLE).astype(object)

    # 时延突增检测（相对前 baseline_span 秒的中位数）
    for j, t in enumerate(range(t0, T)):
        if count[j] == 0:
            continue
        rt = rtt[t]
        if np.isnan(rt):
            continue
        base = rtt[max(0, t - baseline_span): t]
        base = base[~np.isnan(base)]
        if base.size and rt > spike_factor * float(np.median(base)):
            seg_est[j] *= 0.5
            seg_flag[j] = FLAG_SPIKE

    est[t0:] = seg_est
    flag[t0:] = seg_flag
    return est, flag, win_lo, win_hi


def estimate_all(
    samples: dict,
    window: int,
    spike_factor: float = 2.0,
    baseline_span: int = 30,
) -> dict[str, dict]:
    """对全部链路做带宽估计，输出逐秒估计值与所用窗口区间。"""
    out = {}
    for lid, sample in samples.items():
        est, flag, lo, hi = estimate_link(
            sample.bw, sample.rtt, window, spike_factor, baseline_span
        )
        out[lid] = {"est": est, "flag": flag, "win_lo": lo, "win_hi": hi}
    return out
