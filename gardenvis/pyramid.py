"""遮挡体深度金字塔。

基础层 ``level 0`` 是逐像素最近遮挡体深度 ``D0``（空像素为 ``inf``）。
上采样层按 2×2 块取 **max**：``P[l+1][i,j] = max D``（块内最近深度的最大值）。

该聚合是层级遮挡判定的保守依据：若球的最近点深度 ``d-r`` 大于某粗层块的
``max D``，则该块内每个基础像素的最近遮挡体都位于球的整个包围球之前，
因此“整块被完全遮挡”的粗层结论是可靠的（只会保守地少终止，不会误判）。
块内含空像素（inf）时聚合为 inf，查询会继续下钻到更细层核实。
"""
from __future__ import annotations

import numpy as np

from .rasterize import INF


def downsample_max(depth: np.ndarray) -> np.ndarray:
    h, w = depth.shape
    ph = h + (h & 1)
    pw = w + (w & 1)
    if ph != h or pw != w:
        padded = np.full((ph, pw), INF, dtype=np.float64)
        padded[:h, :w] = depth
        depth = padded
    blocks = depth.reshape(h // 2 + (h & 1), 2, w // 2 + (w & 1), 2)
    return blocks.max(axis=(1, 3))


class DepthPyramid:
    def __init__(self, base_depth: np.ndarray, max_levels: int | None = None):
        self.base = np.asarray(base_depth, dtype=np.float64)
        self.width0 = self.base.shape[1]
        self.height0 = self.base.shape[0]
        self.levels: list[np.ndarray] = [self.base]
        cur = self.base
        while min(cur.shape) >= 2:
            if max_levels is not None and len(self.levels) >= max_levels:
                break
            cur = downsample_max(cur)
            self.levels.append(cur)

    @property
    def n_levels(self) -> int:
        return len(self.levels)

    def level_shape(self, level: int) -> tuple[int, int]:
        arr = self.levels[level]
        return int(arr.shape[1]), int(arr.shape[0])

    def tile_scale(self, level: int) -> int:
        return 2 ** level
