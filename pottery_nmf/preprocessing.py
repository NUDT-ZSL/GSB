"""Measurement alignment, quality diagnostics and deterministic imputation."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .constants import (
    MAD_NORMALIZATION,
    MORPHOLOGY_FEATURES,
    PHYSICAL_RANGES,
    RELATIVE_DEVIATION_THRESHOLD,
    ROBUST_Z_THRESHOLD,
)
from .errors import CooccurrenceAlignmentError, InputSchemaError
from .io_utils import parse_float, read_csv_rows


@dataclass(frozen=True)
class PreprocessConfig:
    features: tuple[str, ...] = MORPHOLOGY_FEATURES
    physical_ranges: dict[str, tuple[float, float]] = field(
        default_factory=lambda: dict(PHYSICAL_RANGES)
    )
    relative_deviation_threshold: float = RELATIVE_DEVIATION_THRESHOLD
    robust_z_threshold: float = ROBUST_Z_THRESHOLD
    mad_normalization: float = MAD_NORMALIZATION
    minimum_group_size_for_mad: int = 4


@dataclass
class PreprocessedData:
    artifact_ids: list[str]
    layers: list[str]
    manual_types: list[str]
    raw_matrix: np.ndarray
    aligned_matrix: np.ndarray
    missing_mask: np.ndarray
    imputed_mask: np.ndarray
    anomaly_mask: np.ndarray
    anomaly_reasons: list[list[list[str]]]
    quality_rows: list[dict[str, Any]]
    artifact_quality_rows: list[dict[str, Any]]
    cooccurrence_columns: list[str]
    cooccurrence_matrix: np.ndarray
    cooccurrence_alignment: dict[str, Any]
    quality_thresholds: dict[str, Any]


def _median_or_nan(values: np.ndarray) -> float:
    if values.size == 0:
        return math.nan
    return float(np.median(values))


def _finite_physical_values(
    values: np.ndarray,
    minimum: float,
    maximum: float,
) -> np.ndarray:
    return values[np.isfinite(values) & (values >= minimum) & (values <= maximum)]


def _load_measurements(
    path: str | Path,
    features: Sequence[str],
) -> tuple[list[str], list[str], list[str], np.ndarray, np.ndarray]:
    fieldnames, rows = read_csv_rows(path)
    required = ["artifact_id", "layer", "manual_type", *features]
    missing_columns = [name for name in required if name not in fieldnames]
    if missing_columns:
        raise InputSchemaError(
            f"measurement table is missing required columns: {missing_columns}",
            details={"path": str(path), "missing_columns": missing_columns},
        )
    if not rows:
        raise InputSchemaError("measurement table has no data rows", details={"path": str(path)})

    artifact_ids: list[str] = []
    layers: list[str] = []
    manual_types: list[str] = []
    raw = np.empty((len(rows), len(features)), dtype=float)
    for row_index, row in enumerate(rows):
        artifact_id = str(row.get("artifact_id", "")).strip()
        layer = str(row.get("layer", "")).strip()
        manual_type = str(row.get("manual_type", "")).strip()
        if not artifact_id or not layer or not manual_type:
            raise InputSchemaError(
                f"row {row_index + 2} has an empty artifact_id, layer or manual_type",
                details={"row_number": row_index + 2},
            )
        artifact_ids.append(artifact_id)
        layers.append(layer)
        manual_types.append(manual_type)
        for feature_index, feature in enumerate(features):
            try:
                raw[row_index, feature_index] = parse_float(row.get(feature))
            except ValueError as exc:
                raise InputSchemaError(
                    f"non-numeric value in {feature} at row {row_index + 2}: {row.get(feature)!r}",
                    details={"row_number": row_index + 2, "feature": feature},
                ) from exc

    if len(set(artifact_ids)) != len(artifact_ids):
        duplicates = sorted(
            artifact_id
            for artifact_id in set(artifact_ids)
            if artifact_ids.count(artifact_id) > 1
        )
        raise InputSchemaError(
            "artifact_id values must be unique",
            details={"duplicates": duplicates},
        )
    return artifact_ids, layers, manual_types, raw, np.isnan(raw)


def _load_cooccurrence(
    path: str | Path,
    artifact_ids: Sequence[str],
) -> tuple[list[str], np.ndarray, dict[str, Any]]:
    fieldnames, rows = read_csv_rows(path)
    if "artifact_id" not in fieldnames:
        raise InputSchemaError(
            "co-occurrence table has no artifact_id column",
            details={"path": str(path)},
        )
    count_columns = [name for name in fieldnames if name != "artifact_id"]
    if not count_columns:
        raise InputSchemaError(
            "co-occurrence table must contain at least one count column",
            details={"path": str(path)},
        )
    if not rows:
        raise InputSchemaError("co-occurrence table has no data rows", details={"path": str(path)})

    row_by_id: dict[str, dict[str, str]] = {}
    for row_index, row in enumerate(rows):
        artifact_id = str(row.get("artifact_id", "")).strip()
        if not artifact_id:
            raise InputSchemaError(
                f"co-occurrence row {row_index + 2} has an empty artifact_id",
                details={"row_number": row_index + 2},
            )
        if artifact_id in row_by_id:
            raise CooccurrenceAlignmentError(
                "co-occurrence artifact_id values must be unique",
                details={"duplicate_artifact_id": artifact_id},
            )
        row_by_id[artifact_id] = row

    matrix = np.zeros((len(artifact_ids), len(count_columns)), dtype=float)
    missing_ids: list[str] = []
    for artifact_index, artifact_id in enumerate(artifact_ids):
        row = row_by_id.get(artifact_id)
        if row is None:
            missing_ids.append(artifact_id)
            continue
        for column_index, column in enumerate(count_columns):
            try:
                value = parse_float(row.get(column))
            except ValueError as exc:
                raise InputSchemaError(
                    f"non-numeric co-occurrence value for {artifact_id}/{column}: {row.get(column)!r}",
                    details={"artifact_id": artifact_id, "column": column},
                ) from exc
            if not np.isfinite(value):
                raise InputSchemaError(
                    f"non-finite co-occurrence value for {artifact_id}/{column}",
                    details={"artifact_id": artifact_id, "column": column},
                )
            if value < 0:
                raise InputSchemaError(
                    f"negative co-occurrence count for {artifact_id}/{column}: {value}",
                    details={"artifact_id": artifact_id, "column": column, "value": value},
                )
            matrix[artifact_index, column_index] = value

    extra_ids = sorted(set(row_by_id) - set(artifact_ids))
    alignment = {
        "row_count": int(len(artifact_ids)),
        "count_columns": count_columns,
        "missing_artifact_rows_filled_with_zero": missing_ids,
        "extra_artifact_rows_ignored": extra_ids,
    }
    return count_columns, matrix, alignment


def preprocess_measurements(
    measurements_path: str | Path,
    cooccurrence_path: str | Path,
    config: PreprocessConfig | None = None,
) -> PreprocessedData:
    """Align inputs, diagnose measurements and impute only missing cells."""

    cfg = config or PreprocessConfig()
    features = tuple(cfg.features)
    if not features:
        raise InputSchemaError("at least one morphology feature is required")
    if (
        not np.isfinite(cfg.relative_deviation_threshold)
        or cfg.relative_deviation_threshold < 0
        or not np.isfinite(cfg.robust_z_threshold)
        or cfg.robust_z_threshold < 0
    ):
        raise InputSchemaError("anomaly thresholds must be non-negative")
    if not np.isfinite(cfg.mad_normalization) or cfg.mad_normalization <= 0:
        raise InputSchemaError("mad_normalization must be finite and positive")
    if cfg.minimum_group_size_for_mad < 1:
        raise InputSchemaError("minimum_group_size_for_mad must be positive")
    for feature in features:
        if feature not in cfg.physical_ranges:
            raise InputSchemaError(
                f"physical range is not configured for feature {feature!r}"
            )
        minimum, maximum = cfg.physical_ranges[feature]
        if (
            not np.isfinite(minimum)
            or not np.isfinite(maximum)
            or minimum < 0
            or maximum <= minimum
        ):
            raise InputSchemaError(
                f"invalid physical range for {feature!r}: ({minimum}, {maximum})"
            )

    artifact_ids, layers, manual_types, raw, missing_mask = _load_measurements(
        measurements_path, features
    )
    cooc_columns, cooc_matrix, cooc_alignment = _load_cooccurrence(
        cooccurrence_path, artifact_ids
    )

    n, p = raw.shape
    anomaly_mask = np.zeros((n, p), dtype=bool)
    anomaly_reasons: list[list[list[str]]] = [
        [[] for _ in range(p)] for _ in range(n)
    ]
    group_medians: dict[tuple[str, str, int], float] = {}

    layer_array = np.asarray(layers, dtype=object)
    type_array = np.asarray(manual_types, dtype=object)
    groups = sorted(
        {(layers[index], manual_types[index]) for index in range(n)}
    )

    # First pass: robust diagnostics within same-layer/same-manual-type batches.
    for layer, manual_type in groups:
        member_indices = np.flatnonzero((layer_array == layer) & (type_array == manual_type))
        for feature_index, feature in enumerate(features):
            minimum, maximum = cfg.physical_ranges[feature]
            column = raw[member_indices, feature_index]
            finite = column[np.isfinite(column)]
            physically_valid = _finite_physical_values(column, minimum, maximum)
            median = _median_or_nan(physically_valid)
            group_medians[(layer, manual_type, feature_index)] = median
            if not np.isfinite(median):
                continue

            if physically_valid.size >= cfg.minimum_group_size_for_mad:
                absolute_deviations = np.abs(physically_valid - median)
                mad = float(
                    np.median(absolute_deviations) * cfg.mad_normalization
                )
            else:
                mad = math.nan

            median_floor = max(abs(median), 1.0e-9)
            for local_index, artifact_index in enumerate(member_indices):
                value = column[local_index]
                if not np.isfinite(value):
                    continue
                reasons: list[str] = []
                if value < minimum or value > maximum:
                    if value < minimum:
                        reasons.append("below_physical_minimum")
                    else:
                        reasons.append("above_physical_maximum")
                relative_deviation = abs(value - median) / median_floor
                if relative_deviation > cfg.relative_deviation_threshold:
                    reasons.append("relative_deviation_exceeds_threshold")
                if (
                    np.isfinite(mad)
                    and mad > 1.0e-12
                    and abs(value - median) / mad > cfg.robust_z_threshold
                ):
                    reasons.append("robust_z_exceeds_threshold")
                if reasons:
                    anomaly_mask[artifact_index, feature_index] = True
                    anomaly_reasons[artifact_index][feature_index] = reasons

    # Values that are non-finite but were not interpreted as missing are also
    # unusable in a non-negative matrix and are flagged separately.
    for artifact_index in range(n):
        for feature_index in range(p):
            value = raw[artifact_index, feature_index]
            if np.isinf(value):
                anomaly_mask[artifact_index, feature_index] = True
                if "non_finite_measurement" not in anomaly_reasons[artifact_index][feature_index]:
                    anomaly_reasons[artifact_index][feature_index].append("non_finite_measurement")

    # Second pass: impute missing cells with a clean same-layer/same-type
    # median, using explicitly reported fallback levels only when necessary.
    aligned = raw.copy()
    imputed_mask = np.zeros((n, p), dtype=bool)
    imputation_details: dict[tuple[int, int], dict[str, Any]] = {}
    global_medians: dict[int, float] = {}
    for feature_index, feature in enumerate(features):
        minimum, maximum = cfg.physical_ranges[feature]
        clean_all = raw[:, feature_index][
            np.isfinite(raw[:, feature_index])
            & (raw[:, feature_index] >= minimum)
            & (raw[:, feature_index] <= maximum)
            & ~anomaly_mask[:, feature_index]
        ]
        global_medians[feature_index] = _median_or_nan(clean_all)

    for artifact_index in range(n):
        for feature_index, feature in enumerate(features):
            minimum, maximum = cfg.physical_ranges[feature]
            raw_value = raw[artifact_index, feature_index]
            reasons = anomaly_reasons[artifact_index][feature_index]

            if np.isnan(raw_value):
                imputed_mask[artifact_index, feature_index] = True
                basis: str | None = None
                basis_group_size = 0
                median = math.nan

                layer = layers[artifact_index]
                manual_type = manual_types[artifact_index]
                candidates = raw[
                    (layer_array == layer) & (type_array == manual_type),
                    feature_index,
                ]
                clean = candidates[
                    np.isfinite(candidates)
                    & (candidates >= minimum)
                    & (candidates <= maximum)
                    & ~anomaly_mask[
                        np.flatnonzero((layer_array == layer) & (type_array == manual_type)),
                        feature_index,
                    ]
                ]
                if clean.size > 0:
                    median = float(np.median(clean))
                    basis = "same_layer_same_manual_type_median"
                    basis_group_size = int(clean.size)
                else:
                    candidates = raw[type_array == manual_type, feature_index]
                    clean = candidates[
                        np.isfinite(candidates)
                        & (candidates >= minimum)
                        & (candidates <= maximum)
                        & ~anomaly_mask[type_array == manual_type, feature_index]
                    ]
                    if clean.size > 0:
                        median = float(np.median(clean))
                        basis = "fallback_same_manual_type_median"
                        basis_group_size = int(clean.size)
                if not np.isfinite(median):
                    candidates = raw[layer_array == layer, feature_index]
                    clean = candidates[
                        np.isfinite(candidates)
                        & (candidates >= minimum)
                        & (candidates <= maximum)
                        & ~anomaly_mask[layer_array == layer, feature_index]
                    ]
                    if clean.size > 0:
                        median = float(np.median(clean))
                        basis = "fallback_same_layer_median"
                        basis_group_size = int(clean.size)
                if not np.isfinite(median):
                    median = global_medians[feature_index]
                    basis = "fallback_global_median"
                    basis_group_size = int(
                        np.sum(
                            np.isfinite(raw[:, feature_index])
                            & (raw[:, feature_index] >= minimum)
                            & (raw[:, feature_index] <= maximum)
                            & ~anomaly_mask[:, feature_index]
                        )
                    )
                if not np.isfinite(median):
                    raise InputSchemaError(
                        f"cannot impute {feature} for {artifact_ids[artifact_index]}: "
                        "no valid observations remain"
                    )
                aligned[artifact_index, feature_index] = median
                imputation_details[(artifact_index, feature_index)] = {
                    "basis": basis,
                    "sample_count": basis_group_size,
                    "median": median,
                }
            else:
                matrix_adjustment = ""
                if raw_value < 0:
                    aligned[artifact_index, feature_index] = 0.0
                    matrix_adjustment = "negative_value_clipped_to_zero_for_nonnegative_matrix"
                elif np.isinf(raw_value):
                    aligned[artifact_index, feature_index] = maximum
                    matrix_adjustment = "infinite_value_replaced_with_physical_maximum"
                imputation_details[(artifact_index, feature_index)] = {
                    "basis": "",
                    "sample_count": 0,
                    "median": math.nan,
                    "matrix_adjustment": matrix_adjustment,
                }

    aligned = np.maximum(aligned, 0.0)
    if not np.all(np.isfinite(aligned)):
        raise InputSchemaError("aligned morphology matrix contains non-finite values")

    quality_rows: list[dict[str, Any]] = []
    artifact_quality_rows: list[dict[str, Any]] = []
    for artifact_index, artifact_id in enumerate(artifact_ids):
        imputed_features: list[str] = []
        anomaly_features: list[str] = []
        missing_features: list[str] = []
        for feature_index, feature in enumerate(features):
            minimum, maximum = cfg.physical_ranges[feature]
            raw_value = raw[artifact_index, feature_index]
            used_value = aligned[artifact_index, feature_index]
            detail = imputation_details[(artifact_index, feature_index)]
            reasons = anomaly_reasons[artifact_index][feature_index]
            is_missing = bool(missing_mask[artifact_index, feature_index])
            is_imputed = bool(imputed_mask[artifact_index, feature_index])
            is_anomaly = bool(anomaly_mask[artifact_index, feature_index])
            if is_missing:
                missing_features.append(feature)
            if is_imputed:
                imputed_features.append(feature)
            if is_anomaly:
                anomaly_features.append(feature)

            if is_missing:
                status = "imputed_missing"
            elif is_anomaly:
                status = "retained_suspected_anomaly"
            else:
                status = "accepted"
            quality_rows.append(
                {
                    "artifact_id": artifact_id,
                    "layer": layers[artifact_index],
                    "manual_type": manual_types[artifact_index],
                    "feature": feature,
                    "status": status,
                    "raw_value": raw_value,
                    "used_value": used_value,
                    "is_missing": is_missing,
                    "is_imputed": is_imputed,
                    "is_suspected_anomaly": is_anomaly,
                    "anomaly_reasons": reasons,
                    "physical_min": minimum,
                    "physical_max": maximum,
                    "relative_deviation_threshold": cfg.relative_deviation_threshold,
                    "robust_z_threshold": cfg.robust_z_threshold,
                    "group_median": group_medians.get(
                        (layers[artifact_index], manual_types[artifact_index], feature_index),
                        math.nan,
                    ),
                    "imputation_basis": detail["basis"],
                    "imputation_sample_count": detail["sample_count"],
                    "imputation_median": detail["median"],
                    "matrix_adjustment": detail.get("matrix_adjustment", ""),
                }
            )

        artifact_quality_rows.append(
            {
                "artifact_id": artifact_id,
                "layer": layers[artifact_index],
                "manual_type": manual_types[artifact_index],
                "missing_feature_count": len(missing_features),
                "imputed_feature_count": len(imputed_features),
                "suspected_anomaly_count": len(anomaly_features),
                "missing_features": missing_features,
                "imputed_features": imputed_features,
                "anomaly_features": anomaly_features,
                "anomaly_reasons": {
                    feature: anomaly_reasons[artifact_index][feature_index]
                    for feature_index, feature in enumerate(features)
                    if anomaly_reasons[artifact_index][feature_index]
                },
                "quality_status": (
                    "needs_manual_review"
                    if anomaly_features
                    else "imputed"
                    if imputed_features
                    else "clean"
                ),
            }
        )

    thresholds = {
        "physical_ranges_mm": {
            feature: {
                "minimum": cfg.physical_ranges[feature][0],
                "maximum": cfg.physical_ranges[feature][1],
            }
            for feature in features
        },
        "anomaly_rule": {
            "relative_deviation_threshold": cfg.relative_deviation_threshold,
            "robust_z_threshold": cfg.robust_z_threshold,
            "mad_normalization": cfg.mad_normalization,
            "minimum_group_size_for_mad": cfg.minimum_group_size_for_mad,
            "grouping": "same layer and same manual type",
            "description": (
                "flag when a reading is outside its physical range, its relative "
                "deviation from the group median exceeds the relative threshold, "
                "or its robust z-score exceeds the robust threshold"
            ),
        },
        "imputation_rule": {
            "primary": "median of non-missing, non-anomalous readings in the same layer and manual type",
            "fallbacks": [
                "same manual type median",
                "same layer median",
                "global clean median",
            ],
            "anomalies_retained": True,
            "nonnegative_adjustments": {
                "negative": "clip to zero in aligned matrix and record raw value",
                "positive_infinity": "replace with physical maximum in aligned matrix and record raw value",
            },
        },
    }

    return PreprocessedData(
        artifact_ids=artifact_ids,
        layers=layers,
        manual_types=manual_types,
        raw_matrix=raw,
        aligned_matrix=aligned,
        missing_mask=missing_mask,
        imputed_mask=imputed_mask,
        anomaly_mask=anomaly_mask,
        anomaly_reasons=anomaly_reasons,
        quality_rows=quality_rows,
        artifact_quality_rows=artifact_quality_rows,
        cooccurrence_columns=cooc_columns,
        cooccurrence_matrix=cooc_matrix,
        cooccurrence_alignment=cooc_alignment,
        quality_thresholds=thresholds,
    )
