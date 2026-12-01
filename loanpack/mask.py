"""块对角注意力可见性掩码（NumPy 数组计算）。

掩码 ``mask[i, j] == True`` 表示打包序列位置 ``i``（查询）可以关注
位置 ``j``（键）。规则：

- 同一段内：仅下三角（含对角线，即因果前缀 ``j <= i``）可见；
- 跨段：一律不可见（块外全 False）。
"""
from __future__ import annotations

import numpy as np

from .positions import segment_offsets


def lower_triangular_causal(length: int) -> np.ndarray:
    """单个长度为 ``length`` 的段的因果下三角掩码（含对角线）。"""
    size = int(length)
    if size <= 0:
        return np.zeros((0, 0), dtype=bool)
    return np.tril(np.ones((size, size), dtype=bool))


def build_block_diagonal_mask(
    lengths: list[int] | tuple[int, ...],
) -> np.ndarray:
    """用段归属广播 + 因果前缀构造块对角掩码，形状 (L, L)。"""
    lengths = [int(length) for length in lengths]
    total = sum(lengths)
    if total == 0:
        return np.zeros((0, 0), dtype=bool)

    segment_ids = np.repeat(np.arange(len(lengths), dtype=np.int64), lengths)
    positions = np.arange(total, dtype=np.int64)
    same_segment = segment_ids[:, None] == segment_ids[None, :]
    causal_prefix = positions[:, None] >= positions[None, :]
    return np.logical_and(same_segment, causal_prefix)


def build_block_diagonal_mask_by_blocks(
    lengths: list[int] | tuple[int, ...],
) -> np.ndarray:
    """逐块写入下三角的等价构造路径，供交叉核对。"""
    lengths = [int(length) for length in lengths]
    total = sum(lengths)
    mask = np.zeros((total, total), dtype=bool)
    offset = 0
    for length in lengths:
        mask[offset : offset + length, offset : offset + length] = (
            lower_triangular_causal(length)
        )
        offset += length
    return mask


def check_block_mask(
    lengths: list[int] | tuple[int, ...], mask: np.ndarray
) -> dict:
    """逐段核对对角块内部为下三角可见、块外全部不可见。

    返回总体结论与首个违例（定位到段、块内行/列）。
    """
    lengths = [int(length) for length in lengths]
    total = sum(lengths)
    report: dict = {
        "shape": list(mask.shape),
        "expected_shape": [total, total],
        "shape_matches": tuple(mask.shape) == (total, total),
        "blocks_checked": len(lengths),
        "all_blocks_lower_triangular": False,
        "all_off_block_invisible": False,
        "full_matrix_matches_truth": False,
        "first_violation": None,
        "blocks": [],
    }
    if tuple(mask.shape) != (total, total):
        report["first_violation"] = {
            "field": "mask",
            "code": 4102,
            "reason": "mask shape must equal packed sequence length squared",
        }
        return report

    truth = build_block_diagonal_mask_by_blocks(lengths)
    report["full_matrix_matches_truth"] = bool(np.array_equal(mask, truth))

    offsets = segment_offsets(lengths)
    all_blocks_ok = True
    all_off_ok = True

    for seg_index, (length, start) in enumerate(zip(lengths, offsets)):
        block = mask[start : start + length, start : start + length]
        expected_block = lower_triangular_causal(length)
        block_ok = bool(np.array_equal(block, expected_block))
        off_block_visible = []
        # 检查该段行/列与其它段的交叉区域是否全部不可见。
        row_cross = np.delete(mask[start : start + length, :],
                              np.s_[start : start + length], axis=1)
        col_cross = np.delete(mask[:, start : start + length],
                              np.s_[start : start + length], axis=0)
        cross_visible = int(row_cross.sum() + col_cross.sum())
        off_ok = cross_visible == 0
        if not block_ok:
            all_blocks_ok = False
            diff = np.argwhere(block != expected_block)
            row, col = (int(diff[0][0]), int(diff[0][1])) if diff.size else (0, 0)
            if report["first_violation"] is None:
                report["first_violation"] = {
                    "field": "mask",
                    "code": 4102,
                    "reason": "diagonal block must be lower-triangular causal",
                    "segment_index": seg_index,
                    "block_start": int(start),
                    "block_row": row,
                    "block_col": col,
                    "flat_row": int(start + row),
                    "flat_col": int(start + col),
                    "expected": bool(expected_block[row, col]),
                    "actual": bool(block[row, col]),
                }
        if not off_ok:
            all_off_ok = False
            if report["first_violation"] is None:
                cross = mask[start : start + length, :].copy()
                cross[:, start : start + length] = False
                bad = np.argwhere(cross)
                row, col = int(bad[0][0]), int(bad[0][1])
                report["first_violation"] = {
                    "field": "mask",
                    "code": 4102,
                    "reason": "cross-segment positions must be invisible",
                    "segment_index": seg_index,
                    "flat_row": int(start + row),
                    "flat_col": int(col),
                    "expected": False,
                    "actual": bool(mask[start + row, col]),
                }
        report["blocks"].append(
            {
                "segment_index": seg_index,
                "start": int(start),
                "length": length,
                "block_lower_triangular_ok": block_ok,
                "cross_segment_visible_entries": cross_visible,
                "off_block_invisible_ok": off_ok,
            }
        )

    report["all_blocks_lower_triangular"] = all_blocks_ok
    report["all_off_block_invisible"] = all_off_ok
    if report["first_violation"] is None and not report["full_matrix_matches_truth"]:
        report["first_violation"] = {
            "field": "mask",
            "code": 4102,
            "reason": "mask differs from independently constructed truth matrix",
        }
    return report


def mask_sha256(mask: np.ndarray) -> str:
    import hashlib

    return hashlib.sha256(np.ascontiguousarray(mask, dtype=np.uint8).tobytes()).hexdigest()
