from __future__ import annotations

import numpy as np

from .generator import Sample


def naive_gather_scatter_add(
    samples: list[Sample], vocab_size: int, embed_dim: int
) -> tuple[np.ndarray, list[dict], dict[int, dict[int, int]]]:
    table = np.zeros((vocab_size, embed_dim), dtype=np.float32)
    gather_log: list[dict] = []
    counts: dict[int, dict[int, int]] = {}
    global_pos = 0
    for sample in samples:
        for local_pos in range(sample.length):
            index = int(sample.indices[local_pos])
            row = sample.grads[local_pos].astype(np.float32)
            gathered = row.copy()
            table[index] = table[index] + gathered
            counts.setdefault(index, {}).setdefault(sample.sample_id, 0)
            counts[index][sample.sample_id] += 1
            gather_log.append(
                {
                    "sequence_order": len(gather_log),
                    "sample_id": sample.sample_id,
                    "local_position": local_pos,
                    "global_position": global_pos + local_pos,
                    "embedding_index": index,
                    "gathered_row": gathered.tolist(),
                    "row_sum_after_scatter": table[index].tolist(),
                }
            )
        global_pos += sample.length
    return table, gather_log, counts


def reference_index_counts(samples: list[Sample]) -> dict[str, dict[int, int]]:
    per_sample: dict[str, dict[int, int]] = {}
    for sample in samples:
        counts: dict[int, int] = {}
        for value in sample.indices.tolist():
            counts[int(value)] = counts.get(int(value), 0) + 1
        per_sample[sample.sample_id] = counts
    return per_sample
