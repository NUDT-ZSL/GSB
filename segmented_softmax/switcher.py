"""Segment-length configuration switching with automatic consistency rerun."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .config import ConfigError, load_config, save_config, validate_config
from .report import (
    build_report,
    compare_probability_matrices,
    load_report,
    write_report,
)


def _flatten(value: Any, prefix: str = "") -> dict[str, Any]:
    if isinstance(value, Mapping):
        flattened: dict[str, Any] = {}
        for key, child in value.items():
            child_prefix = f"{prefix}.{key}" if prefix else str(key)
            flattened.update(_flatten(child, child_prefix))
        return flattened
    return {prefix: value}


def diff_configs(
    previous: Mapping[str, Any], current: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Return a field-level configuration difference list."""

    old = _flatten(previous)
    new = _flatten(current)
    items: list[dict[str, Any]] = []
    for key in sorted(set(old) | set(new)):
        if old.get(key) != new.get(key):
            items.append(
                {
                    "field": key,
                    "before": old.get(key),
                    "after": new.get(key),
                }
            )
    return items


def validate_new_segment_length(
    config: Mapping[str, Any], segment_length: Any
) -> int:
    """Validate positivity and row-width coverage before touching config."""

    if (
        isinstance(segment_length, bool)
        or not isinstance(segment_length, int)
        or segment_length < 1
    ):
        raise ConfigError("new segment length must be a positive integer")
    columns = int(config["feature_shape"]["columns"])
    if segment_length > columns:
        raise ConfigError(
            f"new segment length {segment_length} does not cover row width "
            f"{columns}"
        )
    return segment_length


def _primary_run(report: Mapping[str, Any]) -> Mapping[str, Any]:
    primary_length = int(report["primary_segment_length"])
    for run in report["runs"]:
        if int(run["segment_length"]) == primary_length:
            return run
    raise ValueError(f"report has no primary run for length {primary_length}")


def _ledger_differences(
    previous_report: Mapping[str, Any],
    current_report: Mapping[str, Any],
) -> list[dict[str, Any]]:
    old_run = _primary_run(previous_report)
    new_run = _primary_run(current_report)
    differences: list[dict[str, Any]] = []
    if [
        int(run["segment_length"]) for run in previous_report["runs"]
    ] != [int(run["segment_length"]) for run in current_report["runs"]]:
        differences.append(
            {
                "kind": "run_set_changed",
                "before_segment_lengths": [
                    int(run["segment_length"])
                    for run in previous_report["runs"]
                ],
                "after_segment_lengths": [
                    int(run["segment_length"])
                    for run in current_report["runs"]
                ],
            }
        )
    for old_row, new_row in zip(
        old_run["row_ledger"], new_run["row_ledger"]
    ):
        before = {
            "segment_boundaries": old_row["segment_boundaries"],
            "row_max_value": old_row["row_max_value"],
            "normalization_denominator": old_row[
                "normalization_denominator"
            ],
            "logsumexp": old_row["logsumexp"],
            "saturation_overflow_count": old_row["saturation"][
                "overflow_count"
            ],
            "saturation_underflow_count": old_row["saturation"][
                "underflow_count"
            ],
        }
        after = {
            "segment_boundaries": new_row["segment_boundaries"],
            "row_max_value": new_row["row_max_value"],
            "normalization_denominator": new_row[
                "normalization_denominator"
            ],
            "logsumexp": new_row["logsumexp"],
            "saturation_overflow_count": new_row["saturation"][
                "overflow_count"
            ],
            "saturation_underflow_count": new_row["saturation"][
                "underflow_count"
            ],
        }
        if before != after:
            differences.append(
                {
                    "kind": "row_ledger_changed",
                    "row_index": int(new_row["row_index"]),
                    "before": before,
                    "after": after,
                }
            )
    return differences


def switch_segment_length(
    config_path: str | Path,
    segment_length: int,
    report_path: str | Path,
    diff_output_path: str | Path,
) -> dict[str, Any]:
    """Validate, write, rerun, and compare a primary segment-length switch."""

    config_target = Path(config_path)
    report_target = Path(report_path)
    diff_target = Path(diff_output_path)
    previous_config = load_config(config_target)
    validated_length = validate_new_segment_length(
        previous_config, segment_length
    )

    previous_report: dict[str, Any] | None = None
    previous_report_source = "in_memory_baseline"
    if report_target.exists():
        previous_report = load_report(report_target)
        previous_report_source = str(report_target)
    else:
        previous_report = build_report(previous_config)

    current_config = copy.deepcopy(previous_config)
    current_config["primary_segment_length"] = validated_length
    if validated_length not in current_config["segment_lengths"]:
        current_config["segment_lengths"] = sorted(
            [*current_config["segment_lengths"], validated_length]
        )
    validate_config(current_config)

    save_config(current_config, config_target)
    current_report = build_report(current_config)
    write_report(current_report, report_target)

    old_probabilities = np.asarray(
        _primary_run(previous_report)["probabilities"], dtype=np.float64
    )
    new_probabilities = np.asarray(
        _primary_run(current_report)["probabilities"], dtype=np.float64
    )
    probability_comparison = compare_probability_matrices(
        new_probabilities,
        old_probabilities,
        current_config["tolerance"],
    )
    probability_comparison["segment_length_before"] = int(
        previous_config["primary_segment_length"]
    )
    probability_comparison["segment_length_after"] = validated_length

    old_reference_ok = bool(
        previous_report["acceptance"].get("fp32_reference_within_tolerance", False)
    )
    config_differences = diff_configs(previous_config, current_config)
    ledger_differences = _ledger_differences(
        previous_report, current_report
    )
    difference_report = {
        "schema_version": "1.0",
        "report_kind": "segment_length_switch_diff",
        "previous_report_source": previous_report_source,
        "config_path": str(config_target),
        "report_path": str(report_target),
        "validated_new_segment_length": validated_length,
        "config_differences": config_differences,
        "result_differences": {
            "row_probability_comparison": probability_comparison,
            "difference_items": probability_comparison["difference_items"],
            "row_ledger_differences": ledger_differences,
            "reference_status": {
                "before_within_tolerance": old_reference_ok,
                "after_within_tolerance": bool(
                    current_report["acceptance"].get(
                        "fp32_reference_within_tolerance", False
                    )
                ),
            },
            "cross_segment_consistency_after": current_report[
                "cross_config_consistency"
            ]["all_within_tolerance"],
        },
        "all_probabilities_within_tolerance": bool(
            probability_comparison["within_tolerance"]
        ),
        "rerun_report_overall_pass": bool(
            current_report["acceptance"]["overall_pass"]
        ),
    }
    diff_target.parent.mkdir(parents=True, exist_ok=True)
    with diff_target.open("w", encoding="utf-8") as handle:
        json.dump(
            difference_report,
            handle,
            ensure_ascii=False,
            allow_nan=False,
            indent=2,
        )
        handle.write("\n")
    return difference_report
