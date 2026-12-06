"""整数化 MDCT 变换、整数量化与重叠相加合成。

约定（已在原型中验证任意长度完美重建，无量化误差 ~1e-9）：
- H = MDCT 系数数 = 跳长，窗长 2H，正弦窗 w[n]=sin(pi(n+0.5)/(2H))；
- 分析：C[k,j] = round( sqrt(2/H) * sum_n w[n] x_frame[n] B[n,j] )，
  其中 B[n,j] = cos( pi/H (n+(H+1)/2)(j+1/2) )；输出为 int64 整数系数；
- 合成：y[n] = w[n] * sqrt(2/H) * sum_j Cq[k,j] B[n,j]，帧间 50% 重叠相加；
- 填充：x 前补 H 零、缓冲长度 (K+1)H，K=ceil(n/H)+1，保证右边界配对帧存在。

该缩放使系数量化步长 q 与重建时域 LSB 噪声近似满足 RMSE ≈ q/sqrt(12)。
"""
from __future__ import annotations

from functools import lru_cache
from typing import Tuple

import numpy as np

from . import config as C


@lru_cache(maxsize=4)
def mdct_tables(H: int = C.MDCT_BINS) -> Tuple[np.ndarray, np.ndarray, float]:
    n_win = 2 * H
    n_idx = np.arange(n_win)[:, None]
    k_idx = np.arange(H)[None, :]
    basis = np.cos(np.pi / H * (n_idx + (H + 1) / 2.0) * (k_idx + 0.5))
    window = np.sin(np.pi * (np.arange(n_win) + 0.5) / (2.0 * H))
    scale = np.sqrt(2.0 / H)
    return basis, window, scale


def frame_count(n_samples: int, H: int = C.MDCT_BINS) -> Tuple[int, int]:
    """返回 (帧数 K, 填充缓冲长度 Lb)。"""
    k_frames = int(np.ceil(n_samples / H)) + 1
    buf_len = (k_frames + 1) * H
    return k_frames, buf_len


def analysis_mdct(x_i16: np.ndarray, H: int = C.MDCT_BINS) -> np.ndarray:
    """int16 PCM -> 整数 MDCT 系数矩阵 C，shape (K, H)，dtype int64。"""
    basis, window, scale = mdct_tables(H)
    n = int(x_i16.size)
    k_frames, buf_len = frame_count(n, H)
    buf = np.zeros(buf_len, dtype=np.float64)
    buf[H:H + n] = x_i16.astype(np.float64)
    coeffs = np.empty((k_frames, H), dtype=np.int64)
    for k in range(k_frames):
        frame = buf[k * H:k * H + 2 * H] * window
        raw = scale * (frame @ basis)
        coeffs[k] = np.round(raw).astype(np.int64)
    return coeffs


def synthesis_mdct(coeffs: np.ndarray, n_samples: int,
                   H: int = C.MDCT_BINS) -> np.ndarray:
    """MDCT 系数（整数或浮点）-> int16 PCM（长度 n_samples）。"""
    basis, window, scale = mdct_tables(H)
    coeffs_f = coeffs.astype(np.float64)
    k_frames = coeffs_f.shape[0]
    _, buf_len = frame_count(n_samples, H)
    out = np.zeros(buf_len, dtype=np.float64)
    for k in range(k_frames):
        reconstructed = scale * (coeffs_f[k] @ basis.T) * window
        out[k * H:k * H + 2 * H] += reconstructed
    rec = out[H:H + n_samples]
    return np.clip(np.round(rec), C.INT16_MIN, C.INT16_MAX).astype("<i2")


def perfect_reconstruction_error(n_samples: int = C.SEGMENT_N_SAMPLES,
                                  seed: int = 0) -> float:
    """无量化往返最大绝对误差（验收/自测用）。"""
    rng = np.random.default_rng(seed)
    x = np.clip(np.round(rng.standard_normal(n_samples) * 20000),
                C.INT16_MIN, C.INT16_MAX).astype("<i2")
    c = analysis_mdct(x)
    # 直接用整数系数合成（相当于仅引入 round 误差）
    rec = synthesis_mdct(c, n_samples)
    return float(np.max(np.abs(rec.astype(np.int64) - x.astype(np.int64))))


def quantize_indices(coeffs_int: np.ndarray, q_kj: np.ndarray) -> np.ndarray:
    """整数系数量化：idx = round(C / q)，q_kj shape (K,H) 整数步长。"""
    q = q_kj.astype(np.int64)
    return np.round(coeffs_int.astype(np.float64) / q).astype(np.int64)


def dequantize_indices(indices: np.ndarray, q_kj: np.ndarray) -> np.ndarray:
    return (indices.astype(np.int64) * q_kj.astype(np.int64)).astype(np.int64)


def band_step_map(q_kb: np.ndarray, bin_band: np.ndarray) -> np.ndarray:
    """把 (K, B) 的每帧每带步长展开为 (K, H) 的每系数步长。"""
    k_frames = q_kb.shape[0]
    h_bins = bin_band.size
    q_kj = np.empty((k_frames, h_bins), dtype=np.int64)
    for j in range(h_bins):
        q_kj[:, j] = q_kb[:, bin_band[j]]
    return q_kj


def constant_q_kb(q_b: np.ndarray, k_frames: int, n_bands: int) -> np.ndarray:
    """每带固定步长 -> (K, B)。"""
    return np.repeat(np.asarray(q_b, dtype=np.int64)[None, :], k_frames, axis=0)
