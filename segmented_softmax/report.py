"""Structured report construction, persistence, and matrix comparison."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .kernel import run_segmented_softmax, segment_ranges
from .reference import reference_softmax_fp32
from .synth import generate_sample


def matrix_to_json_safe(matrix: np.ndarray) -> list[list[float | None]]:
    """Convert a numeric matrix to strict JSON values; non-finite becomes null."""

    source = np.asarray(matrix)
    safe: list[list[float | None]] = []
    for row in source:
        safe_row: list[float | None] = []
        for value in row:
            number = float(value)
            safe_row.append(number if math.isfinite(number) else None)
        safe.append(safe_row)
    return safe


def matrix_from_report(payload: list[list[float | None]]) -> np.ndarray:
    """Reconstruct a float32 matrix from strict JSON values."""

    return np.asarray(
        [
            [
                np.nan if value is None else float(value)
                for value in row
            ]
            for row in payload
        ],
        dtype=np.float32,
    )


def matrix_digest(matrix: np.ndarray) -> str:
    """Stable digest of a float32 feature matrix including NaN payloads."""

    normalized = np.asarray(matrix, dtype=np.float32)
    nan_mask = np.isnan(normalized)
    replacement = np.zeros_like(normalized, dtype=np.float32)
    normalized = np.where(nan_mask, replacement, normalized)
    digest = hashlib.sha256()
    digest.update(np.asarray(normalized.shape, dtype=np.int64).tobytes())
    digest.update(normalized.tobytes(order="C"))
    digest.update(np.asarray(nan_mask, dtype=np.uint8).tobytes(order="C"))
    return digest.hexdigest()


def compare_probability_matrices(
    candidate: np.ndarray,
    reference: np.ndarray,
    tolerance: Mapping[str, Any],
) -> dict[str, Any]:
    """Elementwise comparison with per-time-row mismatch provenance."""

    candidate_array = np.asarray(candidate, dtype=np.float64)
    reference_array = np.asarray(reference, dtype=np.float64)
    if candidate_array.shape != reference_array.shape:
        raise ValueError(
            f"probability shapes differ: {candidate_array.shape} vs "
            f"{reference_array.shape}"
        )
    atol = float(tolerance["absolute"])
    rtol = float(tolerance["relative"])
    absolute_error = np.abs(candidate_array - reference_array)
    denominator = np.maximum(
        np.abs(candidate_array),
        np.abs(reference_array),
    )
    denominator = np.maximum(denominator, np.finfo(np.float64).tiny)
    relative_error = absolute_error / denominator
    close = np.isclose(
        candidate_array,
        reference_array,
        rtol=rtol,
        atol=atol,
        equal_nan=False,
    )

    row_comparisons: list[dict[str, Any]] = []
    difference_items: list[dict[str, Any]] = []
    for row_index in range(candidate_array.shape[0]):
        row_close = bool(np.all(close[row_index, :]))
        row_record = {
            "row_index": row_index,
            "max_absolute_difference": float(
                np.max(absolute_error[row_index, :])
            ),
            "max_relative_difference": float(
                np.max(relative_error[row_index, :])
            ),
            "within_tolerance": row_close,
        }
        row_comparisons.append(row_record)
        if not row_close:
            mismatched_columns = [
                int(column)
                for column in np.flatnonzero(~close[row_index, :])
            ]
            difference_items.append(
                {
                    "row_index": row_index,
                    "mismatched_columns": mismatched_columns,
                    "max_absolute_difference": row_record[
                        "max_absolute_difference"
                    ],
                    "max_relative_difference": row_record[
                        "max_relative_difference"
                    ],
                }
            )

    return {
        "max_absolute_error": float(np.max(absolute_error)),
        "max_relative_error": float(np.max(relative_error)),
        "within_tolerance": bool(np.all(close)),
        "mismatched_time_indices": [
            int(item["row_index"]) for item in difference_items
        ],
        "mismatch_count": len(difference_items),
        "row_comparisons": row_comparisons,
        "difference_items": difference_items,
        "tolerance": {"absolute": atol, "relative": rtol},
    }


def _check_boundaries_cover_rows(runs: list[Mapping[str, Any]]) -> bool:
    for run in runs:
        columns = int(run["shape"][1])
        expected = segment_ranges(columns, int(run["segment_length"]))
        for row in run["row_ledger"]:
            boundaries = row["segment_boundaries"]
            if len(boundaries) != len(expected):
                return False
            if boundaries[0][0] != 0 or boundaries[-1][1] != columns:
                return False
            for index, (boundary, target) in enumerate(zip(boundaries, expected)):
                if [int(boundary[0]), int(boundary[1])] != [
                    int(target[0]),
                    int(target[1]),
                ]:
                    return False
                if index < len(expected) - 1:
                    if boundary[1] - boundary[0] != int(run["segment_length"]):
                        return False
    return True


def build_report(
    config: Mapping[str, Any],
    features: np.ndarray | None = None,
    sample_metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the complete deterministic report for one configuration."""

    if features is None or sample_metadata is None:
        generated, generated_metadata = generate_sample(config)
        if features is None:
            features = generated
        if sample_metadata is None:
            sample_metadata = generated_metadata
    matrix = np.asarray(features, dtype=np.float32)
    metadata = dict(sample_metadata)

    run_records: list[dict[str, Any]] = []
    for segment_length in config["segment_lengths"]:
        run = run_segmented_softmax(matrix, int(segment_length), config)
        run_records.append(run)

    primary_run = next(
        run
        for run in run_records
        if int(run["segment_length"]) == int(config["primary_segment_length"])
    )
    reference = reference_softmax_fp32(
        matrix,
        np.asarray(primary_run["probabilities"], dtype=np.float64),
        config,
    )

    reference_comparisons: list[dict[str, Any]] = []
    for run in run_records:
        comparison = compare_probability_matrices(
            np.asarray(run["probabilities"]),
            np.asarray(reference["probabilities"]),
            config["tolerance"],
        )
        comparison["segment_length"] = int(run["segment_length"])
        reference_comparisons.append(comparison)

    primary_probabilities = np.asarray(primary_run["probabilities"])
    cross_row_comparisons: list[dict[str, Any]] = []
    cross_difference_items: list[dict[str, Any]] = []
    cross_max_abs = 0.0
    cross_max_rel = 0.0
    for run in run_records:
        comparison = compare_probability_matrices(
            np.asarray(run["probabilities"]),
            primary_probabilities,
            config["tolerance"],
        )
        cross_max_abs = max(cross_max_abs, comparison["max_absolute_error"])
        cross_max_rel = max(cross_max_rel, comparison["max_relative_error"])
        for row in comparison["row_comparisons"]:
            cross_row_comparisons.append(
                {
                    "segment_length": int(run["segment_length"]),
                    **row,
                }
            )
        for item in comparison["difference_items"]:
            cross_difference_items.append(
                {
                    "segment_length": int(run["segment_length"]),
                    **item,
                }
            )

    saturation_overflow = sum(
        int(run["saturation"]["overflow_count"]) for run in run_records
    )
    saturation_underflow = sum(
        int(run["saturation"]["underflow_count"]) for run in run_records
    )
    all_invalid_rows = {
        (int(run["segment_length"]), int(row))
        for run in run_records
        for row in run["all_invalid_rows"]
    }
    nan_rows_handled = True
    for run in run_records:
        for row in run["row_ledger"]:
            if row["all_invalid"]:
                if not row["all_probabilities_finite"]:
                    nan_rows_handled = False
                if not row["no_all_zero_probabilities"]:
                    nan_rows_handled = False
                if max(row["probabilities"]) - min(row["probabilities"]) > 1e-12:
                    nan_rows_handled = False

    finite_probabilities = all(
        bool(run["all_probabilities_finite"]) for run in run_records
    )
    nonzero_rows = all(
        bool(run["all_rows_have_nonzero_probability"]) for run in run_records
    )
    reference_ok = all(
        bool(comparison["within_tolerance"])
        for comparison in reference_comparisons
    )
    cross_ok = not cross_difference_items
    boundaries_ok = _check_boundaries_cover_rows(run_records)

    sample_payload = {
        **metadata,
        "matrix": matrix_to_json_safe(matrix),
        "matrix_dtype": "float32",
        "matrix_shape": [int(matrix.shape[0]), int(matrix.shape[1])],
        "matrix_digest_sha256": matrix_digest(matrix),
    }
    report = {
        "schema_version": "1.0",
        "report_kind": "deep_sea_segmented_softmax_audit",
        "deterministic_report": True,
        "config": dict(config),
        "config_snapshot": {
            "random_seed": int(config["random_seed"]),
            "primary_segment_length": int(config["primary_segment_length"]),
            "segment_lengths": [int(length) for length in config["segment_lengths"]],
            "overflow_policy": dict(config["overflow_policy"]),
            "nan_policy": dict(config["nan_policy"]),
            "tolerance": dict(config["tolerance"]),
        },
        "sample": sample_payload,
        "primary_segment_length": int(config["primary_segment_length"]),
        "runs": run_records,
        "primary_run": primary_run,
        "independent_fp32_reference": reference,
        "reference_comparisons": reference_comparisons,
        "cross_config_consistency": {
            "primary_segment_length": int(config["primary_segment_length"]),
            "compared_segment_lengths": [
                int(run["segment_length"]) for run in run_records
            ],
            "row_comparisons": cross_row_comparisons,
            "difference_items": cross_difference_items,
            "max_absolute_difference": cross_max_abs,
            "max_relative_difference": cross_max_rel,
            "all_within_tolerance": cross_ok,
        },
        "acceptance": {
            "segment_boundaries_cover_every_row": boundaries_ok,
            "probabilities_finite": finite_probabilities,
            "no_all_zero_probability_rows": nonzero_rows,
            "fp32_reference_within_tolerance": reference_ok,
            "cross_segment_probabilities_within_tolerance": cross_ok,
            "saturation_has_overflow_and_underflow_causes": (
                saturation_overflow > 0 and saturation_underflow > 0
            ),
            "nan_and_all_invalid_rows_handled_finitely": nan_rows_handled,
            "all_invalid_row_count_by_segment_length": sorted(
                [
                    {"segment_length": length, "row_index": row}
                    for length, row in all_invalid_rows
                ],
                key=lambda item: (item["segment_length"], item["row_index"]),
            ),
            "overall_pass": bool(
                boundaries_ok
                and finite_probabilities
                and nonzero_rows
                and reference_ok
                and cross_ok
                and saturation_overflow > 0
                and saturation_underflow > 0
                and nan_rows_handled
            ),
        },
    }
    return report


def write_report(report: Mapping[str, Any], path: str | Path) -> Path:
    """Write strict JSON atomically."""

    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(
            report,
            handle,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
        )
        handle.write("\n")
    temporary.replace(target)
    return target


def load_report(path: str | Path) -> dict[str, Any]:
    """Read and return a strict JSON report."""

    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)
