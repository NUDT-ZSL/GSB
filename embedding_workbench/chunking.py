from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .generator import Sample


@dataclass
class Chunk:
    chunk_id: str
    chunk_index: int
    sample_id: str
    local_start: int
    local_end: int
    global_start: int
    global_end: int
    indices: np.ndarray
    grads: np.ndarray

    @property
    def element_count(self) -> int:
        return int(self.indices.shape[0])

    @property
    def is_empty(self) -> bool:
        return self.element_count == 0

    def to_record(self) -> dict:
        return {
            "chunk_id": self.chunk_id,
            "chunk_index": self.chunk_index,
            "sample_id": self.sample_id,
            "local_index_range": [self.local_start, self.local_end],
            "global_token_range": [self.global_start, self.global_end],
            "element_count": self.element_count,
            "is_empty": self.is_empty,
            "indices": self.indices.tolist(),
        }


def build_chunks(samples: list[Sample]) -> list[Chunk]:
    chunks: list[Chunk] = []
    global_offset = 0
    running_index = 0
    for sample in samples:
        bounds = sample.chunk_bounds
        for segment in range(len(bounds) - 1):
            local_start, local_end = bounds[segment], bounds[segment + 1]
            indices = sample.indices[local_start:local_end]
            grads = sample.grads[local_start:local_end]
            chunk_id = f"C{running_index:05d}"
            chunks.append(
                Chunk(
                    chunk_id=chunk_id,
                    chunk_index=running_index,
                    sample_id=sample.sample_id,
                    local_start=int(local_start),
                    local_end=int(local_end),
                    global_start=global_offset + int(local_start),
                    global_end=global_offset + int(local_end),
                    indices=indices,
                    grads=grads,
                )
            )
            running_index += 1
        global_offset += sample.length
    return chunks


def chunk_inventory(chunks: list[Chunk]) -> dict:
    empty = [chunk.chunk_id for chunk in chunks if chunk.is_empty]
    singleton = [chunk.chunk_id for chunk in chunks if chunk.element_count == 1]
    return {
        "total_chunks": len(chunks),
        "empty_chunks": empty,
        "singleton_chunks": singleton,
        "per_sample": [
            {
                "chunk_id": chunk.chunk_id,
                "sample_id": chunk.sample_id,
                "local_index_range": [chunk.local_start, chunk.local_end],
                "global_token_range": [chunk.global_start, chunk.global_end],
                "element_count": chunk.element_count,
                "is_empty": chunk.is_empty,
            }
            for chunk in chunks
        ],
    }
