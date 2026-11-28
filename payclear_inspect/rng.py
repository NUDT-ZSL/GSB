"""固定种子的确定性伪随机数生成器。

不依赖 ``random`` 模块（其实现可能随 Python 版本调整），直接实现
SplitMix64（Steele, Lea, Flood 2014），保证任何环境、任何版本下
同一 64 位种子产生完全一致的字节流与整数序列。
"""

_MASK64 = (1 << 64) - 1


class DeterministicRNG:
    """基于 SplitMix64 的确定性随机源。"""

    def __init__(self, seed):
        if not isinstance(seed, int):
            raise TypeError("seed 必须是 int")
        self._state = seed & _MASK64

    def next_u64(self):
        """返回下一个 64 位无符号整数。"""
        self._state = (self._state + 0x9E3779B97F4A7C15) & _MASK64
        value = self._state
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & _MASK64
        return value ^ (value >> 31)

    def randrange(self, start, stop):
        """返回区间 ``[start, stop)`` 内的确定性整数。"""
        if stop <= start:
            raise ValueError("需要满足 start < stop")
        span = stop - start
        return start + (self.next_u64() % span)

    def bytes(self, length):
        """生成指定长度的确定性字节串。"""
        chunks = []
        remaining = length
        while remaining > 0:
            word = self.next_u64().to_bytes(8, "little")
            chunks.append(word[: min(8, remaining)])
            remaining -= len(chunks[-1])
        return b"".join(chunks)

    def child(self, tag):
        """派生子随机源：不同 tag、不同父状态得到相互独立且可复现的流。"""
        tag_mix = DeterministicRNG._mix64(
            sum((index + 1) * byte for index, byte in enumerate(tag.encode("utf-8")))
        )
        return DeterministicRNG(self.next_u64() ^ tag_mix)

    @staticmethod
    def _mix64(value):
        value = (value + 0x9E3779B97F4A7C15) & _MASK64
        value = ((value ^ (value >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
        value = ((value ^ (value >> 27)) * 0x94D049BB133111EB) & _MASK64
        return value ^ (value >> 31)
