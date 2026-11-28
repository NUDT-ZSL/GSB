"""设计图局部修改后的分块增量重编码。

JPEG(4:4:4) 以 8x8 块为独立编码单元。修改区域先外扩到其触及的
全部块边界（块对齐矩形），仅对该矩形重新编码，再把解码块贴回
全量重编码画布。由于块间无依赖，贴回结果与全量重编码逐像素一致。
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .codec import BLOCK, decode_bytes, encode_to_bytes
from .errors import ERR_DIMENSION, ERR_PARAM_RANGE, require


@dataclass
class IncrementalResult:
    modified_rect_xywh: list[int]
    block_aligned_rect_xywh: list[int]
    touched_block_rows: list[int]
    touched_block_cols: list[int]
    incremental_decoded: np.ndarray
    full_decoded: np.ndarray
    diff_mask: np.ndarray
    identical: bool
    mismatch_pixels: int
    max_abs_diff: int


def touched_block_rect(rect_xywh: list[int],
                       image_shape: tuple[int, int]) -> tuple[list[int], list[int], list[int]]:
    """把像素修改矩形外扩到覆盖它的全部 8x8 块边界。"""
    x, y, w, h = rect_xywh
    rows, cols = image_shape[:2]
    require(w > 0 and h > 0, ERR_PARAM_RANGE, "修改矩形宽高必须为正")
    require(0 <= x and 0 <= y and x + w <= cols and y + h <= rows,
            ERR_DIMENSION, "修改矩形超出底图范围")
    c0 = (x // BLOCK) * BLOCK
    r0 = (y // BLOCK) * BLOCK
    c1 = min(((x + w + BLOCK - 1) // BLOCK) * BLOCK, cols)
    r1 = min(((y + h + BLOCK - 1) // BLOCK) * BLOCK, rows)
    block_cols = list(range(c0 // BLOCK, c1 // BLOCK))
    block_rows = list(range(r0 // BLOCK, r1 // BLOCK))
    return [c0, r0, c1 - c0, r1 - r0], block_rows, block_cols


def incremental_reencode(original: np.ndarray, modified: np.ndarray,
                         spec: dict, rect_xywh: list[int]) -> IncrementalResult:
    """对修改区域做块对齐增量重编码，并与全量重编码逐像素比对。"""
    require(original.shape == modified.shape, ERR_DIMENSION,
            "修改前后底图尺寸不一致")
    require(spec["format"] == "jpeg", ERR_PARAM_RANGE,
            "增量分块重编码仅支持 JPEG(4:4:4)；PNG 请直接全量无损重编码")
    aligned, block_rows, block_cols = touched_block_rect(rect_xywh, original.shape)
    c0, r0, w, h = aligned

    full_blob = encode_to_bytes(modified, spec)
    full_decoded = decode_bytes(full_blob, spec["format"])

    base_blob = encode_to_bytes(original, spec)
    base_decoded = decode_bytes(base_blob, spec["format"])
    patch_blob = encode_to_bytes(modified[r0:r0 + h, c0:c0 + w], spec)
    patch_decoded = decode_bytes(patch_blob, spec["format"])

    incremental = base_decoded.copy()
    incremental[r0:r0 + h, c0:c0 + w] = patch_decoded

    diff = np.abs(incremental.astype(np.int16) - full_decoded.astype(np.int16))
    diff_mask = np.max(diff, axis=2) > 0
    return IncrementalResult(
        modified_rect_xywh=list(rect_xywh),
        block_aligned_rect_xywh=aligned,
        touched_block_rows=block_rows,
        touched_block_cols=block_cols,
        incremental_decoded=incremental,
        full_decoded=full_decoded,
        diff_mask=diff_mask.astype(np.uint8),
        identical=bool(np.array_equal(incremental, full_decoded)),
        mismatch_pixels=int(np.count_nonzero(diff_mask)),
        max_abs_diff=int(diff.max(initial=0)),
    )
