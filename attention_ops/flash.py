"""Chunked K/V attention with online (streaming) softmax.

The algorithm iterates over key/value blocks. For each block it computes only
the (num_queries x block_cols) score block, derives a per-query local row
maximum, updates the running global maximum, rescales the previously
accumulated denominator and output with exp(old_max - new_max), then merges
the current block. The full (N_q x N_kv) score matrix is never allocated.
"""

import numpy as np


def _block_validity(valid_mask, query_indices, block_start, block_end):
    if valid_mask is None:
        return None
    return valid_mask[np.ix_(query_indices, np.arange(block_start, block_end))]


def chunked_attention(
    query,
    key,
    value,
    chunk_size,
    causal=True,
    valid_mask=None,
    scale=None,
):
    """Run block-wise online softmax attention.

    Parameters
    ----------
    query, key, value : np.ndarray
        Q (N_q, d_k), K (N_kv, d_k), V (N_kv, d_v), all of the same dtype.
    chunk_size : int
        Maximum number of key/value columns in one block. The final block may
        be shorter and never contains padding columns.
    causal : bool
        When True, key positions j > i are masked for query row i.
    valid_mask : np.ndarray of bool, optional
        Explicit (N_q, N_kv) mask; True means the score is retained. It is
        intersected with the causal mask.
    scale : float, optional
        Score scaling factor. Defaults to 1/sqrt(d_k), the standard attention
        temperature.

    Returns
    ----------
    dict with output, logsumexp, boundary statistics and block accounting.
    """
    query = np.ascontiguousarray(query)
    key = np.ascontiguousarray(key)
    value = np.ascontiguousarray(value)
    dtype = query.dtype
    n_queries, key_dim = query.shape
    n_kv = key.shape[0]
    value_dim = value.shape[1]
    if scale is None:
        scale = 1.0 / np.sqrt(np.float64(key_dim))
    scale = np.float64(scale)

    running_max = np.full(n_queries, -np.inf, dtype=np.float64)
    denom = np.zeros(n_queries, dtype=np.float64)
    output = np.zeros((n_queries, value_dim), dtype=np.float64)

    query_indices = np.arange(n_queries)
    block_starts = list(range(0, n_kv, int(chunk_size)))
    num_blocks = len(block_starts)
    partial_tail = (n_kv % int(chunk_size)) != 0
    peak_block_elements = 0
    total_score_elements = 0
    peak_block_columns = 0

    for block_start in block_starts:
        block_end = min(block_start + int(chunk_size), n_kv)
        block_columns = block_end - block_start

        # Only the current score block is materialized.
        score_block = np.matmul(query, key[block_start:block_end, :].T)
        score_block = score_block.astype(np.float64, copy=False) * scale

        keep = np.ones((n_queries, block_columns), dtype=bool)
        if causal:
            block_keys = np.arange(block_start, block_end)[None, :]
            keep &= block_keys <= query_indices[:, None]
        explicit = _block_validity(valid_mask, query_indices, block_start, block_end)
        if explicit is not None:
            keep &= explicit

        has_any = keep.any(axis=1)
        masked_block = np.ma.array(score_block, mask=~keep)
        local_max = np.where(
            has_any,
            masked_block.max(axis=1).filled(-np.inf),
            -np.inf,
        )

        new_max = np.maximum(running_max, local_max)
        # For first-valid blocks running_max is -inf; where that happens the
        # existing accumulator is exactly zero, so use a safe zero rescale there.
        update_rows = np.isfinite(running_max)
        safe_old_max = np.where(update_rows, running_max, 0.0)
        safe_new_max = np.where(np.isfinite(new_max), new_max, 0.0)
        rescale = np.where(
            update_rows,
            np.exp(safe_old_max - safe_new_max),
            0.0,
        )

        denom *= rescale
        output *= rescale[:, None]

        finite_new_max = np.isfinite(new_max)
        safe_score = np.where(keep, score_block, 0.0)
        safe_row_max = np.where(finite_new_max, new_max, 0.0)[:, None]
        block_weight = np.exp(
            np.where(keep, safe_score - safe_row_max, 0.0)
        )
        block_weight = np.where(keep & finite_new_max[:, None], block_weight, 0.0)

        denom += block_weight.sum(axis=1)
        output += np.matmul(block_weight, value[block_start:block_end, :])
        running_max = new_max

        peak_block_elements = max(peak_block_elements, block_weight.size)
        peak_block_columns = max(peak_block_columns, block_columns)
        total_score_elements += int(keep.sum())

    finite_rows = np.isfinite(running_max)
    logsumexp = np.where(
        finite_rows,
        running_max + np.log(np.where(finite_rows, denom, 1.0)),
        -np.inf,
    )
    output = np.where(finite_rows[:, None], output / np.where(
        finite_rows, denom, 1.0
    )[:, None], 0.0)

    all_masked_rows = np.where(~finite_rows)[0].astype(np.int64).tolist()
    return {
        "output": output.astype(dtype, copy=False),
        "output_float64": output,
        "logsumexp": logsumexp,
        "running_max": running_max,
        "all_masked_rows": all_masked_rows,
        "boundary_stats": {
            "num_queries": int(n_queries),
            "num_kv_positions": int(n_kv),
            "chunk_size": int(chunk_size),
            "num_blocks": int(num_blocks),
            "tail_block_present": bool(partial_tail),
            "tail_block_columns": int(n_kv - block_starts[-1]) if partial_tail else 0,
            "full_blocks": int(num_blocks - 1 if partial_tail else num_blocks),
            "all_masked_row_count": int(len(all_masked_rows)),
            "all_masked_rows": [int(i) for i in all_masked_rows],
            "causal": bool(causal),
            "explicit_mask_used": bool(valid_mask is not None),
            "padding_columns_mixed": False,
        },
        "block_accounting": {
            "peak_score_block_shape": [int(n_queries), int(peak_block_columns)],
            "peak_block_score_elements": int(peak_block_elements),
            "valid_score_elements_reduced": int(total_score_elements),
            "full_score_matrix_elements_materialized": False,
        },
    }
