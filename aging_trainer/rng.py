"""固定整数种子随机数与稳定指纹。

SplitMix64 只依赖 64 位整数运算，不绑定 NumPy/Python 版本，
因此同一种子在任何环境下的序列完全一致，语料可独立复算。
"""

from __future__ import annotations

import numpy as np

_MASK64 = (1 << 64) - 1
_GOLDEN = 0x9E3779B97F4A7C15
_FP_SEED = 0xD1B54A32D192ED03


class SplitMix64:
    """可逐整数复算的确定性随机数发生器。"""

    def __init__(self, seed: int):
        self.state = int(seed) & _MASK64

    def next_u64(self) -> int:
        self.state = (self.state + _GOLDEN) & _MASK64
        z = self.state
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
        return z ^ (z >> 31)

    def randint(self, low: int, high: int) -> int:
        """返回 [low, high) 内的整数。"""
        span = int(high) - int(low)
        if span <= 0:
            raise ValueError("randint 需要 high > low")
        return int(low) + self.next_u64() % span

    def uniform01(self) -> float:
        """返回 [0, 1) 的双精度浮点数。"""
        return (self.next_u64() >> 11) / float(1 << 53)

    def uniform(self, low: float, high: float) -> float:
        return low + (high - low) * self.uniform01()

    def gaussian(self, mu: float = 0.0, sigma: float = 1.0) -> float:
        """Box-Muller 标准正态抽样。"""
        import math

        u1 = max(self.uniform01(), 1e-15)
        u2 = self.uniform01()
        mag = math.sqrt(-2.0 * math.log(u1))
        return mu + sigma * mag * math.cos(2.0 * math.pi * u2)

    def gaussian_fill(
        self, shape, mu: float = 0.0, sigma: float = 1.0
    ) -> np.ndarray:
        """与连续调用 gaussian 完全同序列的向量化版本。

        内部仍逐个推进 SplitMix64 状态（保证整数序列不变），
        但把 Box-Muller 与缩放向量化，显著降低大语料的 Python 开销。
        """
        n = int(np.prod(shape))
        u1 = np.empty(n, dtype=np.float64)
        u2 = np.empty(n, dtype=np.float64)
        for i in range(n):
            u1[i] = self.uniform01()
            u2[i] = self.uniform01()
        np.maximum(u1, 1e-15, out=u1)
        mag = np.sqrt(-2.0 * np.log(u1))
        out = mu + sigma * mag * np.cos(2.0 * np.pi * u2)
        return out.reshape(shape).astype(np.float64)

    def permutation(self, n: int) -> np.ndarray:
        """Fisher-Yates 洗牌，返回 int64 排列数组。"""
        order = list(range(int(n)))
        for i in range(n - 1, 0, -1):
            j = self.next_u64() % (i + 1)
            order[i], order[j] = order[j], order[i]
        return np.asarray(order, dtype=np.int64)


def _mix_chunk(state: int, chunk: int) -> int:
    state = (state + _GOLDEN) & _MASK64
    z = (chunk ^ state) & _MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return (z ^ (z >> 31)) & _MASK64


def stable_fingerprint(obj, seed: int = _FP_SEED) -> int:
    """对数组或标量计算与库版本无关的 64 位稳定指纹。

    NumPy 数组按小端字节流分 8 字节块混入，并混入形状与长度，
    同一数据在不同 NumPy 版本下得到同一整数。
    """
    state = int(seed) & _MASK64
    if isinstance(obj, np.ndarray):
        arr = np.ascontiguousarray(obj)
        raw = arr.view(np.uint8).tobytes()
        state = _mix_chunk(state, len(raw))
        for dim in arr.shape:
            state = _mix_chunk(state, int(dim))
    elif isinstance(obj, (bytes, bytearray)):
        raw = bytes(obj)
        state = _mix_chunk(state, len(raw))
    else:
        raw = repr(obj).encode("utf-8")
        state = _mix_chunk(state, len(raw))

    cursor = 0
    while cursor + 8 <= len(raw):
        chunk = int.from_bytes(raw[cursor:cursor + 8], "little")
        state = _mix_chunk(state, chunk)
        cursor += 8
    if cursor < len(raw):
        tail = raw[cursor:] + b"\x00" * (8 - len(raw) + cursor)
        state = _mix_chunk(state, int.from_bytes(tail, "little"))
    return _mix_chunk(state, 0xFFFFFFFFFFFFFFFF)
