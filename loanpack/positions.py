"""段内重置的位置编号与全局偏移。

打包序列由若干样本段首尾拼接而成；每个段的位置编号都从 0 开始
连续递增，到段边界归零，绝不跨段累加。段在打包序列中的起始下标
（``start``，即全局偏移）单独保留，用于回溯原样本序列。
"""
from __future__ import annotations

import numpy as np


def segment_offsets(lengths: list[int] | tuple[int, ...]) -> np.ndarray:
    """返回每段在拼接序列中的起始下标，形状 (n_segments,)。"""
    lengths_arr = np.asarray(lengths, dtype=np.int64)
    if lengths_arr.size == 0:
        return np.zeros(0, dtype=np.int64)
    return np.concatenate(([0], np.cumsum(lengths_arr[:-1]))).astype(np.int64)


def build_reset_position_ids(
    lengths: list[int] | tuple[int, ...],
) -> np.ndarray:
    """构造段内归零的位置编号序列，长度为各段长度之和。"""
    parts = [np.arange(int(length), dtype=np.int64) for length in lengths]
    if not parts:
        return np.empty(0, dtype=np.int64)
    return np.concatenate(parts).astype(np.int64)


def build_global_indices(total_length: int) -> np.ndarray:
    """打包序列的绝对下标 0..L-1，用于与段内位置互相回溯。"""
    return np.arange(int(total_length), dtype=np.int64)


def check_position_sequence(
    lengths: list[int] | tuple[int, ...], position_ids: np.ndarray
) -> dict:
    """逐段核对：段内连续 0..l-1 且段首归零。

    返回结构化核对结果；若发现首个违例，给出段号、段内位置与期望值。
    """
    lengths = [int(length) for length in lengths]
    total = sum(lengths)
    result: dict = {
        "length_matches": int(position_ids.shape[0]) == total,
        "total_length": total,
        "sequence_length": int(position_ids.shape[0]),
        "blocks_checked": len(lengths),
        "all_reset_contiguous": False,
        "first_violation": None,
        "blocks": [],
    }
    if position_ids.shape[0] != total:
        result["first_violation"] = {
            "field": "position_ids",
            "code": 4101,
            "reason": "position sequence length does not match sum of segment lengths",
        }
        return result

    offset = 0
    for seg_index, length in enumerate(lengths):
        block = position_ids[offset : offset + length]
        expected = np.arange(length, dtype=np.int64)
        block_ok = bool(np.array_equal(block, expected))
        violation = None
        if not block_ok:
            diff = np.flatnonzero(block != expected)
            local_pos = int(diff[0]) if diff.size else 0
            violation = {
                "segment_index": seg_index,
                "segment_start": offset,
                "local_position": local_pos,
                "expected": int(expected[local_pos]),
                "actual": int(block[local_pos]),
            }
        result["blocks"].append(
            {
                "segment_index": seg_index,
                "start": offset,
                "length": length,
                "segment_head_zero": bool(block[0] == 0) if length > 0 else True,
                "contiguous_from_zero": block_ok,
            }
        )
        if violation is not None and result["first_violation"] is None:
            result["first_violation"] = {
                "field": "position_ids",
                "code": 4101,
                "reason": "segment position ids must reset to 0 and be contiguous",
                **violation,
            }
        offset += length

    result["all_reset_contiguous"] = result["first_violation"] is None
    return result
