from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .chunking import Chunk


@dataclass
class MergedEntry:
    index: int
    count: int
    positions: list[int]
    global_positions: list[int]
    merge_order: int
    merged_at_step: int

    def to_record(self) -> dict:
        return {
            "embedding_index": self.index,
            "count": self.count,
            "participating_positions": self.positions,
            "participating_global_positions": self.global_positions,
            "merge_order": self.merge_order,
            "merged_at_step": self.merged_at_step,
        }


@dataclass
class ChunkMerge:
    chunk_id: str
    sample_id: str
    entries: list[MergedEntry]


def merge_chunk(chunk: Chunk) -> ChunkMerge:
    indices = chunk.indices
    order = np.argsort(indices, kind="stable")
    sorted_indices = indices[order]
    entries: list[MergedEntry] = []
    if sorted_indices.size == 0:
        return ChunkMerge(chunk.chunk_id, chunk.sample_id, entries)
    group_bounds = np.flatnonzero(np.r_[True, sorted_indices[1:] != sorted_indices[:-1]])
    step = 0
    for merge_order, start in enumerate(group_bounds):
        end = group_bounds[merge_order + 1] if merge_order + 1 < group_bounds.size else sorted_indices.size
        member_order = order[start:end]
        positions = [int(pos) for pos in member_order.tolist()]
        entries.append(
            MergedEntry(
                index=int(sorted_indices[start]),
                count=int(end - start),
                positions=positions,
                global_positions=[chunk.global_start + pos for pos in positions],
                merge_order=merge_order,
                merged_at_step=int(step),
            )
        )
        step += int(end - start)
    return ChunkMerge(chunk.chunk_id, chunk.sample_id, entries)


def merge_all(chunks: list[Chunk]) -> list[ChunkMerge]:
    return [merge_chunk(chunk) for chunk in chunks]


def shuffled_merge_signature(chunk: Chunk, rng: np.random.Generator) -> tuple[list[tuple[int, int]], list[MergedEntry]]:
    perm = rng.permutation(chunk.element_count) if chunk.element_count else np.empty(0, dtype=np.int64)
    shuffled = Chunk(
        chunk_id=chunk.chunk_id,
        chunk_index=chunk.chunk_index,
        sample_id=chunk.sample_id,
        local_start=chunk.local_start,
        local_end=chunk.local_end,
        global_start=chunk.global_start,
        global_end=chunk.global_end,
        indices=chunk.indices[perm] if chunk.element_count else chunk.indices,
        grads=chunk.grads[perm] if chunk.element_count else chunk.grads,
    )
    merged = merge_chunk(shuffled)
    inverse = perm.astype(np.int64, copy=True)
    signature = [
        (
            entry.index,
            entry.count,
            tuple(sorted(int(inverse[shuffled_pos]) for shuffled_pos in entry.positions)),
        )
        for entry in merged.entries
    ]
    return signature, merged.entries
