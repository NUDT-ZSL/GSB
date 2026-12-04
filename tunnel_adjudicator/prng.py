"""确定性伪随机源。

使用 SplitMix64 作为核心置换，再叠加 LCG 驱动逐请求的随机调用，
保证同一整数种子在任何机器、任何 Python 版本上产生完全相同的序列。
仅使用 Python 整数运算，不依赖 ``random`` 模块（其跨版本实现不保证稳定）。
"""

import math

MASK64 = (1 << 64) - 1


class DeterministicRng:
    """可复算的 64 位伪随机数生成器。"""

    def __init__(self, seed: int):
        self._state = int(seed) & MASK64

    @staticmethod
    def splitmix64(x: int) -> int:
        """SplitMix64 单步置换，返回 ``(新状态, 64 位随机值)``。"""
        x = (x + 0x9E3779B97F4A7C15) & MASK64
        z = x
        z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & MASK64
        z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & MASK64
        z = z ^ (z >> 31)
        return x, z

    def next_u64(self) -> int:
        self._state, value = self.splitmix64(self._state)
        return value

    def next_unit(self) -> float:
        """返回 [0, 1) 上的双精度浮点，分母固定为 2^53 以保证可复算。"""
        return (self.next_u64() >> 11) / float(1 << 53)

    def rand_int(self, low: int, high: int) -> int:
        """返回闭区间 ``[low, high]`` 内的整数。"""
        if high < low:
            raise ValueError("rand_int 上界小于下界")
        span = high - low + 1
        return low + (self.next_u64() % span)

    def choice(self, items):
        return items[self.next_u64() % len(items)]

    def weighted_choice(self, items, weights):
        total = sum(weights)
        point = self.next_unit() * total
        cumulative = 0.0
        for item, weight in zip(items, weights):
            cumulative += weight
            if point < cumulative:
                return item
        return items[-1]

    def jitter(self, half_width: int) -> int:
        """返回 ``[-half_width, half_width]`` 闭区间内的整数抖动。"""
        if half_width <= 0:
            return 0
        return self.rand_int(-half_width, half_width)

    def exponential_ms(self, mean_ms: int) -> int:
        """均值为 ``mean_ms`` 的指数分布取整毫秒，截断到 [1, 10*mean]。"""
        unit = self.next_unit()
        safe = min(max(unit, 1e-12), 0.999999999999)
        raw = -mean_ms * math.log(1.0 - safe)
        return max(1, min(int(raw), max(1, mean_ms * 10)))
