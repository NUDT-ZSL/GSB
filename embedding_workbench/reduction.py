from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .chunking import Chunk
from .merging import ChunkMerge


@dataclass
class TreeShape:
    leaf_count: int
    levels: int
    nodes_per_level: list[int]
    pairings: list[list[tuple[int, int]]]

    def to_record(self) -> dict:
        return {
            "leaf_count": self.leaf_count,
            "levels": self.levels,
            "nodes_per_level": self.nodes_per_level,
            "pairings": [list(level) for level in self.pairings],
        }


def build_tree_shape(leaf_count: int) -> TreeShape:
    if leaf_count < 0:
        raise ValueError("leaf_count must be non-negative")
    pairings: list[list[tuple[int, int]]] = []
    nodes_per_level = [leaf_count]
    width = leaf_count
    while width > 1:
        level_pairs: list[tuple[int, int]] = []
        node = 0
        while node < width:
            if node + 1 < width:
                level_pairs.append((node, node + 1))
                node += 2
            else:
                node += 1
        pairings.append(level_pairs)
        next_width = (width + 1) // 2
        nodes_per_level.append(next_width)
        width = next_width
    return TreeShape(leaf_count=leaf_count, levels=len(nodes_per_level), nodes_per_level=nodes_per_level, pairings=pairings)


def chunk_partial_sums(chunks: list[Chunk], merges: list[ChunkMerge], vocab_size: int, embed_dim: int) -> np.ndarray:
    partials = np.zeros((len(chunks), vocab_size, embed_dim), dtype=np.float32)
    for chunk, merge in zip(chunks, merges):
        if chunk.element_count == 0:
            continue
        for entry in merge.entries:
            member = chunk.grads[np.asarray(entry.positions, dtype=np.int64)]
            partials[chunk.chunk_index, entry.index] = member.sum(axis=0).astype(np.float32)
    return partials


def tree_reduce(partials: np.ndarray) -> tuple[np.ndarray, list[list[dict]], TreeShape]:
    leaf_count = partials.shape[0]
    shape = build_tree_shape(leaf_count)
    ledger: list[list[dict]] = []
    current = partials.copy()
    for level, level_pairs in enumerate(shape.pairings):
        width = current.shape[0]
        next_width = (width + 1) // 2
        nxt = np.zeros((next_width,) + current.shape[1:], dtype=np.float32)
        level_records: list[dict] = []
        carried = set(range(width))
        for left, right in level_pairs:
            nxt[left // 2] = current[left] + current[right]
            carried.discard(left)
            carried.discard(right)
            for row in np.flatnonzero(np.any(current[left] != 0, axis=1) | np.any(current[right] != 0, axis=1)):
                level_records.append(
                    {
                        "level": level,
                        "node": left // 2,
                        "embedding_index": int(row),
                        "left_leaf_or_node": left,
                        "right_leaf_or_node": right,
                        "left_value": current[left, int(row)].tolist(),
                        "right_value": current[right, int(row)].tolist(),
                        "result_value": nxt[left // 2, int(row)].tolist(),
                        "kind": "pair",
                    }
                )
        for lone in sorted(carried):
            nxt[lone // 2] = current[lone]
            for row in np.flatnonzero(np.any(current[lone] != 0, axis=1)):
                level_records.append(
                    {
                        "level": level,
                        "node": lone // 2,
                        "embedding_index": int(row),
                        "carried_from_node": lone,
                        "value": current[lone, int(row)].tolist(),
                        "kind": "carry",
                    }
                )
        ledger.append(level_records)
        current = nxt
    if leaf_count == 0:
        final_row = np.zeros(partials.shape[1:], dtype=np.float32)
    else:
        final_row = current[0]
    return final_row, ledger, shape


def row_participating_chunks(partials: np.ndarray) -> dict[int, list[str]]:
    participation: dict[int, list[str]] = {}
    for row in range(partials.shape[1]):
        active = np.flatnonzero(np.any(partials[:, row, :] != 0, axis=1))
        participation[int(row)] = [f"C{int(idx):05d}" for idx in active]
    return participation


def reduction_from_merges(chunks: list[Chunk], merges: list[ChunkMerge], vocab_size: int, embed_dim: int):
    partials = chunk_partial_sums(chunks, merges, vocab_size, embed_dim)
    table, ledger, shape = tree_reduce(partials)
    participation = row_participating_chunks(partials)
    return table, partials, ledger, shape, participation


