"""Independent calibration/interval audit path.

This module intentionally does not import sorting_pipeline.modeling,
sorting_pipeline.calibration, or sorting_pipeline.rejection. It reconstructs
calibration and conformal intervals from immutable CSV inputs and the config.
"""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.isotonic import IsotonicRegression


def load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def read_rows(path: Path) -> list[dict[str, str]]:
    import csv

    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def write_rows(path: Path, rows: list[dict[str, Any]], fieldnames: list[str]) -> None:
    import csv

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fieldnames, extrasaction="ignore", lineterminator="\n"
        )
        writer.writeheader()
        for row in rows:
            output: dict[str, Any] = {}
            for field in fieldnames:
                value = row.get(field, "")
                if isinstance(value, float):
                    output[field] = f"{value:.12f}"
                elif isinstance(value, bool):
                    output[field] = "true" if value else "false"
                else:
                    output[field] = value
            writer.writerow(output)


def fit_and_apply(
    x: np.ndarray,
    y: np.ndarray,
    new_x: np.ndarray,
    n_classes: int,
    out_of_bounds: str,
) -> np.ndarray:
    calibrated = np.empty((new_x.shape[0], n_classes), dtype=float)
    for class_index in range(n_classes):
        regressor = IsotonicRegression(
            y_min=0.0,
            y_max=1.0,
            increasing=True,
            out_of_bounds=out_of_bounds,
        )
        regressor.fit(x[:, class_index], (y == class_index).astype(float))
        calibrated[:, class_index] = regressor.predict(new_x[:, class_index])
    calibrated = np.clip(calibrated, 0.0, 1.0)
    row_sum = calibrated.sum(axis=1, keepdims=True)
    empty = row_sum[:, 0] <= 1.0e-15
    if np.any(empty):
        calibrated[empty, :] = 1.0 / n_classes
        row_sum[empty, 0] = 1.0
    return calibrated / row_sum


def recompute(
    config: dict[str, Any],
    output_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
    labels = list(config["data"]["class_order"])
    target_coverage = float(config["calibration"]["target_coverage"])
    out_of_bounds = str(config["calibration"].get("isotonic_out_of_bounds", "clip"))
    n_classes = len(labels)
    probability_rows = read_rows(output_dir / "probability_table.csv")
    main_rows = read_rows(output_dir / "calibration_interval_table.csv")
    divergence_rows = read_rows(output_dir / "divergence.csv")
    main_by_id = {row["component_id"]: row for row in main_rows}
    probability_by_id = {row["component_id"]: row for row in probability_rows}
    divergence_by_id = {row["component_id"]: row for row in divergence_rows}
    mondrian_bins = [
        float(value)
        for value in config["calibration"].get("mondrian_divergence_bins", [])
    ]
    minimum_group_samples = int(
        config["calibration"].get("minimum_mondrian_group_samples", 8)
    )

    ordered_ids = [row["component_id"] for row in probability_rows]
    x_all = np.asarray(
        [
            [float(probability_by_id[component_id][f"p_ensemble_{label}"]) for label in labels]
            for component_id in ordered_ids
        ],
        dtype=float,
    )
    y_all = np.asarray(
        [int(probability_by_id[component_id]["material_code"]) for component_id in ordered_ids],
        dtype=int,
    )
    roles = [probability_by_id[component_id]["split_role"] for component_id in ordered_ids]
    calibration_indices = [index for index, role in enumerate(roles) if role == "calibration"]
    if len(calibration_indices) < 2:
        raise ValueError("Reference audit requires at least two calibration samples")

    calibrated_all = fit_and_apply(
        x_all[calibration_indices],
        y_all[calibration_indices],
        x_all,
        n_classes,
        out_of_bounds,
    )
    for held_out in calibration_indices:
        remaining = np.asarray(
            [index for index in calibration_indices if index != held_out], dtype=int
        )
        calibrated_all[held_out] = fit_and_apply(
            x_all[remaining],
            y_all[remaining],
            x_all[[held_out]],
            n_classes,
            out_of_bounds,
        )[0]

    predicted_after = np.argmax(calibrated_all, axis=1)
    confidence_after = np.max(calibrated_all, axis=1)
    correct_after = predicted_after == y_all
    calibration_residuals = {
        index: abs(float(confidence_after[index]) - float(correct_after[index]))
        for index in calibration_indices
    }
    def mondrian_bin(divergence_value: float) -> int:
        for bin_index, edge in enumerate(mondrian_bins):
            if divergence_value <= edge:
                return bin_index
        return len(mondrian_bins)

    divergence_values = np.asarray(
        [float(divergence_by_id[component_id]["divergence_score"]) for component_id in ordered_ids],
        dtype=float,
    )
    bins_by_index = {
        index: mondrian_bin(float(divergence_values[index]))
        for index in range(len(ordered_ids))
    }

    def scores_for_target(index: int) -> tuple[np.ndarray, int]:
        target_bin = bins_by_index[index]
        same_bin_indices = [
            other
            for other in calibration_indices
            if other != index and bins_by_index[other] == target_bin
        ]
        if len(same_bin_indices) >= minimum_group_samples:
            return (
                np.asarray(
                    [calibration_residuals[other] for other in same_bin_indices],
                    dtype=float,
                ),
                target_bin,
            )
        return (
            np.asarray(
                [
                    calibration_residuals[other]
                    for other in calibration_indices
                    if other != index
                ],
                dtype=float,
            ),
            -1,
        )

    reference_rows: list[dict[str, Any]] = []
    for index, component_id in enumerate(ordered_ids):
        scores, used_bin = scores_for_target(index)
        q_value = float(np.quantile(scores, target_coverage, method="higher"))
        center = float(confidence_after[index])
        lower = max(0.0, center - q_value)
        upper = min(1.0, center + q_value)
        width = upper - lower
        outcome = float(correct_after[index])
        contains_outcome = bool(lower <= outcome <= upper)
        sorted_after = np.sort(calibrated_all[index])[::-1]
        second_probability = float(sorted_after[1])
        competitor_lower = max(0.0, second_probability - q_value)
        competitor_upper = min(1.0, second_probability + q_value)
        row: dict[str, Any] = {
            "component_id": component_id,
            "source_batch": probability_by_id[component_id]["source_batch"],
            "split_role": roles[index],
            "true_label": labels[int(y_all[index])],
            "pred_after": labels[int(predicted_after[index])],
            "prob_after": center,
            "conformal_q": q_value,
            "lower_bound": lower,
            "upper_bound": upper,
            "interval_width": width,
            "second_probability": second_probability,
            "competitor_lower_bound": competitor_lower,
            "competitor_upper_bound": competitor_upper,
            "top_to_second_gap": center - second_probability,
            "mondrian_bin": int(used_bin),
            "correct_after": bool(correct_after[index]),
            "outcome_for_coverage": outcome,
            "interval_contains_outcome": contains_outcome,
            "top_probability_inside_interval": bool(
                competitor_lower <= center <= competitor_upper
            ),
        }
        for class_index, label in enumerate(labels):
            row[f"p_after_{label}"] = float(calibrated_all[index, class_index])
        reference_rows.append(row)

    numeric_fields = [
        "prob_after",
        "conformal_q",
        "lower_bound",
        "upper_bound",
        "interval_width",
        "second_probability",
        "competitor_lower_bound",
        "competitor_upper_bound",
        "top_to_second_gap",
        "mondrian_bin",
        *[f"p_after_{label}" for label in labels],
    ]
    categorical_fields = ["pred_after"]
    boolean_fields = [
        "correct_after",
        "interval_contains_outcome",
        "top_probability_inside_interval",
    ]
    differences: list[dict[str, Any]] = []
    max_abs_difference = 0.0
    for reference_row in reference_rows:
        component_id = reference_row["component_id"]
        main_row = main_by_id[component_id]
        for field in numeric_fields:
            main_value = float(main_row[field])
            reference_value = float(reference_row[field])
            difference = abs(main_value - reference_value)
            max_abs_difference = max(max_abs_difference, difference)
            differences.append(
                {
                    "component_id": component_id,
                    "field": field,
                    "main_value": main_value,
                    "reference_value": reference_value,
                    "absolute_difference": difference,
                    "equal_within_1e-9": difference <= 1.0e-9,
                }
            )
        for field in categorical_fields:
            differences.append(
                {
                    "component_id": component_id,
                    "field": field,
                    "main_value": main_row[field],
                    "reference_value": reference_row[field],
                    "absolute_difference": "",
                    "equal_within_1e-9": main_row[field] == reference_row[field],
                }
            )
        for field in boolean_fields:
            main_value = main_row[field].lower() == "true"
            reference_value = bool(reference_row[field])
            differences.append(
                {
                    "component_id": component_id,
                    "field": field,
                    "main_value": main_value,
                    "reference_value": reference_value,
                    "absolute_difference": "",
                    "equal_within_1e-9": main_value == reference_value,
                }
            )

    role_metrics: dict[str, Any] = {}
    for role in ["calibration", "evaluation"]:
        selected = [row for row in reference_rows if row["split_role"] == role]
        if selected:
            role_metrics[role] = {
                "n_samples": len(selected),
                "coverage": float(np.mean([row["interval_contains_outcome"] for row in selected])),
                "mean_interval_width": float(np.mean([row["interval_width"] for row in selected])),
            }
    audit = {
        "implementation": "reference/reference_calc.py",
        "independent_of_main_calibration_and_model_code": True,
        "target_coverage": target_coverage,
        "coverage_all_valid": float(
            np.mean([row["interval_contains_outcome"] for row in reference_rows])
        ),
        "coverage_by_role": role_metrics,
        "fields_compared": numeric_fields + categorical_fields + boolean_fields,
        "field_comparisons": len(differences),
        "all_fields_equal_within_1e-9": all(
            row["equal_within_1e-9"] for row in differences
        ),
        "max_absolute_probability_or_interval_difference": max_abs_difference,
        "calibration_sample_uses_own_label_for_interval": False,
        "calibration_sample_probability_is_leave_one_out": True,
    }
    return reference_rows, differences, audit


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--config",
        default=str(Path(__file__).resolve().parents[1] / "config" / "pipeline.json"),
    )
    parser.add_argument("--output-dir", default=None)
    parser.add_argument("--component-id", action="append", default=[])
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    config_path = Path(args.config)
    config = load_json(config_path)
    root = config_path.resolve().parents[1]
    output_dir = (
        Path(args.output_dir)
        if args.output_dir
        else root / config.get("output_dir", "artifacts/run")
    )
    if not output_dir.is_absolute():
        output_dir = root / output_dir
    reference_dir = output_dir / "reference"
    reference_dir.mkdir(parents=True, exist_ok=True)
    reference_rows, differences, audit = recompute(config, output_dir)

    if args.component_id:
        wanted = set(args.component_id)
        selected_reference = [row for row in reference_rows if row["component_id"] in wanted]
        selected_differences = [row for row in differences if row["component_id"] in wanted]
        missing = wanted - {row["component_id"] for row in selected_reference}
        if missing:
            raise ValueError(f"Unknown component_id(s): {sorted(missing)}")
    else:
        selected_reference = reference_rows
        selected_differences = differences

    write_rows(
        reference_dir / "reference_calibration.csv",
        selected_reference,
        list(selected_reference[0].keys()) if selected_reference else ["component_id"],
    )
    write_rows(
        reference_dir / "field_differences.csv",
        selected_differences,
        [
            "component_id",
            "field",
            "main_value",
            "reference_value",
            "absolute_difference",
            "equal_within_1e-9",
        ],
    )
    audit["requested_component_ids"] = sorted(args.component_id) if args.component_id else "all"
    write_json = json.dumps(audit, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    (reference_dir / "coverage_audit.json").write_text(write_json, encoding="utf-8")
    print(json.dumps(audit, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
