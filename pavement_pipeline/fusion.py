from __future__ import annotations

import numpy as np

from .config import PipelineConfig
from .illumination import assemble_valid_mosaic
from .sample import Sample


def _smooth_weights(count: int) -> np.ndarray:
    if count <= 1:
        return np.asarray([0.5], dtype=np.float64)
    alpha = np.linspace(0.0, 1.0, count)
    return alpha * alpha * (3.0 - 2.0 * alpha)


def _sample_block(
    block: np.ndarray,
    local_columns: np.ndarray,
    rows: np.ndarray,
) -> np.ndarray:
    columns = np.clip(np.asarray(local_columns, dtype=int), 0, block.shape[1] - 1)
    row_indices = np.clip(np.asarray(rows, dtype=int), 0, block.shape[0] - 1)
    return block[np.ix_(row_indices, columns)]


def fuse_seams(
    corrected_blocks: list[np.ndarray],
    sample: Sample,
    cumulative_shifts: list[tuple[int, int]],
    config: PipelineConfig,
) -> tuple[np.ndarray, np.ndarray]:
    base = assemble_valid_mosaic(corrected_blocks, sample, cumulative_shifts)
    fused = base.copy()
    blend_mask = np.zeros((sample.height, sample.width), dtype=bool)
    half = int(config.blend_half_width)
    if half <= 0:
        return fused, blend_mask

    weights = _smooth_weights(2 * half)
    for seam in sample.seams:
        x = int(seam["x"])
        left_index = int(seam["left_block_id"])
        right_index = int(seam["right_block_id"])
        left_block = sample.blocks[left_index]
        left_shift = cumulative_shifts[left_index]
        right_shift = cumulative_shifts[right_index]
        columns = np.arange(x - half, x + half)
        valid_columns = (columns >= 0) & (columns < sample.width)
        columns = columns[valid_columns]
        column_weights = weights[valid_columns]
        if columns.size == 0:
            continue

        left_local = (
            sample.overlap
            + (columns - int(left_block["x_start"]))
            + left_shift[0]
        )
        right_local = sample.overlap + (columns - x) + right_shift[0]
        rows = np.arange(sample.height)
        left = _sample_block(corrected_blocks[left_index], left_local, rows + left_shift[1])
        right = _sample_block(corrected_blocks[right_index], right_local, rows + right_shift[1])
        blended = left * (1.0 - column_weights[None, :]) + right * column_weights[None, :]
        fused[:, columns] = blended
        blend_mask[:, columns] = True

    return np.clip(fused, 0.0, 255.0), blend_mask
