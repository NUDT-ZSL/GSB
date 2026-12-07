"""固定帧长/帧移分帧加窗与短时能量。"""
from __future__ import annotations

import numpy as np


def make_window(frame_len: int, kind: str = "hann") -> np.ndarray:
    if kind == "hann":
        return np.hanning(frame_len).astype(np.float64)
    if kind == "hamming":
        return np.hamming(frame_len).astype(np.float64)
    if kind in ("rect", "rectangular", "none"):
        return np.ones(frame_len, dtype=np.float64)
    raise ValueError(f"未知窗函数: {kind}")


def frame_starts(n_samples: int, frame_len: int, hop: int) -> np.ndarray:
    """帧起始采样点：最后一帧恰好落在信号内。"""
    return np.arange(0, n_samples - frame_len + 1, hop, dtype=np.int64)


def gather_frames(signal: np.ndarray, starts: np.ndarray, frame_len: int) -> np.ndarray:
    """返回形状 (n_frames, frame_len) 的分帧矩阵（不加窗）。"""
    offsets = np.arange(frame_len, dtype=np.int64)
    index = starts[:, None] + offsets[None, :]
    return signal[index]


def window_energy(frames_windowed: np.ndarray) -> np.ndarray:
    """每帧加窗后短时能量 Σ (x·w)²。"""
    return np.sum(frames_windowed * frames_windowed, axis=1)


def normalized_rms(energy_windowed: np.ndarray, window: np.ndarray) -> np.ndarray:
    """用窗能量和归一化的 RMS 估计，使门限与信号实际 RMS 同量纲。"""
    window_energy_sum = float(np.sum(window * window))
    return np.sqrt(np.maximum(energy_windowed, 0.0) / window_energy_sum)
