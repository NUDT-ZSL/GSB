"""按查表位数构造 sin 查表（含多项式修正所需的网格 cos 伴随系数）。"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .constants import SMALL_ANGLE_HALF


@dataclass
class SinLookupTable:
    """[-PI/4, PI/4] 上等距 sin 查表。

    bits 位查表 => 2**bits 个区间、2**bits + 1 个网格节点。
    sin_table 为主查表值；cos_table 是网格节点导数，用于 Taylor
    多项式修正系数（等价于在建表时固化修正系数）。
    """

    bits: int
    r_min: float
    r_max: float
    n_cells: int
    step: float
    grid: np.ndarray
    sin_table: np.ndarray
    cos_table: np.ndarray

    @property
    def size(self) -> int:
        return int(self.grid.shape[0])

    @property
    def table_build_steps(self) -> int:
        """建表计算步数：每个网格节点求一次 sin 与一次 cos。"""
        return 2 * self.size

    def locate(self, r: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """最近网格节点定位，返回 (查表下标, 网格节点, 带符号偏移 delta)。

        下标范围 [0, n_cells]（表共 n_cells+1 个节点）；
        delta = r - grid[index] ∈ [-step/2, step/2]，
        使三阶 Taylor 修正的截断误差按 (step/2)^4 量级控制。
        边界外的微小溢出由归约噪声造成，裁剪到端点节点后修正仍可处理。
        """
        values = np.asarray(r, dtype=np.float64)
        position = (values - self.r_min) / self.step
        index = np.rint(position).astype(np.int64)
        index = np.clip(index, 0, self.n_cells)
        grid_node = self.grid[index]
        delta = values - grid_node
        return index, grid_node, delta


def build_sin_table(bits: int) -> SinLookupTable:
    """构造指定查表位数的 sin 查表。"""
    if bits < 1 or bits > 24:
        raise ValueError(f"查表位数应在 1..24 之间，收到 {bits}")
    n_cells = 1 << bits
    r_min = -float(SMALL_ANGLE_HALF)
    r_max = float(SMALL_ANGLE_HALF)
    step = (r_max - r_min) / n_cells
    grid = r_min + np.arange(n_cells + 1, dtype=np.float64) * np.float64(step)
    sin_table = np.sin(grid).astype(np.float64)
    cos_table = np.cos(grid).astype(np.float64)
    return SinLookupTable(
        bits=bits,
        r_min=r_min,
        r_max=r_max,
        n_cells=n_cells,
        step=float(step),
        grid=grid,
        sin_table=sin_table,
        cos_table=cos_table,
    )
