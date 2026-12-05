from __future__ import annotations

import numpy as np

MASK64 = np.uint64(0xFFFFFFFFFFFFFFFF)
GOLDEN = np.uint64(0x9E3779B97F4A7C15)
MIX_A = np.uint64(0xBF58476D1CE4E5B9)
MIX_B = np.uint64(0x94D049BB133111EB)


def hash_u64_stream(seed: int, count: int) -> np.ndarray:
    """对 ``seed + i`` 做 SplitMix64 风格哈希，向量化返回 uint64 流。

    计数式哈希使任意长度的随机序列都可复算，且不依赖 NumPy 随机数版本。
    """
    index = np.arange(count, dtype=np.uint64)
    z = np.uint64(seed) + index * GOLDEN
    z = (z ^ (z >> np.uint64(30))) * MIX_A
    z = (z ^ (z >> np.uint64(27))) * MIX_B
    z = z ^ (z >> np.uint64(31))
    return z


def deterministic_integer_noise(seed: int, count: int, amplitude: int) -> np.ndarray:
    """返回 ``[-amplitude, amplitude]`` 的确定性 int16 噪声数组。"""
    values = hash_u64_stream(seed, count) % np.uint64(2 * amplitude + 1)
    return (values.astype(np.int64) - amplitude).astype(np.int16)
