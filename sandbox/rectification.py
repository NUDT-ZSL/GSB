"""分块几何校正与统一网格拼接。

对每个分块由控制点（局部观测 -> 理想全局）最小二乘求解仿射变换，
再用逆变换把分块重采样回其在统一网格中的区块，最后拼接成完整栅格。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .constants import CP_RESIDUAL_TOL, DTYPE_CAT, DTYPE_ELEV
from .geometry import (affine_inverse, point_residuals, resample_bilinear,
                       resample_nearest, solve_affine)


@dataclass
class TileCorrection:
    tile_id: str
    block: tuple[int, int, int, int]
    matrix: np.ndarray
    max_residual: float
    mean_residual: float
    residual_within_tol: bool

    def to_dict(self) -> dict:
        return {
            "tile_id": self.tile_id,
            "block": list(self.block),
            "max_residual": round(self.max_residual, 4),
            "mean_residual": round(self.mean_residual, 4),
            "tolerance": CP_RESIDUAL_TOL,
            "within_tolerance": bool(self.residual_within_tol),
        }


def correct_tile(tile, cp_local_override=None):
    """求解单分块校正变换并把分块重采样到统一网格区块。"""
    cp_local = tile.cp_local if cp_local_override is None else cp_local_override
    matrix = solve_affine(cp_local, tile.cp_ideal)
    residuals = point_residuals(matrix, cp_local, tile.cp_ideal)

    r0, c0, r1, c1 = tile.block
    block_h, block_w = r1 - r0, c1 - c0
    # 求解矩阵把分块局部坐标映射到统一网格全局坐标；直接用其逆变换，
    # 以区块全局坐标 (c0..c1, r0..r1) 采样回分块像素，避免原点换算误差。
    inv_matrix = affine_inverse(matrix)
    cat_block = resample_nearest(
        tile.local_cat, inv_matrix, block_w, block_h, origin=(c0, r0)
    )
    elev_block = resample_bilinear(
        tile.local_elev, inv_matrix, block_w, block_h, origin=(c0, r0)
    )

    correction = TileCorrection(
        tile.tile_id, tile.block, matrix,
        float(residuals.max()), float(residuals.mean()),
        bool(residuals.max() <= CP_RESIDUAL_TOL),
    )
    return cat_block, elev_block, correction


def rectify_all(sample, cp_overrides: dict | None = None):
    """校正并拼接全部分块，返回统一网格栅格、逐块校正记录与拼接缝表。"""
    cp_overrides = cp_overrides or {}
    cat_grid = np.zeros((sample.height, sample.width), dtype=DTYPE_CAT)
    elev_grid = np.zeros((sample.height, sample.width), dtype=DTYPE_ELEV)
    corrections: list[TileCorrection] = []

    for tile in sample.tiles:
        cat_block, elev_block, correction = correct_tile(
            tile, cp_overrides.get(tile.tile_id)
        )
        r0, c0, r1, c1 = tile.block
        cat_grid[r0:r1, c0:c1] = cat_block
        elev_grid[r0:r1, c0:c1] = elev_block
        corrections.append(correction)

    return cat_grid, elev_grid, corrections, build_seam_report(sample)


def build_seam_report(sample) -> dict:
    """统一构造拼接缝表（全量与局部重算共用，保证口径一致）。"""
    seam_rows = sorted({
        seam.position for seam in sample.seams if seam.orientation == "horizontal"
    })
    seam_cols = sorted({
        seam.position for seam in sample.seams if seam.orientation == "vertical"
    })
    return {
        "seam_columns": seam_cols,
        "seam_rows": seam_rows,
        "seams": [
            {
                "seam_index": seam.seam_index,
                "orientation": seam.orientation,
                "position": seam.position,
                "tile_a": seam.tile_a,
                "tile_b": seam.tile_b,
            }
            for seam in sample.seams
        ],
    }


def rectify_partial(sample, cp_overrides: dict | None = None,
                    cache: dict | None = None,
                    rerun_sections: list | None = None):
    """仅重算 ``rerun_sections`` 内的分块，其余分块复用 ``cache``。

    cache 结构：``{tile_id: (cat_block, elev_block, TileCorrection)}``。
    返回值与 :func:`rectify_all` 完全同形，便于逐像素一致性比较。
    """
    cp_overrides = cp_overrides or {}
    cache = cache or {}
    rerun = set(rerun_sections or [])
    cat_grid = np.zeros((sample.height, sample.width), dtype=DTYPE_CAT)
    elev_grid = np.zeros((sample.height, sample.width), dtype=DTYPE_ELEV)
    corrections: list[TileCorrection] = []
    new_cache: dict = {}

    for tile in sample.tiles:
        if tile.tile_id in rerun or tile.tile_id not in cache:
            cat_block, elev_block, correction = correct_tile(
                tile, cp_overrides.get(tile.tile_id)
            )
        else:
            cat_block, elev_block, correction = cache[tile.tile_id]
        new_cache[tile.tile_id] = (cat_block, elev_block, correction)
        r0, c0, r1, c1 = tile.block
        cat_grid[r0:r1, c0:c1] = cat_block
        elev_grid[r0:r1, c0:c1] = elev_block
        corrections.append(correction)

    return cat_grid, elev_grid, corrections, build_seam_report(sample), new_cache
