"""基于 NumPy 的压缩字节与块偏移批量核算。

索引构建、加载校验与报告汇总共用这里的向量化核算：
- 用 ``np.cumsum`` 批量重建每块期望偏移，与落盘偏移逐块对齐；
- 批量汇总压缩 / 原始字节、解压块占比；
- 为一致性诊断提供块区间数组比对。
"""

from __future__ import annotations

from typing import Any, Sequence

import numpy as np


def block_index_array(blocks: Sequence[dict[str, Any]]) -> np.ndarray:
    return np.asarray([int(block["block_index"]) for block in blocks], dtype=np.int64)


def comp_bytes_array(blocks: Sequence[dict[str, Any]]) -> np.ndarray:
    return np.asarray([int(block["comp_bytes"]) for block in blocks], dtype=np.int64)


def raw_bytes_array(blocks: Sequence[dict[str, Any]]) -> np.ndarray:
    return np.asarray([int(block.get("raw_bytes", 4 * int(block.get("doc_count", 0)))) for block in blocks], dtype=np.int64)


def offset_array(blocks: Sequence[dict[str, Any]]) -> np.ndarray:
    return np.asarray([int(block["offset"]) for block in blocks], dtype=np.int64)


def expected_offsets(comp_bytes: np.ndarray | Sequence[int]) -> np.ndarray:
    """由压缩长度序列批量重建偏移：[0, c0, c0+c1, ...]。"""
    lengths = np.asarray(comp_bytes, dtype=np.int64)
    if lengths.size == 0:
        return np.zeros(0, dtype=np.int64)
    cumulative = np.cumsum(lengths, dtype=np.int64)
    return np.concatenate(([0], cumulative[:-1])).astype(np.int64)


def reconcile_offsets(blocks: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """逐块核对块序号连续性与偏移 == 压缩长度前缀和。"""
    count = len(blocks)
    indices = block_index_array(blocks)
    stored_offsets = offset_array(blocks)
    comp = comp_bytes_array(blocks)
    expected_idx = np.arange(count, dtype=np.int64)
    expected_off = expected_offsets(comp)

    index_mismatch = np.nonzero(indices != expected_idx)[0]
    offset_mismatch = np.nonzero(stored_offsets != expected_off)[0]

    mismatches: list[dict[str, Any]] = []
    for position in index_mismatch.tolist():
        mismatches.append(
            {
                "kind": "block_index",
                "position": int(position),
                "stored": int(indices[position]),
                "expected": int(expected_idx[position]),
            }
        )
    for position in offset_mismatch.tolist():
        mismatches.append(
            {
                "kind": "offset",
                "block_index": int(indices[position]) if position < indices.size else int(position),
                "stored_offset": int(stored_offsets[position]),
                "expected_offset": int(expected_off[position]),
            }
        )

    return {
        "ok": not mismatches,
        "block_count": count,
        "mismatches": mismatches,
        "comp_total": int(comp.sum(dtype=np.int64)) if count else 0,
        "offset_last_end": int(comp.sum(dtype=np.int64)) if count else 0,
    }


def check_blob_bounds(blocks: Sequence[dict[str, Any]], blob_size: int) -> list[dict[str, Any]]:
    """向量化检查每块 [offset, offset+comp_bytes) 是否落在 blob 文件内。"""
    if not blocks:
        return []
    offsets = offset_array(blocks)
    comp = comp_bytes_array(blocks)
    ends = offsets + comp
    bad = np.nonzero((offsets < 0) | (ends > int(blob_size)))[0]
    problems: list[dict[str, Any]] = []
    for position in bad.tolist():
        problems.append(
            {
                "block_index": int(blocks[position]["block_index"]),
                "offset": int(offsets[position]),
                "comp_bytes": int(comp[position]),
                "end": int(ends[position]),
                "blob_size": int(blob_size),
            }
        )
    return problems


def byte_totals(blocks: Sequence[dict[str, Any]]) -> dict[str, int]:
    comp = comp_bytes_array(blocks)
    raw = raw_bytes_array(blocks)
    return {
        "comp_bytes": int(comp.sum(dtype=np.int64)) if blocks else 0,
        "raw_bytes": int(raw.sum(dtype=np.int64)) if blocks else 0,
        "block_count": len(blocks),
    }


def decompressed_block_ratio(decompressed_blocks: int, total_blocks: int) -> float:
    if total_blocks <= 0:
        return 0.0
    return round(decompressed_blocks / total_blocks, 6)


def aggregate_bytes(block_rows: Sequence[dict[str, Any]]) -> dict[str, int]:
    """对一次检索实际读入的块清单做批量字节汇总。"""
    if not block_rows:
        return {"compressed_bytes_read": 0, "decompressed_raw_bytes": 0, "blocks": 0}
    comp = np.asarray([int(row.get("comp_bytes", 0)) for row in block_rows], dtype=np.int64)
    raw = np.asarray([int(row.get("raw_bytes", 0)) for row in block_rows], dtype=np.int64)
    return {
        "compressed_bytes_read": int(comp.sum(dtype=np.int64)),
        "decompressed_raw_bytes": int(raw.sum(dtype=np.int64)),
        "blocks": int(comp.size),
    }
