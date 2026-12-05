"""逐段接合增益最小二乘求解与峰值限制。"""
from __future__ import annotations

import numpy as np


def window_starts(length: int, win: int, hop: int) -> list[int]:
    """滑动窗起点；若末尾未覆盖则补一个锚定结尾的窗。"""
    win = int(win)
    hop = int(hop)
    if length <= win:
        return [0]
    starts = list(range(0, length - win + 1, hop))
    last = length - win
    if not starts or starts[-1] != last:
        starts.append(last)
    return sorted(set(starts))


def short_time_rms(x: np.ndarray, win: int, hop: int | None = None) -> np.ndarray:
    hop = int(hop or win // 2)
    win = int(win)
    if len(x) < win:
        return np.array([float(np.sqrt(np.mean(x * x) + 1e-12))])
    values = []
    for start in window_starts(len(x), win, hop):
        segment = x[start : start + win]
        values.append(float(np.sqrt(np.mean(segment * segment) + 1e-12)))
    return np.asarray(values, dtype=np.float64)


def solve_section_gain(
    stem: np.ndarray,
    target_level_dbfs: float,
    peak_ceiling: float = 0.97,
    window_samples: int = 2048,
    hop_samples: int = 1024,
) -> dict:
    """求解逐段接合增益并施加峰值限制。

    以滑动短时窗 RMS 的均值作为段落短时电平观测 ``L = mean_w rms_w``，
    电平匹配增益 ``g_level = T / L``（``T`` 为目标线性 RMS），使接合后
    各段平均短时电平等于循环目标；在峰值约束下取
    ``g = min(g_level, ceiling / peak)``（带峰值约束的最近可行增益，
    等价于受 ``g*peak <= ceiling`` 约束的电平匹配解）。
    峰值限制生效次数按“施加电平匹配增益后峰值超过天花板的短时窗数”统计。
    响度偏差按处理后平均短时 RMS 对目标的 dB 偏差给出。
    """
    stem = np.asarray(stem, dtype=np.float64)
    rms = short_time_rms(stem, window_samples, hop_samples)
    target_linear = 10.0 ** (float(target_level_dbfs) / 20.0)
    mean_rms = float(np.mean(rms))
    g_level = float(target_linear / max(mean_rms, 1e-12))

    y_level = stem * g_level
    peak_unconstrained = float(np.max(np.abs(y_level))) if len(y_level) else 0.0

    window_peak_exceed = 0
    for start in window_starts(len(y_level), window_samples, hop_samples):
        if float(np.max(np.abs(y_level[start : start + window_samples]))) > peak_ceiling:
            window_peak_exceed += 1

    limiter_engaged = bool(peak_unconstrained > peak_ceiling)
    if limiter_engaged:
        gain = g_level * (peak_ceiling / peak_unconstrained)
    else:
        gain = g_level

    y_final = stem * gain
    peak_final = float(np.max(np.abs(y_final))) if len(y_final) else 0.0
    rms_final = rms * gain
    measured_mean_rms = float(np.mean(rms_final))
    measured_level_db = float(20.0 * np.log10(measured_mean_rms + 1e-12))
    deviation_db = measured_level_db - float(target_level_dbfs)

    return {
        "gain": float(gain),
        "gain_unconstrained": float(g_level),
        "target_level_dbfs": float(target_level_dbfs),
        "measured_level_dbfs": measured_level_db,
        "mean_window_rms": mean_rms,
        "mean_window_level_dbfs": float(20.0 * np.log10(mean_rms + 1e-12)),
        "loudness_deviation_db": float(deviation_db),
        "peak_unconstrained": peak_unconstrained,
        "peak_final": peak_final,
        "peak_ceiling": float(peak_ceiling),
        "limiter_engaged": limiter_engaged,
        "limiter_activation_count": int(window_peak_exceed if limiter_engaged else 0),
        "n_level_windows": int(len(rms)),
    }
