"""分层确定性随机数：同一 master_seed 下逐片晶圆、逐个用途可复现。

每个用途使用独立的派生种子与独立 numpy 随机流，避免不同随机量之间
的顺序耦合，保证重复执行逐条复现。
"""
from __future__ import annotations

import numpy as np


def derive_seed(master_seed: int, *parts: object) -> int:
    """从主种子与任意层级标识稳定派生 32 位种子。"""
    digest = f"{int(master_seed)}|" + "|".join(str(part) for part in parts)
    # FNV-1a 32 位哈希，跨平台/跨 NumPy 版本稳定。
    h = 0x811C9DC5
    for byte in digest.encode("utf-8"):
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def stream(master_seed: int, *parts: object) -> np.random.Generator:
    return np.random.default_rng(derive_seed(master_seed, *parts))
