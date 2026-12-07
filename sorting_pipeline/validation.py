from __future__ import annotations

import json
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.model_selection import GroupKFold

from .config import class_order, feature_columns
from .io_utils import read_csv, write_csv, write_json


ERROR_MESSAGES = {
    "E101_REQUIRED_MISSING": "required field is missing",
    "E102_NON_FINITE": "numeric field is non-finite or not parseable",
    "E103_OUT_OF_RANGE": "numeric field is outside the configured valid range",
    "E104_BATCH_MISSING": "source_batch is missing",
    "E105_LABEL_UNKNOWN": "material_label is missing or not in the stable class order",
    "E106_DUPLICATE_COMPONENT_ID": "component_id is duplicated",
    "E107_COMPONENT_ID_MISSING": "component_id is missing",
}


def _parse_numeric(raw: str) -> tuple[float | None, str | None]:
    text = (raw or "").strip()
    if text == "":
        return None, "E101_REQUIRED_MISSING"
    try:
        value = float(text)
    except ValueError:
        return None, "E102_NON_FINITE"
    if not math.isfinite(value):
        return value, "E102_NON_FINITE"
    return value, None


def validate_and_split(config: dict[str, Any], output_dir: Path) -> dict[str, Any]:
    raw_path = output_dir / "raw_components.csv"
    if not raw_path.exists():
        raise FileNotFoundError(f"Missing raw feature table; run generate_data.py first: {raw_path}")

    raw_rows = read_csv(raw_path)
    columns = feature_columns(config)
    labels = class_order(config)
    ranges = config["data"]["valid_ranges"]

    id_counts = Counter(row.get("component_id", "").strip() for row in raw_rows)
    error_rows: list[dict[str, Any]] = []
    valid_rows: list[dict[str, Any]] = []

    for row_index, raw_row in enumerate(raw_rows, start=2):
        component_id = raw_row.get("component_id", "").strip()
        batch_id = raw_row.get("source_batch", "").strip()
        label = raw_row.get("material_label", "").strip()
        codes: set[str] = set()
        parsed: dict[str, float | None] = {}

        if not component_id:
            codes.add("E107_COMPONENT_ID_MISSING")
        elif id_counts[component_id] > 1:
            codes.add("E106_DUPLICATE_COMPONENT_ID")

        if not batch_id:
            codes.add("E104_BATCH_MISSING")
        if label not in labels:
            codes.add("E105_LABEL_UNKNOWN")

        for name in columns:
            value, parse_code = _parse_numeric(raw_row.get(name, ""))
            parsed[name] = value
            if parse_code:
                codes.add(parse_code)
                continue
            low, high = ranges[name]
            if value is not None and (value < float(low) or value > float(high)):
                codes.add("E103_OUT_OF_RANGE")

        if codes:
            error_row: dict[str, Any] = {
                "component_id": component_id,
                "source_batch": batch_id,
                "material_label": label,
                "error_codes": "|".join(sorted(codes)),
                "error_messages": " | ".join(ERROR_MESSAGES[code] for code in sorted(codes)),
                "source_row_number": row_index,
            }
            for name in columns:
                error_row[name] = raw_row.get(name, "")
            error_row["scenario"] = raw_row.get("scenario", "")
            error_row["case_type"] = raw_row.get("case_type", "")
            error_row["boundary_flag"] = raw_row.get("boundary_flag", "")
            error_rows.append(error_row)
            continue

        valid_row: dict[str, Any] = {
            "component_id": component_id,
            "source_batch": batch_id,
            "material_label": label,
            "material_code": labels.index(label),
            "scenario": raw_row.get("scenario", "").strip() or "normal",
            "case_type": raw_row.get("case_type", "").strip() or raw_row.get("scenario", "").strip(),
            "boundary_flag": raw_row.get("boundary_flag", "").strip().lower()
            in {"1", "true", "yes", "y"},
        }
        for name in columns:
            valid_row[name] = float(parsed[name])  # type: ignore[arg-type]
        valid_rows.append(valid_row)

    error_fields = [
        "component_id",
        "source_batch",
        "material_label",
        "error_codes",
        "error_messages",
        "source_row_number",
        *columns,
        "scenario",
        "case_type",
        "boundary_flag",
    ]
    write_csv(output_dir / "validation_errors.csv", error_rows, fieldnames=error_fields)

    if not valid_rows:
        raise ValueError("No valid components remain after validation")

    normalized_rows: list[dict[str, Any]] = []
    standardization_rows: list[dict[str, Any]] = []
    by_batch: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in valid_rows:
        by_batch[row["source_batch"]].append(row)

    for batch_id in sorted(by_batch):
        batch_rows = by_batch[batch_id]
        matrix = np.asarray([[row[name] for name in columns] for row in batch_rows], dtype=float)
        means = matrix.mean(axis=0)
        stds = matrix.std(axis=0, ddof=0)
        safe_stds = np.where(stds > 1e-12, stds, 1.0)
        normalized = (matrix - means) / safe_stds
        normalized[:, stds <= 1e-12] = 0.0
        for row, normalized_row in zip(batch_rows, normalized):
            output_row = dict(row)
            for value, name in zip(normalized_row, columns):
                output_row[f"{name}_z"] = float(value)
            normalized_rows.append(output_row)
        for name, mean, std in zip(columns, means, stds):
            standardization_rows.append(
                {
                    "batch_id": batch_id,
                    "feature": name,
                    "mean": float(mean),
                    "std": float(std),
                    "std_used": float(std) if std > 1e-12 else 1.0,
                    "zero_variance": bool(std <= 1e-12),
                }
            )

    batch_ids = sorted(by_batch)
    n_cal = int(config["data"].get("calibration_batch_count", 4))
    n_eval = int(config["data"].get("evaluation_batch_count", 4))
    n_train = len(batch_ids) - n_cal - n_eval
    if n_train < 2:
        raise ValueError("At least two training batches are required for grouped cross-validation")
    if n_cal < 1 or n_eval < 1:
        raise ValueError("Calibration and evaluation batches must both be non-empty")

    role_by_batch: dict[str, str] = {}
    for batch_id in batch_ids[:n_train]:
        role_by_batch[batch_id] = "train"
    for batch_id in batch_ids[n_train : n_train + n_cal]:
        role_by_batch[batch_id] = "calibration"
    for batch_id in batch_ids[n_train + n_cal :]:
        role_by_batch[batch_id] = "evaluation"

    train_batches = [batch_id for batch_id in batch_ids if role_by_batch[batch_id] == "train"]
    n_splits = int(config["models"].get("cv_folds", 4))
    n_splits = min(n_splits, len(train_batches))
    if n_splits < 2:
        raise ValueError("At least two grouped folds are required")

    train_rows = [row for row in valid_rows if role_by_batch[row["source_batch"]] == "train"]
    dummy_x = np.zeros((len(train_rows), 1), dtype=float)
    group_values = np.asarray([row["source_batch"] for row in train_rows])
    dummy_y = np.asarray([row["material_code"] for row in train_rows], dtype=int)
    fold_by_batch: dict[str, int] = {}
    splitter = GroupKFold(n_splits=n_splits)
    for fold_index, (_, validation_indices) in enumerate(
        splitter.split(dummy_x, dummy_y, groups=group_values), start=1
    ):
        for row_index in validation_indices:
            batch_id = train_rows[int(row_index)]["source_batch"]
            existing = fold_by_batch.get(batch_id)
            if existing is not None and existing != fold_index:
                raise AssertionError("A training batch was assigned to multiple validation folds")
            fold_by_batch[batch_id] = fold_index

    if set(fold_by_batch) != set(train_batches):
        raise AssertionError("Not every training batch received a grouped validation fold")

    for row in normalized_rows:
        batch_id = row["source_batch"]
        row["split_role"] = role_by_batch[batch_id]
        row["cv_fold"] = fold_by_batch.get(batch_id, 0)

    normalized_fieldnames = [
        "component_id",
        "source_batch",
        "split_role",
        "cv_fold",
        "material_label",
        "material_code",
        "scenario",
        "case_type",
        "boundary_flag",
        *[f"{name}_z" for name in columns],
    ]
    write_csv(output_dir / "features_normalized.csv", normalized_rows, fieldnames=normalized_fieldnames)
    write_csv(output_dir / "batch_standardization.csv", standardization_rows)

    sample_assignment_rows = [
        {
            "component_id": row["component_id"],
            "batch_id": row["source_batch"],
            "split_role": row["split_role"],
            "validation_fold": row["cv_fold"],
            "group_key": row["source_batch"],
        }
        for row in normalized_rows
    ]
    write_csv(output_dir / "sample_fold_assignments.csv", sample_assignment_rows)

    batch_scenario_path = output_dir / "batch_scenarios.csv"
    scenario_by_batch: dict[str, str] = {}
    if batch_scenario_path.exists():
        for row in read_csv(batch_scenario_path):
            scenario_by_batch[row["batch_id"]] = row["scenario"]

    isolated_by_batch = Counter(
        row["source_batch"] for row in error_rows if row.get("source_batch")
    )
    manifest_rows: list[dict[str, Any]] = []
    for batch_id in batch_ids:
        role = role_by_batch[batch_id]
        manifest_rows.append(
            {
                "batch_id": batch_id,
                "scenario": scenario_by_batch.get(batch_id, ""),
                "split_role": role,
                "validation_fold": fold_by_batch.get(batch_id, 0),
                "n_valid_samples": len(by_batch[batch_id]),
                "n_isolated_samples": int(isolated_by_batch.get(batch_id, 0)),
                "group_disjoint": True,
                "seed": int(config["seed"]),
            }
        )
    write_csv(output_dir / "batch_split_manifest.csv", manifest_rows)

    fold_batches: dict[str, list[str]] = defaultdict(list)
    for batch_id in train_batches:
        fold_batches[str(fold_by_batch[batch_id])].append(batch_id)
    partition_manifest = {
        "seed": int(config["seed"]),
        "split_strategy": "batch-disjoint roles; GroupKFold inside training batches",
        "n_splits": n_splits,
        "train_batches": train_batches,
        "calibration_batches": [b for b in batch_ids if role_by_batch[b] == "calibration"],
        "evaluation_batches": [b for b in batch_ids if role_by_batch[b] == "evaluation"],
        "validation_fold_batches": {key: sorted(value) for key, value in sorted(fold_batches.items())},
        "n_valid_components": len(valid_rows),
        "n_isolated_components": len(error_rows),
        "error_code_counts": dict(sorted(Counter(
            code for row in error_rows for code in row["error_codes"].split("|")
        ).items())),
        "batch_role_disjoint": True,
        "same_component_in_train_and_validation_fold": False,
    }
    write_json(output_dir / "partition_manifest.json", partition_manifest)
    return {
        "valid_rows": normalized_rows,
        "error_rows": error_rows,
        "batch_manifest_rows": manifest_rows,
        "role_by_batch": role_by_batch,
        "fold_by_batch": fold_by_batch,
        "partition_manifest": partition_manifest,
    }


def load_normalized_rows(output_dir: Path) -> list[dict[str, str]]:
    path = output_dir / "features_normalized.csv"
    if not path.exists():
        raise FileNotFoundError(f"Missing normalized table: {path}")
    rows = read_csv(path)
    if not rows:
        raise ValueError("Normalized table is empty")
    return rows


def load_partition_manifest(output_dir: Path) -> dict[str, Any]:
    path = output_dir / "partition_manifest.json"
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)
