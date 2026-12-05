"""升余弦互补交叉淡化窗。"""
from __future__ import annotations

import numpy as np


def raised_cosine_crossfade(length: int) -> tuple[np.ndarray, np.ndarray]:
    """返回互补升余弦权重 ``(w_out, w_in)``。

    ``w_out[k] = cos^2(pi k / (2(F-1)))`` 从 1 单调降到 0（ outgoing 段）；
    ``w_in[k]  = sin^2(pi k / (2(F-1)))`` 从 0 单调升到 1（ incoming 段）。
    逐采样满足 ``w_out[k] + w_in[k] = 1``（浮点误差约 1e-16）。
    """
    length = int(length)
    if length < 2:
        raise ValueError("淡化窗长度至少为 2")
    k = np.arange(length, dtype=np.float64)
    denom = 2.0 * (length - 1)
    w_out = np.cos(np.pi * k / denom) ** 2
    w_in = np.sin(np.pi * k / denom) ** 2
    return w_out, w_in


def fade_length_samples(fade_ratio: float, beat_samples: int, min_len: int = 64) -> int:
    """窗长 = 指定比例 × 接合段统一拍长（采样）。"""
    return max(min_len, int(round(float(fade_ratio) * int(beat_samples))))
