from __future__ import annotations

import numpy as np

from .chunking import build_chunks
from .generator import Sample
from .merging import merge_all
from .reduction import reduction_from_merges
from .reference import naive_gather_scatter_add, reference_index_counts


def compare_gradients(main_table: np.ndarray, ref_table: np.ndarray) -> dict:
    if main_table.shape != ref_table.shape:
        raise ValueError("gradient table shape mismatch")
    mismatches: list[dict] = []
    exact = np.array_equal(main_table, ref_table)
    diff = np.abs(main_table - ref_table)
    for flat_index in np.flatnonzero(diff > 0):
        row, col = np.unravel_index(flat_index, diff.shape)
        mismatches.append(
            {
                "embedding_index": int(row),
                "component": int(col),
                "main_value": float(main_table[row, col]),
                "reference_value": float(ref_table[row, col]),
                "absolute_difference": float(diff[row, col]),
            }
        )
    return {
        "elementwise_identical": bool(exact),
        "total_components": int(main_table.size),
        "mismatch_components": len(mismatches),
        "max_absolute_difference": float(diff.max(initial=0.0)),
        "mismatches": mismatches,
    }


def compare_merge_counts(merges: list[ChunkMerge], samples: list[Sample]) -> dict:
    expected = reference_index_counts(samples)
    observed: dict[str, dict[int, int]] = {sample.sample_id: {} for sample in samples}
    for merge in merges:
        for entry in merge.entries:
            bucket = observed[merge.sample_id]
            bucket[entry.index] = bucket.get(entry.index, 0) + entry.count
    mismatches: list[dict] = []
    for sample_id, counts in expected.items():
        got = observed.get(sample_id, {})
        keys = set(counts) | set(got)
        for index in sorted(keys):
            if counts.get(index, 0) != got.get(index, 0):
                mismatches.append(
                    {
                        "sample_id": sample_id,
                        "embedding_index": index,
                        "reference_count": counts.get(index, 0),
                        "chunked_count": got.get(index, 0),
                    }
                )
    return {
        "counts_identical": not mismatches,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "expected_per_sample": {k: {str(i): c for i, c in v.items()} for k, v in expected.items()},
        "observed_per_sample": {k: {str(i): c for i, c in v.items()} for k, v in observed.items()},
    }


def verify_cross_chunk_isolation(merges: list[ChunkMerge]) -> dict:
    violations: list[dict] = []
    for merge in merges:
        seen = set()
        for entry in merge.entries:
            if entry.index in seen:
                violations.append({"chunk_id": merge.chunk_id, "embedding_index": entry.index})
            seen.add(entry.index)
    return {"isolated": not violations, "violations": violations}


def shuffle_order_invariance(
    samples: list[Sample],
    ref_table: np.ndarray,
    vocab_size: int,
    embed_dim: int,
    seed: int,
    num_shuffles: int,
) -> dict:
    rng = np.random.default_rng(seed)
    runs: list[dict] = []
    all_consistent = True
    for run_index in range(num_shuffles):
        order = rng.permutation(len(samples))
        shuffled_samples = [samples[int(i)] for i in order]
        chunks = build_chunks(shuffled_samples)
        merges = merge_all(chunks)
        table, _, _, shape, _ = reduction_from_merges(chunks, merges, vocab_size, embed_dim)
        identical = bool(np.array_equal(table, ref_table))
        all_consistent = all_consistent and identical
        affected: list[dict] = []
        if not identical:
            diff = np.abs(table - ref_table)
            for flat_index in np.flatnonzero(diff > 0):
                row, col = np.unravel_index(flat_index, diff.shape)
                affected.append(
                    {
                        "embedding_index": int(row),
                        "component": int(col),
                        "shuffled_value": float(table[row, col]),
                        "reference_value": float(ref_table[row, col]),
                    }
                )
        runs.append(
            {
                "run": run_index,
                "chunk_order": [chunk.chunk_id for chunk in chunks],
                "sample_order": [sample.sample_id for sample in shuffled_samples],
                "tree_shape": shape.to_record(),
                "elementwise_identical_to_reference": identical,
                "affected_indices": affected,
            }
        )
    return {
        "order_invariant": all_consistent,
        "num_shuffles": num_shuffles,
        "conclusion": (
            "ORDER_INVARIANT: all shuffled reductions match the elementwise reference"
            if all_consistent
            else "ORDER_DEPENDENT: shuffled reductions diverge from the reference"
        ),
        "runs": runs,
    }
