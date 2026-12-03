"""固定种子随机数工具：保证同一 seed 与参数下结果逐字节一致。"""

import numpy as np


def build_rng(seed, *salt):
    """由基础种子与若干整型盐值派生独立的 numpy 随机流。

    所有派生均为纯整数运算，不依赖随机消费顺序之外的隐式状态，
    因此同一入参在任何机器上都会得到相同的 Generator。
    """
    state = int(seed) & 0xFFFFFFFFFFFFFFFF
    for value in salt:
        value = int(value)
        state ^= (value + 0x9E3779B97F4A7C15) & 0xFFFFFFFFFFFFFFFF
        state = ((state * 0xBF58476D1CE4E5B9) + state) & 0xFFFFFFFFFFFFFFFF
        state ^= state >> 31
    return np.random.default_rng(state)


def deterministic_int(seed, *salt, low=0, high=1_000_000_000):
    """不改变外部随机流的确定性整数抽样。"""
    return int(build_rng(seed, *salt).integers(low, high))
