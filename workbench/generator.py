"""Deterministic sample and sequence-partition generation."""

from __future__ import annotations

import numpy as np

from .config import WorkbenchConfig


def generate_embedding(config: WorkbenchConfig) -> np.ndarray:
    """Generate a deterministic float64 sequence embedding matrix."""

    rng = np.random.default_rng(config.seed)
    embedding = rng.standard_normal(
        (config.sequence_length, config.embedding_dim), dtype=np.float64
    )
    if not np.all(np.isfinite(embedding)):
        raise RuntimeError("generated embedding contains non-finite values")
    return np.ascontiguousarray(embedding, dtype=np.float64)


def generate_partition(sequence_length: int, chunk_size: int) -> list[dict]:
    """Partition residues into contiguous, non-overlapping Python-style slices.

    ``start_residue`` is inclusive and ``end_residue_exclusive`` is exclusive.
    The final block is marked as the remainder block only when
    ``sequence_length % chunk_size`` is non-zero.
    """

    if sequence_length <= 0:
        raise ValueError("sequence_length must be greater than zero")
    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero")

    remainder = sequence_length % chunk_size
    blocks: list[dict] = []
    for block_index, start in enumerate(range(0, sequence_length, chunk_size)):
        end = min(start + chunk_size, sequence_length)
        length = end - start
        is_last = end == sequence_length
        is_tail = bool(is_last and remainder != 0)
        blocks.append(
            {
                "block_index": block_index,
                "start_residue": start,
                "end_residue_exclusive": end,
                "end_residue_inclusive": end - 1,
                "length": length,
                "is_last_block": is_last,
                "is_tail_remainder": is_tail,
            }
        )
    return blocks


def validate_partition(
    sequence_length: int, chunk_size: int, blocks: list[dict]
) -> dict:
    """Verify that the partition covers every residue exactly once."""

    coverage = np.zeros(sequence_length, dtype=np.int16)
    for block in blocks:
        start = int(block["start_residue"])
        end = int(block["end_residue_exclusive"])
        coverage[start:end] += 1

    expected_count = (sequence_length + chunk_size - 1) // chunk_size
    uncovered = np.flatnonzero(coverage == 0).astype(int).tolist()
    overlaps = np.flatnonzero(coverage > 1).astype(int).tolist()
    valid = (
        len(blocks) == expected_count
        and bool(blocks)
        and blocks[0]["start_residue"] == 0
        and blocks[-1]["end_residue_exclusive"] == sequence_length
        and not uncovered
        and not overlaps
        and all(int(block["length"]) > 0 for block in blocks)
    )

    return {
        "expected_block_count": expected_count,
        "actual_block_count": len(blocks),
        "covered_residue_count": int(np.count_nonzero(coverage)),
        "doubly_covered_residue_count": len(overlaps),
        "uncovered_residue_indices": uncovered,
        "overlap_residue_indices": overlaps,
        "starts_at_residue_zero": bool(blocks and blocks[0]["start_residue"] == 0),
        "ends_at_sequence_length": bool(
            blocks and blocks[-1]["end_residue_exclusive"] == sequence_length
        ),
        "valid": bool(valid),
    }
