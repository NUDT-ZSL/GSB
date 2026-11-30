"""Error measurement, timing and candidate chunk-size comparison."""

import time

import numpy as np

from .flash import chunked_attention


def _max_location(matrix):
    flat_index = int(np.argmax(matrix))
    row, col = np.unravel_index(flat_index, matrix.shape)
    return int(row), int(col), flat_index


def compare_outputs(chunk_result, reference, dtype_name):
    """Compare chunked output/logsumexp against the float64 naive reference."""
    chunk_output = np.asarray(chunk_result["output"], dtype=np.float64)
    reference_output = np.asarray(reference["output"], dtype=np.float64)
    abs_error = np.abs(chunk_output - reference_output)
    max_abs_row, max_abs_col, flat = _max_location(abs_error)

    reference_magnitude = np.maximum(np.abs(reference_output), np.finfo(np.float64).eps)
    relative_error = abs_error / reference_magnitude
    max_rel_row, max_rel_col, _ = _max_location(relative_error)

    chunk_lse = np.asarray(chunk_result["logsumexp"], dtype=np.float64)
    reference_lse = np.asarray(reference["logsumexp"], dtype=np.float64)
    finite_lse = np.isfinite(reference_lse)
    lse_abs_error = np.zeros_like(reference_lse)
    if finite_lse.any():
        lse_abs_error[finite_lse] = np.abs(
            chunk_lse[finite_lse] - reference_lse[finite_lse]
        )
    if finite_lse.any():
        lse_index = int(np.argmax(lse_abs_error))
        lse_report = {
            "max_abs_error": float(lse_abs_error.max()),
            "location_row": lse_index,
            "chunk_value": float(chunk_lse[lse_index]),
            "reference_value": float(reference_lse[lse_index]),
        }
    else:
        lse_report = {
            "max_abs_error": 0.0,
            "location_row": None,
            "chunk_value": None,
            "reference_value": None,
        }

    neg_inf_match = bool(
        np.array_equal(
            np.isneginf(chunk_lse), np.isneginf(reference_lse)
        )
    )
    tolerance = 1e-10 if dtype_name == "float64" else 1e-5
    return {
        "max_abs_error": float(abs_error.max()),
        "max_abs_error_location": {
            "row": max_abs_row,
            "col": max_abs_col,
            "flat_index": flat,
            "chunk_value": float(chunk_output[max_abs_row, max_abs_col]),
            "reference_value": float(reference_output[max_abs_row, max_abs_col]),
        },
        "max_relative_error": float(relative_error.max()),
        "max_relative_error_location": {
            "row": max_rel_row,
            "col": max_rel_col,
        },
        "mean_abs_error": float(abs_error.mean()),
        "all_elements_within_tolerance": bool(np.all(abs_error <= tolerance)),
        "acceptance_tolerance": tolerance,
        "logsumexp": lse_report,
        "logsumexp_neg_infinity_match": neg_inf_match,
        "compared_elements": int(abs_error.size),
    }


def _median_time_ms(run_callable, repeats):
    timings = []
    for _ in range(repeats):
        start = time.perf_counter()
        run_callable()
        timings.append((time.perf_counter() - start) * 1000.0)
    return float(np.median(timings)), [float(value) for value in timings]


def run_chunk_sweep(
    query,
    key,
    value,
    candidate_chunks,
    reference,
    causal,
    valid_mask=None,
    scale=None,
    repeats=5,
):
    """Execute every candidate chunk size and build the trade-off table."""
    dtype = query.dtype
    n_queries, key_dim = query.shape
    n_kv = key.shape[0]
    rows = []

    for chunk_size in candidate_chunks:
        result = chunked_attention(
            query,
            key,
            value,
            chunk_size=int(chunk_size),
            causal=causal,
            valid_mask=valid_mask,
            scale=scale,
        )
        median_ms, all_ms = _median_time_ms(
            lambda cs=int(chunk_size): chunked_attention(
                query,
                key,
                value,
                chunk_size=cs,
                causal=causal,
                valid_mask=valid_mask,
                scale=scale,
            ),
            repeats=repeats,
        )
        error = compare_outputs(result, reference, dtype.name)
        peak_columns = min(int(chunk_size), n_kv)
        peak_score_elements = n_queries * peak_columns
        peak_value_elements = n_queries * value.shape[1]
        rows.append(
            {
                "chunk_size": int(chunk_size),
                "num_blocks": result["boundary_stats"]["num_blocks"],
                "tail_block_present": result["boundary_stats"]["tail_block_present"],
                "tail_block_columns": result["boundary_stats"]["tail_block_columns"],
                "peak_block_score_shape": [n_queries, peak_columns],
                "peak_block_score_elements": int(peak_score_elements),
                "peak_block_weight_elements": int(peak_score_elements),
                "peak_block_output_elements": int(peak_value_elements),
                "peak_block_total_element_estimate": int(
                    peak_score_elements + peak_score_elements + peak_value_elements
                ),
                "full_score_matrix_elements": int(n_queries * n_kv),
                "score_memory_saving_ratio": float(
                    1.0 - peak_score_elements / (n_queries * n_kv)
                ),
                "median_elapsed_ms": median_ms,
                "elapsed_ms_samples": all_ms,
                "throughput_queries_per_second": float(n_queries / (median_ms / 1000.0)),
                "max_abs_error": error["max_abs_error"],
                "max_relative_error": error["max_relative_error"],
                "within_tolerance": error["all_elements_within_tolerance"],
                "all_masked_row_count": result["boundary_stats"]["all_masked_row_count"],
            }
        )

    # Error first: smallest maximum absolute error, then fastest median time.
    recommended = min(rows, key=lambda row: (row["max_abs_error"], row["median_elapsed_ms"]))
    return {
        "candidate_chunk_sizes": [int(value) for value in candidate_chunks],
        "timing_repeats": int(repeats),
        "recommendation_policy": "minimize max_abs_error first, then median_elapsed_ms",
        "recommended_chunk_size": int(recommended["chunk_size"]),
        "recommended_reason": (
            f"chunk_size={recommended['chunk_size']} has the smallest maximum "
            f"absolute error ({recommended['max_abs_error']:.3e}) and the best "
            "median time among ties."
        ),
        "rows": rows,
    }
