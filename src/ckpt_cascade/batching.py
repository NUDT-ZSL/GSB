"""可调批规模切批、向量化求值与行号物化。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import (
    BATCH_STATUS_ALL,
    BATCH_STATUS_EMPTY,
    BATCH_STATUS_NONE,
    BATCH_STATUS_PARTIAL,
)
from .cascade import run_cascade, selection_sequence
from .model import ColumnBlock
from .predicates import Predicate


@dataclass
class BatchRecord:
    batch_id: str
    sweep_batch_size: int
    block_id: str
    train_id: str
    stage: str
    seq_in_block: int
    row_start: int
    row_end: int
    n_rows: int
    status: str
    selected_count: int
    selection_sequence: str
    bitmap_hex: str
    selected_row_ids: list[int]
    per_level: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "sweep_batch_size": self.sweep_batch_size,
            "block_id": self.block_id,
            "train_id": self.train_id,
            "stage": self.stage,
            "seq_in_block": self.seq_in_block,
            "row_start": self.row_start,
            "row_end": self.row_end,
            "n_rows": self.n_rows,
            "status": self.status,
            "selected_count": self.selected_count,
            "selection_sequence": self.selection_sequence,
            "bitmap_hex": self.bitmap_hex,
            "selected_row_ids": self.selected_row_ids,
            "per_level": self.per_level,
        }


@dataclass
class BatchSweep:
    batch_size: int
    batches: list[BatchRecord]

    def status_counts(self) -> dict[str, int]:
        counts = {
            BATCH_STATUS_EMPTY: 0,
            BATCH_STATUS_ALL: 0,
            BATCH_STATUS_NONE: 0,
            BATCH_STATUS_PARTIAL: 0,
        }
        for batch in self.batches:
            counts[batch.status] += 1
        return counts

    def hit_ids_by_block(self) -> dict[str, list[int]]:
        result: dict[str, list[int]] = {}
        for batch in self.batches:
            result.setdefault(batch.block_id, []).extend(batch.selected_row_ids)
        for block_id in result:
            result[block_id] = sorted(result[block_id])
        return result


def batch_ranges(n_rows: int, batch_size: int) -> list[tuple[int, int]]:
    """块内切批区间；零行块产生一个空批 (0, 0) 以显式区分空批。"""
    size = max(1, int(batch_size))
    if n_rows == 0:
        return [(0, 0)]
    return [(start, min(start + size, n_rows)) for start in range(0, n_rows, size)]


def classify_status(n_rows: int, selected_count: int) -> str:
    if n_rows == 0:
        return BATCH_STATUS_EMPTY
    if selected_count == n_rows:
        return BATCH_STATUS_ALL
    if selected_count == 0:
        return BATCH_STATUS_NONE
    return BATCH_STATUS_PARTIAL


def run_batch_sweep(
    blocks: list[ColumnBlock],
    batch_size: int,
    chain: list[Predicate],
    *,
    job_id: str = "JOB",
) -> BatchSweep:
    """用同一份列数据按给定批规模切批并运行完整级联。

    批内行号是块内局部下标，物化时加上 ``row_start`` 还原为块内全局行号；
    不同批规模复用同一 ``ColumnBlock`` 列数组，批规模是唯一解释变量。
    """
    batches: list[BatchRecord] = []
    for block in blocks:
        ranges = batch_ranges(block.n, batch_size)
        for seq_in_block, (start, end) in enumerate(ranges):
            chunk = block.slice(start, end)
            result = run_cascade(chunk, chain)
            local_hits = result.final_row_ids
            global_hits = [int(row_id + start) for row_id in local_hits]
            selected_count = int(result.final_sel.sum())
            status = classify_status(end - start, selected_count)
            batch_id = f"{job_id}:bs{batch_size}:{block.block_id}:b{seq_in_block:04d}"
            per_level = []
            for trace in result.levels:
                account = trace.to_account()
                account["local_bitmap_hex"] = trace.bitmap_hex
                per_level.append(account)
            batches.append(
                BatchRecord(
                    batch_id=batch_id,
                    sweep_batch_size=batch_size,
                    block_id=block.block_id,
                    train_id=block.train_id,
                    stage=block.stage,
                    seq_in_block=seq_in_block,
                    row_start=start,
                    row_end=end,
                    n_rows=end - start,
                    status=status,
                    selected_count=selected_count,
                    selection_sequence=selection_sequence(result.final_sel),
                    bitmap_hex=result.levels[-1].bitmap_hex if result.levels else result.initial_bitmap_hex,
                    selected_row_ids=global_hits,
                    per_level=per_level,
                )
            )
    return BatchSweep(batch_size=int(batch_size), batches=batches)


def run_batch_sweeps(
    blocks: list[ColumnBlock],
    batch_sizes: list[int] | int,
    chain: list[Predicate],
    *,
    job_id: str = "JOB",
) -> list[BatchSweep]:
    if isinstance(batch_sizes, int):
        sizes = [batch_sizes]
    else:
        sizes = [int(size) for size in batch_sizes]
    return [run_batch_sweep(blocks, size, chain, job_id=job_id) for size in sizes]
