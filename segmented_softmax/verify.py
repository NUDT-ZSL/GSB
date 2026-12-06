"""Read-back verification for structured audit reports."""

from __future__ import annotations

import math
from typing import Any, Mapping

import numpy as np

from .config import validate_config
from .kernel import segment_ranges
from .report import (
    build_report,
    matrix_digest,
    matrix_from_report,
)
from .synth import generate_sample


def _leaf_compare(
    actual: Any,
    expected: Any,
    path: str,
    atol: float,
    rtol: float,
    differences: list[dict[str, Any]],
    stats: dict[str, int],
) -> None:
    stats["leaf_fields_checked"] += 1
    if isinstance(expected, Mapping) and isinstance(actual, Mapping):
        expected_keys = set(expected)
        actual_keys = set(actual)
        if expected_keys != actual_keys:
            differences.append(
                {
                    "path": path,
                    "kind": "key_set_mismatch",
                    "missing": sorted(expected_keys - actual_keys),
                    "unexpected": sorted(actual_keys - expected_keys),
                }
            )
            return
        for key in sorted(expected_keys, key=str):
            _leaf_compare(
                actual[key],
                expected[key],
                f"{path}.{key}",
                atol,
                rtol,
                differences,
                stats,
            )
        return
    if isinstance(expected, list) and isinstance(actual, list):
        if len(expected) != len(actual):
            differences.append(
                {
                    "path": path,
                    "kind": "list_length_mismatch",
                    "expected_length": len(expected),
                    "actual_length": len(actual),
                }
            )
            return
        for index, (actual_item, expected_item) in enumerate(
            zip(actual, expected)
        ):
            _leaf_compare(
                actual_item,
                expected_item,
                f"{path}[{index}]",
                atol,
                rtol,
                differences,
                stats,
            )
        return
    if isinstance(expected, bool) or isinstance(actual, bool):
        if actual != expected:
            differences.append(
                {
                    "path": path,
                    "kind": "boolean_mismatch",
                    "expected": expected,
                    "actual": actual,
                }
            )
        return
    if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
        if not math.isclose(
            float(actual),
            float(expected),
            rel_tol=rtol,
            abs_tol=atol,
        ):
            differences.append(
                {
                    "path": path,
                    "kind": "number_mismatch",
                    "expected": expected,
                    "actual": actual,
                    "absolute_difference": abs(float(actual) - float(expected)),
                }
            )
        return
    if actual != expected:
        differences.append(
            {
                "path": path,
                "kind": "value_mismatch",
                "expected": expected,
                "actual": actual,
            }
        )


def _verify_boundaries(report: Mapping[str, Any]) -> tuple[bool, list[str]]:
    errors: list[str] = []
    columns = int(report["sample"]["matrix_shape"][1])
    for run in report["runs"]:
        expected = segment_ranges(columns, int(run["segment_length"]))
        for row in run["row_ledger"]:
            boundaries = row["segment_boundaries"]
            if boundaries[0][0] != 0 or boundaries[-1][1] != columns:
                errors.append(
                    f"run {run['segment_length']} row {row['row_index']} "
                    "does not cover the full row"
                )
                continue
            for boundary in boundaries:
                if boundary[1] <= boundary[0]:
                    errors.append(
                        f"run {run['segment_length']} row {row['row_index']} "
                        "contains an empty segment"
                    )
            if [list(item) for item in boundaries] != [
                [start, end] for start, end in expected
            ]:
                errors.append(
                    f"run {run['segment_length']} row {row['row_index']} "
                    "boundaries differ from segment length"
                )
    return not errors, errors


def verify_report_data(report: Mapping[str, Any]) -> dict[str, Any]:
    """Recompute the report from the embedded config/sample and compare fields."""

    checks: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    stats = {"leaf_fields_checked": 0}

    schema_ok = (
        report.get("schema_version") == "1.0"
        and report.get("report_kind") == "deep_sea_segmented_softmax_audit"
    )
    checks.append({"name": "schema", "passed": schema_ok})
    if not schema_ok:
        return {
            "valid": False,
            "checks": checks,
            "differences": differences,
            "leaf_fields_checked": 0,
        }

    config = report["config"]
    try:
        validate_config(config)
        checks.append({"name": "embedded_config_valid", "passed": True})
    except Exception as exc:  # noqa: BLE001 - report must expose validation error
        checks.append(
            {
                "name": "embedded_config_valid",
                "passed": False,
                "error": str(exc),
            }
        )
        return {
            "valid": False,
            "checks": checks,
            "differences": differences,
            "leaf_fields_checked": 0,
        }

    reconstructed = matrix_from_report(report["sample"]["matrix"])
    generated, _ = generate_sample(config)
    same_matrix = bool(
        reconstructed.shape == generated.shape
        and np.allclose(
            reconstructed,
            generated,
            rtol=0.0,
            atol=0.0,
            equal_nan=True,
        )
    )
    digest_ok = matrix_digest(reconstructed) == report["sample"][
        "matrix_digest_sha256"
    ]
    checks.append(
        {
            "name": "sample_reproducible_from_seed",
            "passed": same_matrix and digest_ok,
        }
    )

    boundaries_ok, boundary_errors = _verify_boundaries(report)
    checks.append(
        {
            "name": "segment_boundaries_cover_rows",
            "passed": boundaries_ok,
            "errors": boundary_errors,
        }
    )

    finite_ok = True
    nonzero_ok = True
    for run in report["runs"]:
        probabilities = np.asarray(run["probabilities"], dtype=np.float64)
        if not np.all(np.isfinite(probabilities)):
            finite_ok = False
        row_sums = np.sum(probabilities, axis=1)
        if np.any(row_sums <= 0.0):
            nonzero_ok = False
    checks.append({"name": "finite_probabilities", "passed": finite_ok})
    checks.append(
        {"name": "no_all_zero_probability_rows", "passed": nonzero_ok}
    )

    recomputed = build_report(config, reconstructed)
    tolerance = config["tolerance"]
    _leaf_compare(
        report,
        recomputed,
        "$",
        atol=max(float(tolerance["absolute"]) * 1e-6, 1e-12),
        rtol=max(float(tolerance["relative"]) * 1e-6, 1e-12),
        differences=differences,
        stats=stats,
    )
    checks.append(
        {
            "name": "field_by_field_recompute",
            "passed": not differences,
            "difference_count": len(differences),
        }
    )

    acceptance = report.get("acceptance", {})
    checks.append(
        {
            "name": "embedded_acceptance_overall_pass",
            "passed": bool(acceptance.get("overall_pass", False)),
        }
    )
    valid = all(check["passed"] for check in checks)
    return {
        "valid": valid,
        "checks": checks,
        "differences": differences[:100],
        "difference_count": len(differences),
        "leaf_fields_checked": stats["leaf_fields_checked"],
    }
