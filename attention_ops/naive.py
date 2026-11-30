"""Independent float64 naive attention reference.

This implementation deliberately materializes the complete score matrix and
uses row-max subtraction before exp, i.e. the conventional numerically stable
softmax. It is intentionally independent of the chunked path and always runs
in float64, serving as the acceptance reference.
"""

import numpy as np


def naive_attention(query, key, value, causal=True, valid_mask=None, scale=None):
    """Compute reference attention using a full score matrix in float64."""
    query64 = np.asarray(query, dtype=np.float64)
    key64 = np.asarray(key, dtype=np.float64)
    value64 = np.asarray(value, dtype=np.float64)
    n_queries, key_dim = query64.shape
    n_kv = key64.shape[0]
    if scale is None:
        scale = 1.0 / np.sqrt(np.float64(key_dim))

    # Full score materialization: this is the memory behavior being benchmarked.
    scores = np.matmul(query64, key64.T) * np.float64(scale)

    keep = np.ones((n_queries, n_kv), dtype=bool)
    if causal:
        query_index = np.arange(n_queries)[:, None]
        key_index = np.arange(n_kv)[None, :]
        keep &= key_index <= query_index
    if valid_mask is not None:
        keep &= np.asarray(valid_mask, dtype=bool)

    safe_scores = np.where(keep, scores, -np.inf)
    row_has_valid = keep.any(axis=1)
    row_max = np.where(
        row_has_valid,
        np.max(np.where(keep, safe_scores, -np.inf), axis=1),
        -np.inf,
    )

    shifted = np.where(
        row_has_valid[:, None],
        safe_scores - np.where(row_has_valid, row_max, 0.0)[:, None],
        -np.inf,
    )
    weights = np.where(keep, np.exp(np.where(keep, shifted, 0.0)), 0.0)
    denom = weights.sum(axis=1)

    output = np.where(
        row_has_valid[:, None],
        np.matmul(weights, value64) / np.where(row_has_valid, denom, 1.0)[:, None],
        0.0,
    )
    logsumexp = np.where(
        row_has_valid,
        row_max + np.log(np.where(row_has_valid, denom, 1.0)),
        -np.inf,
    )

    return {
        "output": output,
        "logsumexp": logsumexp,
        "row_max": row_max,
        "weights": weights,
        "scores_shape": list(scores.shape),
        "full_score_matrix_elements": int(scores.size),
        "all_masked_rows": np.where(~row_has_valid)[0].astype(np.int64).tolist(),
        "chunk_size": None,
        "causal": bool(causal),
        "explicit_mask_used": bool(valid_mask is not None),
        "precision": "float64",
    }
