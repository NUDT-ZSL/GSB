"""按受理时间分区、分区内按固定行数切分列块。"""

from __future__ import annotations

import hashlib
from typing import Any, Optional

from .errors import KernelError, ERR_EMPTY_RECORDS
from .generator import DAY_MS
from .model import COLUMN_ORDER, ColumnBlock, canonical_bytes, parse_iso_ms


def _day_partition(accept_time_ms: int, start_ms: int) -> str:
    day_offset = (accept_time_ms - start_ms) // DAY_MS
    return f"P{day_offset:04d}"


def partition_records(
    records: list[dict[str, Optional[int]]],
    cfg: dict[str, Any],
) -> list[ColumnBlock]:
    """切分全量记录，返回带原始列视图与校验摘要的列块。"""
    if not records:
        raise KernelError(ERR_EMPTY_RECORDS)
    start_ms = parse_iso_ms(cfg["generator"]["time_start"])
    block_size = int(cfg["partitioning"]["block_row_count"])
    if block_size <= 0:
        raise KernelError(ERR_EMPTY_RECORDS, "block_row_count 必须为正整数")

    ordered = sorted(records, key=lambda row: (row["accept_time_ms"], row["txn_id"]))
    groups: dict[str, list[dict[str, Optional[int]]]] = {}
    order: list[str] = []
    for row in ordered:
        partition_id = _day_partition(row["accept_time_ms"], start_ms)
        if partition_id not in groups:
            groups[partition_id] = []
            order.append(partition_id)
        groups[partition_id].append(row)

    blocks: list[ColumnBlock] = []
    global_row = 0
    for partition_index, partition_id in enumerate(order):
        rows = groups[partition_id]
        partition_blocks = (len(rows) + block_size - 1) // block_size
        for part_block in range(partition_blocks):
            slice_rows = rows[part_block * block_size:(part_block + 1) * block_size]
            row_start = global_row
            global_row += len(slice_rows)
            row_end = global_row
            columns = {
                col: [row[col] for row in slice_rows] for col in COLUMN_ORDER
            }
            null_masks = {
                col: [row[col] is None for row in slice_rows] for col in COLUMN_ORDER
            }
            digest = hashlib.sha256()
            for row in slice_rows:
                digest.update(canonical_bytes(row))
            block = ColumnBlock(
                block_id=f"{partition_id}-B{part_block:03d}",
                partition_id=partition_id,
                partition_index=partition_index,
                row_start=row_start,
                row_end=row_end,
                columns=columns,
                null_masks=null_masks,
                row_count=len(slice_rows),
                is_tail=len(slice_rows) < block_size,
                row_checksum=digest.hexdigest(),
                raw_bytes_by_column={
                    col: len(slice_rows) * 8 for col in COLUMN_ORDER
                },
                null_count_by_column={
                    col: sum(null_masks[col]) for col in COLUMN_ORDER
                },
            )
            blocks.append(block)
    return blocks


def describe_block(block: ColumnBlock) -> dict[str, Any]:
    """列块切分报告（业务要求 2 的可观察输出）。"""
    return {
        "block_id": block.block_id,
        "partition_id": block.partition_id,
        "partition_index": block.partition_index,
        "row_start": block.row_start,
        "row_end": block.row_end,
        "row_count": block.row_count,
        "is_tail": block.is_tail,
        "raw_bytes_by_column": block.raw_bytes_by_column,
        "null_count_by_column": block.null_count_by_column,
        "row_checksum": block.row_checksum,
    }


def summarize_blocks(blocks: list[ColumnBlock]) -> dict[str, Any]:
    partition_ids = sorted({block.partition_id for block in blocks})
    return {
        "block_count": len(blocks),
        "partition_count": len(partition_ids),
        "partition_ids": partition_ids,
        "tail_blocks": [block.block_id for block in blocks if block.is_tail],
        "total_rows": sum(block.row_count for block in blocks),
    }
