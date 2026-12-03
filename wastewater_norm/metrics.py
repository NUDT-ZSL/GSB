"""Error ledger construction against an independent FP64 reference."""

from __future__ import annotations

from typing import Any

import numpy as np

from .fused import FusedResult, blocked_mean_variance
from .precision import cast_to_precision
from .reference import ReferenceResult, reference_layer_norm_softmax, reference_stats


_RELATIVE_FLOOR = np.float64(1e-30)


def _abs_rel_rows(
    candidate: np.ndarray, baseline: np.ndarray
) -> tuple[np.ndarray, np.ndarray, dict[str, Any], dict[str, Any]]:
    candidate64 = np.asarray(candidate, dtype=np.float64)
    baseline64 = np.asarray(baseline, dtype=np.float64)
    difference = np.abs(candidate64 - baseline64)
    denominator = np.maximum(
        np.maximum(np.abs(candidate64), np.abs(baseline64)), _RELATIVE_FLOOR
    )
    relative = difference / denominator

    max_abs_row = np.max(difference, axis=1)
    max_rel_row = np.max(relative, axis=1)
    abs_flat = int(np.argmax(difference))
    rel_flat = int(np.argmax(relative))
    abs_row, abs_feature = np.unravel_index(abs_flat, difference.shape)
    rel_row, rel_feature = np.unravel_index(rel_flat, relative.shape)

    abs_location = {
        "row": int(abs_row),
        "feature": int(abs_feature),
        "value": float(difference[abs_row, abs_feature]),
    }
    rel_location = {
        "row": int(rel_row),
        "feature": int(rel_feature),
        "value": float(relative[rel_row, rel_feature]),
    }
    return max_abs_row, max_rel_row, abs_location, rel_location


def _row_stats_difference(
    mean: np.ndarray,
    variance: np.ndarray,
    reference_mean: np.ndarray,
    reference_variance: np.ndarray,
) -> dict[str, Any]:
    mean_diff = np.abs(
        np.asarray(mean, dtype=np.float64) - np.asarray(reference_mean, dtype=np.float64)
    )
    var_diff = np.abs(
        np.asarray(variance, dtype=np.float64)
        - np.asarray(reference_variance, dtype=np.float64)
    )
    mean_relative = mean_diff / np.maximum(
        np.abs(np.asarray(reference_mean, dtype=np.float64)), _RELATIVE_FLOOR
    )
    var_relative = var_diff / np.maximum(
        np.abs(np.asarray(reference_variance, dtype=np.float64)), _RELATIVE_FLOOR
    )
    mean_row = int(np.argmax(mean_diff))
    var_row = int(np.argmax(var_diff))
    mean_rel_row = int(np.argmax(mean_relative))
    var_rel_row = int(np.argmax(var_relative))
    return {
        "mean_max_abs_error": float(mean_diff[mean_row]),
        "mean_max_abs_row": mean_row,
        "mean_max_relative_error": float(mean_relative[mean_rel_row]),
        "mean_max_relative_row": mean_rel_row,
        "variance_max_abs_error": float(var_diff[var_row]),
        "variance_max_abs_row": var_row,
        "variance_max_relative_error": float(var_relative[var_rel_row]),
        "variance_max_relative_row": var_rel_row,
        "row_mean_abs_error": mean_diff.tolist(),
        "row_variance_abs_error": var_diff.tolist(),
        "row_mean_relative_error": mean_relative.tolist(),
        "row_variance_relative_error": var_relative.tolist(),
    }


def _stats_tolerance_pass(
    mean: np.ndarray,
    variance: np.ndarray,
    dense_mean: np.ndarray,
    dense_variance: np.ndarray,
    tolerance: dict[str, float],
) -> dict[str, Any]:
    atol = float(tolerance.get("atol", 1e-5))
    rtol = float(tolerance.get("rtol", 1e-6))
    mean_bound = atol + rtol * np.abs(dense_mean)
    variance_bound = atol + rtol * np.abs(dense_variance)
    mean_ok = np.abs(mean - dense_mean) <= mean_bound
    variance_ok = np.abs(variance - dense_variance) <= variance_bound
    failing_rows = np.flatnonzero(~(mean_ok & variance_ok))
    return {
        "atol": atol,
        "rtol": rtol,
        "passed": bool(failing_rows.size == 0),
        "failing_rows": failing_rows.astype(int).tolist(),
        "bound_definition": "abs_error <= atol + rtol * abs(dense_reference)",
    }


def build_error_ledger(
    fused: FusedResult,
    reference: ReferenceResult,
    fp32_fused: FusedResult,
    matrix: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    *,
    eps: float = 1e-5,
    stats_tolerance: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Compare the fused tensor and row statistics element by element."""

    tolerance = stats_tolerance or {"atol": 1e-5, "rtol": 1e-6}
    precision_name = fused.precision
    quantized = cast_to_precision(matrix, precision_name)
    gamma_q = cast_to_precision(gamma, precision_name)
    beta_q = cast_to_precision(beta, precision_name)

    # FP64 dense statistics on the same quantized operands isolate Welford
    # block merging from the impact of storing inputs at low precision.
    precise_mean, precise_variance, _ = reference_stats(quantized)
    stats_diff = _row_stats_difference(
        fused.mean, fused.variance, precise_mean, precise_variance
    )
    stats_tolerance_record = _stats_tolerance_pass(
        fused.mean, fused.variance, precise_mean, precise_variance, tolerance
    )
    whole_row = blocked_mean_variance(
        matrix, int(matrix.shape[1]), precision_name
    )
    whole_row_atol = float(tolerance.get("atol", 1e-5))
    whole_row_rtol = float(tolerance.get("rtol", 1e-6))
    whole_row_mean_bound = whole_row_atol + whole_row_rtol * np.abs(
        whole_row["mean"]
    )
    whole_row_var_bound = whole_row_atol + whole_row_rtol * np.abs(
        whole_row["variance"]
    )
    whole_row_mean_error = np.abs(
        np.asarray(fused.mean, dtype=np.float64) - whole_row["mean"]
    )
    whole_row_var_error = np.abs(
        np.asarray(fused.variance, dtype=np.float64) - whole_row["variance"]
    )
    whole_row_pass = bool(
        np.all(whole_row_mean_error <= whole_row_mean_bound)
        and np.all(whole_row_var_error <= whole_row_var_bound)
    )

    max_abs_row, max_rel_row, abs_location, rel_location = _abs_rel_rows(
        fused.output, reference.output
    )
    difference = np.abs(
        np.asarray(fused.output, dtype=np.float64)
        - np.asarray(reference.output, dtype=np.float64)
    )
    relative = difference / np.maximum(
        np.maximum(
            np.abs(np.asarray(fused.output, dtype=np.float64)),
            np.abs(np.asarray(reference.output, dtype=np.float64)),
        ),
        _RELATIVE_FLOOR,
    )
    block_metrics: list[dict[str, Any]] = []
    for block_index, start in enumerate(
        range(0, fused.output.shape[1], fused.block_size)
    ):
        end = min(start + fused.block_size, fused.output.shape[1])
        block_abs = difference[:, start:end]
        block_rel = relative[:, start:end]
        row_abs, local_abs = np.unravel_index(
            int(np.argmax(block_abs)), block_abs.shape
        )
        row_rel, local_rel = np.unravel_index(
            int(np.argmax(block_rel)), block_rel.shape
        )
        block_metrics.append(
            {
                "block_index": block_index,
                "start": start,
                "end": end,
                "length": end - start,
                "max_abs_error": float(block_abs[row_abs, local_abs]),
                "max_abs_row": int(row_abs),
                "max_abs_feature": int(start + local_abs),
                "max_relative_error": float(block_rel[row_rel, local_rel]),
                "max_relative_row": int(row_rel),
                "max_relative_feature": int(start + local_rel),
            }
        )
    fp32_abs_row, fp32_rel_row, fp32_abs_location, fp32_rel_location = _abs_rel_rows(
        fused.output, fp32_fused.output
    )
    logsumexp_difference = np.abs(
        np.asarray(fused.logsumexp, dtype=np.float64)
        - np.asarray(reference.logsumexp, dtype=np.float64)
    )
    logsumexp_denominator = np.maximum(
        np.maximum(
            np.abs(np.asarray(fused.logsumexp, dtype=np.float64)),
            np.abs(np.asarray(reference.logsumexp, dtype=np.float64)),
        ),
        _RELATIVE_FLOOR,
    )
    logsumexp_relative = logsumexp_difference / logsumexp_denominator

    # Low-precision operand effect: run the same dense FP64 reference over
    # target-precision operands and compare it with the raw-input reference.
    quantized_reference = reference_layer_norm_softmax(
        quantized, gamma_q, beta_q, eps=eps
    )
    operand_abs_row, operand_rel_row, operand_abs_location, _ = _abs_rel_rows(
        quantized_reference.output, reference.output
    )
    stats_merge_output_abs_row, _, stats_merge_output_location, _ = _abs_rel_rows(
        fused.output_unrounded, quantized_reference.output
    )
    final_rounding_abs_row, _, final_rounding_location, _ = _abs_rel_rows(
        fused.output, fused.output_unrounded
    )

    fp32_reference = reference_layer_norm_softmax(matrix, gamma, beta, eps=eps)
    fp32_vs_fp64_abs_row, fp32_vs_fp64_rel_row, fp32_vs_fp64_location, _ = (
        _abs_rel_rows(fp32_fused.output, fp32_reference.output)
    )

    # Fused output location expressed as a feature block for the current run.
    abs_location = dict(abs_location)
    abs_location["block"] = int(abs_location["feature"] // fused.block_size)
    rel_location = dict(rel_location)
    rel_location["block"] = int(rel_location["feature"] // fused.block_size)

    raw_statistics_merge_max = max(
        stats_diff["mean_max_abs_error"], stats_diff["variance_max_abs_error"]
    )
    statistics_merge_max = float(np.max(stats_merge_output_abs_row))
    low_precision_max = max(
        float(np.max(operand_abs_row)),
        float(np.max(final_rounding_abs_row)),
    )
    dominant = (
        "low_precision_rounding"
        if low_precision_max >= statistics_merge_max
        else "statistics_merge"
    )

    inner_products = np.sum(
        np.asarray(fp32_fused.output, dtype=np.float64)
        * np.asarray(fused.output, dtype=np.float64),
        axis=1,
        dtype=np.float64,
    )
    cosine = inner_products / np.maximum(
        np.linalg.norm(fp32_fused.output, axis=1)
        * np.linalg.norm(fused.output, axis=1),
        _RELATIVE_FLOOR,
    )
    pearson: list[float] = []
    for row in range(fused.output.shape[0]):
        left = np.asarray(fp32_fused.output[row], dtype=np.float64)
        right = np.asarray(fused.output[row], dtype=np.float64)
        left_std = float(np.std(left))
        right_std = float(np.std(right))
        if left_std == 0.0 and right_std == 0.0:
            pearson.append(1.0)
        elif left_std == 0.0 or right_std == 0.0:
            pearson.append(0.0)
        else:
            pearson.append(float(np.corrcoef(left, right)[0, 1]))

    return {
        "precision": precision_name,
        "block_size": fused.block_size,
        "shape": [int(fused.output.shape[0]), int(fused.output.shape[1])],
        "comparison": "fused_vs_independent_fp64_reference",
        "max_abs_error": float(max_abs_row.max()),
        "max_relative_error": float(max_rel_row.max()),
        "mean_abs_error": float(
            np.mean(np.abs(fused.output.astype(np.float64) - reference.output))
        ),
        "logsumexp": {
            "fused": np.asarray(fused.logsumexp, dtype=np.float64).tolist(),
            "reference": np.asarray(reference.logsumexp, dtype=np.float64).tolist(),
            "max_abs_error": float(np.max(logsumexp_difference)),
            "max_abs_row": int(np.argmax(logsumexp_difference)),
            "max_relative_error": float(np.max(logsumexp_relative)),
            "max_relative_row": int(np.argmax(logsumexp_relative)),
            "row_abs_error": logsumexp_difference.tolist(),
            "row_relative_error": logsumexp_relative.tolist(),
        },
        "max_abs_location": abs_location,
        "max_abs_error_source": dominant,
        "max_relative_location": rel_location,
        "row_metrics": {
            "row_index": list(range(fused.output.shape[0])),
            "max_abs_error": max_abs_row.tolist(),
            "max_relative_error": max_rel_row.tolist(),
            "fp32_path_max_abs_error": fp32_abs_row.tolist(),
            "fp32_path_max_relative_error": fp32_rel_row.tolist(),
        },
        "block_metrics": block_metrics,
        "row_statistics": {
            "mean_fp32": fused.mean.tolist(),
            "variance_fp32": fused.variance.tolist(),
            "reference_mean_fp64": reference.mean.tolist(),
            "reference_variance_fp64": reference.variance.tolist(),
            **stats_diff,
        },
        "statistics_tolerance": stats_tolerance_record,
        "whole_row_welford_invariance": {
            "reference": "same precision path evaluated with block_size=feature_length",
            "reference_block_size": int(matrix.shape[1]),
            "max_mean_abs_error": float(whole_row_mean_error.max()),
            "max_variance_abs_error": float(whole_row_var_error.max()),
            "max_mean_abs_row": int(np.argmax(whole_row_mean_error)),
            "max_variance_abs_row": int(np.argmax(whole_row_var_error)),
            "atol": whole_row_atol,
            "rtol": whole_row_rtol,
            "passed": whole_row_pass,
        },
        "fp32_path_vs_fp64": {
            "max_abs_error": float(fp32_vs_fp64_abs_row.max()),
            "max_relative_error": float(fp32_vs_fp64_rel_row.max()),
            "max_abs_location": dict(
                fp32_vs_fp64_location,
                block=int(fp32_vs_fp64_location["feature"] // fused.block_size),
            ),
            "row_max_abs_error": fp32_vs_fp64_abs_row.tolist(),
            "row_max_relative_error": fp32_vs_fp64_rel_row.tolist(),
        },
        "target_vs_fp32": {
            "max_abs_error": float(fp32_abs_row.max()),
            "max_relative_error": float(fp32_rel_row.max()),
            "max_abs_location": dict(
                fp32_abs_location,
                block=int(fp32_abs_location["feature"] // fused.block_size),
            ),
            "max_relative_location": dict(
                fp32_rel_location,
                block=int(fp32_rel_location["feature"] // fused.block_size),
            ),
            "row_max_abs_error": fp32_abs_row.tolist(),
            "row_max_relative_error": fp32_rel_row.tolist(),
            "inner_product_per_row": inner_products.tolist(),
            "cosine_similarity_per_row": cosine.tolist(),
            "pearson_correlation_per_row": pearson,
            "inner_product_correlation_per_row": cosine.tolist(),
            "cosine_similarity_min": float(np.min(cosine)),
            "pearson_correlation_min": float(np.min(pearson)),
            "inner_product_correlation_min": float(np.min(cosine)),
        },
        "error_attribution": {
            "statistics_merge_max_abs": float(statistics_merge_max),
            "statistics_merge_raw_max_abs": float(raw_statistics_merge_max),
            "statistics_merge_raw_max_row": int(
                stats_diff["mean_max_abs_row"]
                if stats_diff["mean_max_abs_error"] >= stats_diff["variance_max_abs_error"]
                else stats_diff["variance_max_abs_row"]
            ),
            "statistics_merge_output_max_location": dict(
                stats_merge_output_location,
                block=int(stats_merge_output_location["feature"] // fused.block_size),
            ),
            "low_precision_rounding_max_abs": float(low_precision_max),
            "low_precision_operand_max_abs": float(np.max(operand_abs_row)),
            "low_precision_final_output_rounding_max_abs": float(
                np.max(final_rounding_abs_row)
            ),
            "low_precision_operand_location": dict(
                operand_abs_location,
                block=int(operand_abs_location["feature"] // fused.block_size),
            ),
            "low_precision_final_output_rounding_location": dict(
                final_rounding_location,
                block=int(final_rounding_location["feature"] // fused.block_size),
            ),
            "input_operand_value_max_abs": float(
                np.max(
                    np.abs(
                        np.asarray(quantized, dtype=np.float64)
                        - np.asarray(matrix, dtype=np.float64)
                    )
                )
            ),
            "dominant_source": dominant,
            "classification_rule": (
                "compare output-domain max statistics-merge error against "
                "low-precision operand/output-rounding error; larger is dominant"
            ),
            "target_vs_fp64_row_operand_abs_error": operand_abs_row.tolist(),
            "target_vs_fp64_row_statistics_merge_abs_error": (
                stats_merge_output_abs_row.tolist()
            ),
            "target_vs_fp64_row_final_rounding_abs_error": (
                final_rounding_abs_row.tolist()
            ),
            "target_vs_fp64_row_operand_rel_error": operand_rel_row.tolist(),
        },
        "memory": fused.memory_ledger,
        "block_records": fused.block_records,
    }
