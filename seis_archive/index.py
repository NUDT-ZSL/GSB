"""块起止采样序号索引、分块规划与二分定位。

序号约定：全局采样序号从 0 开始，区间一律半开 ``[start, end)``。
正常分块 overlap_frames=0 时块首尾相接；注入相邻块重叠时
step = block_frames - overlap_frames，相邻块共享 overlap_frames 个采样。
"""
from __future__ import annotations
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class BlockRange:
    block_index: int
    seq_start: int
    seq_end: int
    sample_count: int


def plan_block_ranges(
    n_samples: int,
    block_frames: int,
    overlap_frames: int = 0,
) -> list[BlockRange]:
    """按固定帧数（可带重叠）规划块的全局起止序号。

    最后一块截断到记录末尾，因此其 sample_count 可能小于 block_frames。
    """
    if not isinstance(block_frames, int) or block_frames <= 0:
        raise ValueError(f"block_frames 必须为正整数，收到: {block_frames!r}")
    if not isinstance(overlap_frames, int) or overlap_frames < 0:
        raise ValueError(f"overlap_frames 必须为非负整数，收到: {overlap_frames!r}")
    if overlap_frames >= block_frames:
        raise ValueError(
            f"overlap_frames({overlap_frames}) 必须小于 block_frames({block_frames})"
        )
    if n_samples < 0:
        raise ValueError(f"n_samples 不能为负: {n_samples}")
    if n_samples == 0:
        return []

    step = block_frames - overlap_frames
    ranges: list[BlockRange] = []
    start = 0
    block_index = 0
    while start < n_samples:
        count = min(block_frames, n_samples - start)
        end = start + count
        ranges.append(
            BlockRange(
                block_index=block_index,
                seq_start=start,
                seq_end=end,
                sample_count=count,
            )
        )
        if end >= n_samples:
            break
        start += step
        block_index += 1
    return ranges


@dataclass
class OffsetPlan:
    block_id: str
    block_index: int
    seq_start: int
    seq_end: int
    window_lo: int
    window_hi: int
    offset_start: int
    decode_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "block_index": self.block_index,
            "seq_start": self.seq_start,
            "seq_end": self.seq_end,
            "window_seq_start": self.window_lo,
            "window_seq_end": self.window_hi,
            "offset_start": self.offset_start,
            "decode_count": self.decode_count,
        }


def build_offset_plan(block: Any, idx_start: int, idx_end: int) -> OffsetPlan | None:
    """计算某块与查询窗 [idx_start, idx_end) 的交集及块内偏移/条数。"""
    block_start = int(block.seq_start)
    block_end = int(block.seq_end)
    lo = max(idx_start, block_start)
    hi = min(idx_end, block_end)
    if hi <= lo:
        return None
    return OffsetPlan(
        block_id=str(block.block_id),
        block_index=int(block.block_index),
        seq_start=block_start,
        seq_end=block_end,
        window_lo=lo,
        window_hi=hi,
        offset_start=lo - block_start,
        decode_count=hi - lo,
    )


class BlockIndex:
    """单个台站通道的块索引，按 seq_start/写入顺序排序并提供二分。"""

    def __init__(self, blocks: Iterable[Any]):
        self.blocks = sorted(
            list(blocks), key=lambda b: (int(b.seq_start), int(b.block_index))
        )
        self.starts = [int(b.seq_start) for b in self.blocks]
        self.ends = [int(b.seq_end) for b in self.blocks]

    def __len__(self) -> int:
        return len(self.blocks)

    def hit_blocks(self, idx_start: int, idx_end: int) -> list[Any]:
        """二分定位与窗口 [idx_start, idx_end) 相交的全部块。

        利用归档索引中 seq_end 随块序单调不减的性质：
        - 首块 = 第一个 seq_end > idx_start 的块（bisect_right(ends, idx_start)）
        - 末块 = 最后一个 seq_start < idx_end 的块（bisect_left(starts, idx_end)-1）
        区间内再做严格相交过滤，重叠布局下所有共享序号的块都会命中，
        窗口之外的块不会进入结果，也就不会进入解码流程。
        """
        if not self.blocks or idx_end <= idx_start:
            return []
        first = bisect_right(self.ends, idx_start)
        last = bisect_left(self.starts, idx_end) - 1
        if first > last or last < 0 or first >= len(self.blocks):
            return []
        hits = [
            block
            for block in self.blocks[first : last + 1]
            if int(block.seq_end) > idx_start and int(block.seq_start) < idx_end
        ]
        return hits

    def covering_blocks(self, index: int) -> list[Any]:
        """返回覆盖单个全局序号的全部块（供损坏/缺口补齐搜索）。"""
        return [
            block
            for block in self.blocks
            if int(block.seq_start) <= index < int(block.seq_end)
        ]

    def get(self, block_id: str) -> Any | None:
        for block in self.blocks:
            if str(block.block_id) == block_id:
                return block
        return None
