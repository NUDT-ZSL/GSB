"""分帧与恒Q变换（CQT）。

帧边界与采样区间的关系显式记录；超出录音末尾的不完整帧按零填充
处理并标记 complete=False。
"""

from __future__ import annotations

import numpy as np


def frame_region(samples: np.ndarray, frame_length: int, hop_size: int,
                 region_offset: int = 0):
    """把采样区间切分为帧。

    返回 (spectra 输入帧列表, 帧元数据列表)。帧元数据:
    index, start_sample, end_sample(均为绝对采样序号), complete。
    """
    n = len(samples)
    frames = []
    metas = []
    idx = 0
    start = 0
    while start < n or (idx == 0 and n == 0):
        end = start + frame_length
        complete = end <= n
        frame = np.zeros(frame_length, dtype=np.float64)
        valid = max(0, min(end, n) - start)
        if valid > 0:
            frame[:valid] = samples[start:start + valid]
        frames.append(frame)
        metas.append({
            "index": idx,
            "start_sample": region_offset + start,
            "end_sample": region_offset + min(end, n),
            "complete": bool(complete),
        })
        idx += 1
        start += hop_size
        if n == 0:
            break
    return frames, metas


class ConstantQTransform:
    """朴素恒Q变换：每个对数频点使用与其频率成比例的窗长。""" 

    def __init__(self, sample_rate: int, fmin: float, bins_per_octave: int,
                 n_bins: int, frame_length: int):
        self.sample_rate = sample_rate
        self.fmin = float(fmin)
        self.bins_per_octave = int(bins_per_octave)
        self.n_bins = int(n_bins)
        self.frame_length = int(frame_length)
        self.freqs = self.fmin * 2.0 ** (np.arange(self.n_bins) / self.bins_per_octave)
        q_factor = 1.0 / (2.0 ** (1.0 / self.bins_per_octave) - 1.0)
        win_lengths = np.ceil(q_factor * sample_rate / self.freqs).astype(int)
        # 最低频点的窗长可能超过帧长，截断到帧长（Q 值略降，行为确定）。
        self.win_lengths = np.minimum(self.frame_length, np.maximum(8, win_lengths))
        self._kernels = []
        for k in range(self.n_bins):
            n_k = int(self.win_lengths[k])
            n = np.arange(n_k)
            window = np.hanning(n_k)
            kernel = window * np.exp(-2j * np.pi * self.freqs[k] * n / sample_rate)
            kernel /= max(1.0, window.sum())
            self._kernels.append(kernel)

    def transform(self, frame: np.ndarray) -> np.ndarray:
        """返回每个对数频点的能量（幅度谱）。"""
        out = np.empty(self.n_bins, dtype=np.float64)
        for k, kernel in enumerate(self._kernels):
            n_k = kernel.shape[0]
            out[k] = abs(np.dot(frame[:n_k], kernel))
        return out

    def bin_position(self, freq: float) -> float:
        """频率 -> 连续对数频点位置（可为小数，供插值）。"""
        return np.log2(freq / self.fmin) * self.bins_per_octave
