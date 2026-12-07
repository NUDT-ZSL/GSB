"""基-2 迭代 FFT 与朴素解析 DFT 参考实现。

`radix2_fft` 为按时间抽取（DIT）的基-2 FFT：先做位逆序置换，再逐级蝶形。
输入长度必须是 2 的整数幂。`direct_dft` 是 O(N^2) 的解析 DFT 参考，
仅用于验收时与 FFT 结果逐频点对照（N 较小）。
"""

from __future__ import annotations

import numpy as np


def next_pow2(length: int) -> int:
    """返回不小于 length 的最小 2 的整数幂。"""
    length = int(length)
    if length <= 1:
        return 1
    return 1 << (length - 1).bit_length()


def is_pow2(length: int) -> bool:
    length = int(length)
    return length > 0 and (length & (length - 1)) == 0


def radix2_fft(signal: np.ndarray) -> np.ndarray:
    """基-2 DIT FFT（正变换，核为 exp(-2πi kn/N)）。"""
    data = np.asarray(signal, dtype=np.complex128)
    n = data.shape[-1]
    if not is_pow2(n):
        raise ValueError(f"基2 FFT 要求长度为 2 的整数幂，实际为 {n}")

    result = data.copy()

    # 位逆序置换（经典交换写法，总复杂度 O(N log N)）
    j = 0
    for i in range(1, n):
        bit = n >> 1
        while j & bit:
            j ^= bit
            bit >>= 1
        j ^= bit
        if i < j:
            result[i], result[j] = result[j].copy(), result[i].copy()

    # 逐级蝶形，向量化处理每一级的所有蝶形
    stage_length = 2
    while stage_length <= n:
        half = stage_length >> 1
        k = np.arange(half, dtype=np.float64)
        twiddle = np.exp(-2.0j * np.pi * k / stage_length)
        grouped = result.reshape(-1, stage_length)
        upper = grouped[:, :half]
        lower = grouped[:, half:] * twiddle[None, :]
        butterfly = np.empty_like(grouped)
        butterfly[:, :half] = upper + lower
        butterfly[:, half:] = upper - lower
        result = butterfly.reshape(-1)
        stage_length <<= 1

    return result


def direct_dft(signal: np.ndarray) -> np.ndarray:
    """朴素解析 DFT：X[k] = Σ_n x[n] exp(-2πi kn/N)，作为验收参考实现。"""
    data = np.asarray(signal, dtype=np.complex128)
    n = data.shape[-1]
    k_index = np.arange(n, dtype=np.float64)[:, None]
    n_index = np.arange(n, dtype=np.float64)[None, :]
    dft_matrix = np.exp(-2.0j * np.pi * k_index * n_index / n)
    return dft_matrix @ data


def fft_vs_dft_error(signal: np.ndarray) -> dict[str, float]:
    """比较基2 FFT 与解析 DFT 的最大绝对/相对误差。"""
    fft_result = radix2_fft(signal)
    ref_result = direct_dft(signal)
    abs_err = float(np.max(np.abs(fft_result - ref_result)))
    scale = float(np.max(np.abs(ref_result))) + 1e-300
    return {
        "dft_max_abs_err": abs_err,
        "dft_max_rel_err": abs_err / scale,
        "dft_ref_max_magnitude": scale,
    }
