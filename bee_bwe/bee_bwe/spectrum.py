"""频谱与频带能量的确定性计算。

能量口径统一为**帧内均方功率** ``P_band = Σ w_k |S[k]|² / N²``，
其中 ``S = rfft(windowed_frame, n=N)``，权重 ``w_k`` 按 Parseval
给直流/奈奎斯特 bin 取 1、其余取 2。这样 8kHz/16kHz 两种网格在
相同物理时长下可以直接比较低频带守恒。
"""

from __future__ import annotations

import numpy as np


def rfft_spectrum(frame: np.ndarray, window: np.ndarray) -> np.ndarray:
    """对已分帧样本加窗并做 rfft，返回复谱系数（长度 N//2+1）。"""
    return np.fft.rfft(frame * window)


def bin_frequencies_hz(n_fft: int, sample_rate: int) -> np.ndarray:
    return np.fft.rfftfreq(n_fft, d=1.0 / sample_rate)


def band_mean_square(spectrum: np.ndarray, n_fft: int, k_lo: int, k_hi: int) -> float:
    """选定 bin 区间的帧内均方功率（Parseval 加权）。"""
    k_lo = max(0, int(k_lo))
    k_hi = min(int(k_hi), spectrum.shape[0] - 1)
    if k_hi < k_lo:
        return 0.0
    idx = np.arange(k_lo, k_hi + 1, dtype=np.int64)
    weights = np.full(idx.shape, 2.0, dtype=np.float64)
    weights[idx == 0] = 1.0
    if n_fft % 2 == 0 and k_hi == n_fft // 2:
        weights[idx == n_fft // 2] = 1.0
    coeff_energy = float(np.sum(weights * np.abs(spectrum[idx]) ** 2))
    return coeff_energy / (float(n_fft) ** 2)


def spectral_centroid_hz(spectrum: np.ndarray, tick_hz: int, k_lo: int = 1, k_hi: int | None = None) -> float:
    mag = np.abs(spectrum)
    if k_hi is None:
        k_hi = spectrum.shape[0] - 1
    idx = np.arange(k_lo, k_hi + 1)
    total = float(mag[idx].sum())
    if total <= 0.0:
        return 0.0
    return float(np.sum(idx * tick_hz * mag[idx]) / total)


def log_magnitude_db(spectrum: np.ndarray, floor: float = 1e-12) -> np.ndarray:
    return 20.0 * np.log10(np.abs(spectrum) + floor)


def moving_average_edge(values: np.ndarray, window_bins: int) -> np.ndarray:
    """边缘按 edge 延拓的滑动平均（确定性，不引入零填充凹陷）。"""
    w = max(1, int(window_bins))
    if w == 1:
        return values.astype(np.float64, copy=True)
    half = w // 2
    padded = np.pad(values.astype(np.float64), (half, half), mode="edge")
    kernel = np.ones(w, dtype=np.float64) / w
    return np.convolve(padded, kernel, mode="valid")[: values.shape[0]]
