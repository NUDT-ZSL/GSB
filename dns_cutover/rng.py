"""固定种子随机源与确定性选择工具。

不依赖 random 模块的全局状态：使用 64 位 LCG，并对关键选择（协议、
后端、时长、缓存时刻等）分层派生流，保证同一种子与参数组合逐字段一致。
"""

from __future__ import annotations

from typing import Iterable, Sequence


class FixedRNG:
    """固定种子的伪随机数生成器（LCG, Numerical Recipes 常数）。"""

    _MOD = 1 << 64
    _MUL = 6364136223846793005
    _INC = 1442695040888963407

    def __init__(self, seed: int, stream: str = "root"):
        self.seed = int(seed) & 0xFFFFFFFFFFFFFFFF
        # 用流名称派生独立的初始状态，避免不同实体共用同一序列。
        state = (self.seed ^ (fnv1a_64(str(stream)) + 0x9E3779B97F4A7C15)) & (self._MOD - 1)
        self._state = state or 0xDEADBEEFCAFEBABE

    def next_u64(self) -> int:
        self._state = (self._MUL * self._state + self._INC) & (self._MOD - 1)
        return self._state

    def randint(self, low: int, high: int) -> int:
        """返回闭区间 [low, high] 内的整数。"""
        if high < low:
            raise ValueError("randint 的上界不得小于下界")
        span = high - low + 1
        return low + (self.next_u64() % span)

    def choice(self, items: Sequence):
        return items[self.next_u64() % len(items)]

    def weighted_choice(self, items: Sequence, weights: Iterable[int]):
        weights = [int(w) for w in weights]
        if len(weights) != len(items) or not weights or any(w < 0 for w in weights) or sum(weights) == 0:
            raise ValueError("权重列表与候选项长度不一致或权重无效")
        total = sum(weights)
        point = self.next_u64() % total
        cumulative = 0
        for item, weight in zip(items, weights):
            cumulative += weight
            if point < cumulative:
                return item
        return items[-1]


def fnv1a_64(text: str) -> int:
    """64 位 FNV-1a 哈希，用于连接标识、确定性键等。"""
    value = 0xCBF29CE484222325
    for byte in text.encode("utf-8"):
        value ^= byte
        value = (value * 0x100000001B3) & 0xFFFFFFFFFFFFFFFF
    return value


def stable_key(text: str, modulus: int) -> int:
    return fnv1a_64(text) % max(1, modulus)
