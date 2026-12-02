"""逐帧基频 / 基音周期估计。

FFT 自相关 + 峰点抛物插值, 纯 NumPy 实现且无随机分支, 结果确定。
帧长 100ms、帧移 10ms, 对应 16kHz 采样率; 频率搜索范围 80~400Hz。
"""

from __future__ import annotations

import numpy as np


FRAME_SAMPLES = 1600
HOP_SAMPLES = 160
MIN_LAG = 40      # 16000/400
MAX_LAG = 200     # 16000/80
VOICED_THRESHOLD = 0.45


def _frame_window(frame: np.ndarray) -> np.ndarray:
    if frame.size < 2:
        return frame
    return frame * np.hanning(frame.size)


def estimate_period_frame(frame: np.ndarray) -> tuple[float, float]:
    """估计单帧基音周期 (采样点, 含亚采样精度) 与周期性强度。

    返回 (period_samples, periodicity); 清音返回 (0.0, 强度)。
    """
    n = frame.size
    if n < MIN_LAG + 2:
        return 0.0, 0.0
    windowed = _frame_window(frame.astype(np.float64))
    fft_size = 1
    while fft_size < 2 * n:
        fft_size <<= 1
    spec = np.fft.rfft(windowed, fft_size)
    corr = np.fft.irfft(spec * np.conj(spec), fft_size)[: n]
    zero = corr[0]
    if zero <= 1e-12:
        return 0.0, 0.0
    corr = corr / zero

    lo, hi = min(MIN_LAG, n - 2), min(MAX_LAG, n - 1)
    search = corr[lo:hi + 1]
    peak_off = int(np.argmax(search))
    peak_lag = lo + peak_off
    strength = float(search[peak_off])
    if strength < VOICED_THRESHOLD:
        return 0.0, strength

    # 抛物插值得到亚采样峰点
    if 0 < peak_lag < n - 1:
        ym, y0, yp = corr[peak_lag - 1], corr[peak_lag], corr[peak_lag + 1]
        denom = ym - 2.0 * y0 + yp
        shift = 0.5 * (ym - yp) / denom if abs(denom) > 1e-12 else 0.0
        shift = float(np.clip(shift, -1.0, 1.0))
    else:
        shift = 0.0
    period = float(peak_lag) + shift
    return period, strength


def f0_track(pcm: np.ndarray,
             sample_rate: int,
             frame_samples: int = FRAME_SAMPLES,
             hop_samples: int = HOP_SAMPLES) -> dict:
    """逐帧基频轨迹。

    返回 centers (帧中心采样点)、f0 (Hz, 清音为 0)、periods、strength。
    """
    n = pcm.size
    centers, f0s, periods, strengths = [], [], [], []
    if n >= frame_samples:
        starts = range(0, n - frame_samples + 1, hop_samples)
    else:
        starts = range(0)
    for st in starts:
        frame = pcm[st:st + frame_samples]
        period, strength = estimate_period_frame(frame)
        centers.append(st + frame_samples // 2)
        periods.append(period)
        strengths.append(strength)
        f0s.append(sample_rate / period if period > 0 else 0.0)
    return {
        "centers": np.asarray(centers, dtype=np.int64),
        "f0": np.asarray(f0s, dtype=np.float64),
        "periods": np.asarray(periods, dtype=np.float64),
        "strength": np.asarray(strengths, dtype=np.float64),
    }


def period_at(pcm: np.ndarray,
              position: int,
              fallback: float = 100.0,
              frame_samples: int = 800) -> tuple[float, bool]:
    """在指定位置取局部基音周期; 清音回退到固定周期并标记 unvoiced。"""
    n = pcm.size
    position = int(round(position))
    half = frame_samples // 2
    lo = max(0, position - half)
    hi = min(n, position + half)
    frame = pcm[lo:hi]
    period, strength = estimate_period_frame(frame)
    if period <= 0.0:
        return float(fallback), False
    return float(period), True


def word_pitch_stats(pcm: np.ndarray,
                     sample_rate: int,
                     start: int,
                     end: int) -> dict:
    """词区间内浊音帧基频统计 (中位 f0、帧分布、浊音占比)。"""
    track = f0_track(pcm[max(start, 0):max(end, 0)], sample_rate)
    voiced = track["f0"] > 0
    if not np.any(voiced):
        return {"median_f0": 0.0, "voiced_frames": 0, "all_frames": int(track["f0"].size)}
    f0v = track["f0"][voiced]
    return {
        "median_f0": float(np.median(f0v)),
        "voiced_frames": int(voiced.sum()),
        "all_frames": int(track["f0"].size),
        "p05": float(np.percentile(f0v, 5)),
        "p95": float(np.percentile(f0v, 95)),
    }
