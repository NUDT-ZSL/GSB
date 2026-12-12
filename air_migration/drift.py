from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .config import COMMON_CALIBRATION_FEATURES, DECLARED_DRIFT_HARD_CAP


def psi_for_column(source_values: np.ndarray, target_values: np.ndarray, n_bins: int = 10) -> float:
    source = np.asarray(source_values, dtype=np.float64)
    target = np.asarray(target_values, dtype=np.float64)
    source_finite = source[np.isfinite(source)]
    if source_finite.size < 5:
        return 0.0
    edges = np.unique(np.quantile(source_finite, np.linspace(0.0, 1.0, n_bins + 1)))
    if edges.size < 3:
        low = float(np.min(source_finite)) - 1e-6
        high = float(np.max(source_finite)) + 1e-6
        edges = np.linspace(low, high, n_bins + 1)

    def category_counts(values: np.ndarray) -> np.ndarray:
        finite_mask = np.isfinite(values)
        bins = np.digitize(values[finite_mask], edges[1:-1], right=False)
        category_count = edges.size
        counts = np.bincount(bins, minlength=category_count)
        missing_count = int((~finite_mask).sum())
        return np.asarray([*counts, missing_count], dtype=np.float64)

    source_counts = category_counts(source) + 0.5
    target_counts = category_counts(target) + 0.5
    source_ratio = source_counts / source_counts.sum()
    target_ratio = target_counts / target_counts.sum()
    return float(np.sum((target_ratio - source_ratio) * np.log((target_ratio + 1e-12) / (source_ratio + 1e-12))))


def standardized_mean_difference(source_values: np.ndarray, target_values: np.ndarray) -> float:
    source = np.asarray(source_values, dtype=np.float64)
    target = np.asarray(target_values, dtype=np.float64)
    source_finite = source[np.isfinite(source)]
    target_finite = target[np.isfinite(target)]
    if source_finite.size < 2 or target_finite.size < 2:
        return 0.0
    pooled_scale = np.sqrt((source_finite.var() + target_finite.var()) / 2.0)
    if pooled_scale < 1e-9:
        return 0.0
    return float(abs(target_finite.mean() - source_finite.mean()) / pooled_scale)


def feature_shift_report(
    source_X: np.ndarray,
    target_X: np.ndarray,
    columns: Sequence[str],
    common_columns: Sequence[str] | None = None,
) -> dict[str, Any]:
    selected = list(common_columns or columns)
    index_map = {name: index for index, name in enumerate(columns)}
    rows: list[dict[str, Any]] = []
    psi_values: list[float] = []
    smd_values: list[float] = []
    for name in selected:
        if name not in index_map:
            continue
        index = index_map[name]
        source_column = source_X[:, index]
        target_column = target_X[:, index]
        psi = psi_for_column(source_column, target_column)
        smd = standardized_mean_difference(source_column, target_column)
        source_missing = float(np.isnan(source_column).mean())
        target_missing = float(np.isnan(target_column).mean())
        rows.append(
            {
                "feature": name,
                "feature_group": "common_calibration" if name in COMMON_CALIBRATION_FEATURES else "shared",
                "psi": round(psi, 6),
                "standardized_mean_diff": round(smd, 6),
                "source_missing_rate": round(source_missing, 6),
                "target_missing_rate": round(target_missing, 6),
                "missing_rate_change": round(target_missing - source_missing, 6),
            }
        )
        psi_values.append(psi)
        smd_values.append(smd)

    shift_index = float(np.mean(psi_values)) if psi_values else 0.0
    report = {
        "metric_name": "mean_quantile_bin_PSI_with_missing_bin",
        "declared_hard_cap": DECLARED_DRIFT_HARD_CAP,
        "shift_index": round(shift_index, 6),
        "psi_mean": round(float(np.mean(psi_values)) if psi_values else 0.0, 6),
        "psi_median": round(float(np.median(psi_values)) if psi_values else 0.0, 6),
        "psi_max": round(float(np.max(psi_values)) if psi_values else 0.0, 6),
        "mean_abs_standardized_mean_diff": round(float(np.mean(smd_values)) if smd_values else 0.0, 6),
        "overall_source_missing_rate": round(float(np.isnan(source_X[:, [index_map[n] for n in selected if n in index_map]]).mean()), 6),
        "overall_target_missing_rate": round(float(np.isnan(target_X[:, [index_map[n] for n in selected if n in index_map]]).mean()), 6),
        "exceeds_hard_cap": bool(shift_index > DECLARED_DRIFT_HARD_CAP),
        "rows": rows,
    }
    return report


CALIBRATION_REFERENCE_SCALE = {
    "zero_adj": 5.0,
    "calib_offset": 5.0,
    "offset": 5.0,
    "span_gain": 0.05,
    "calib_gain": 0.05,
    "gain": 0.05,
    "linearity": 0.05,
    "temp_coef": 0.005,
    "humidity_coef": 0.005,
    "drift": 0.02,
    "calib_drift": 0.02,
    "residual": 2.0,
    "calib_residual": 2.0,
}


def calibration_difference_report(
    columns: Sequence[str],
    source_X: np.ndarray,
    target_unlabeled_X: np.ndarray,
    extra_columns: Sequence[str],
) -> dict[str, Any]:
    index_map = {name: index for index, name in enumerate(columns)}
    rows: list[dict[str, Any]] = []
    scores: list[float] = []
    for name in extra_columns:
        if name not in index_map:
            continue
        index = index_map[name]
        target_values = target_unlabeled_X[:, index]
        source_values = source_X[:, index] if index < source_X.shape[1] else np.full(source_X.shape[0], np.nan)
        finite = target_values[np.isfinite(target_values)]
        coverage = float(np.isfinite(target_values).mean())
        source_coverage = float(np.isfinite(source_values).mean()) if source_values.size else 0.0
        median = float(np.median(finite)) if finite.size else None
        nominal = 1.0 if any(token in name for token in ("gain", "linearity")) else 0.0
        reference_scale = next((scale for token, scale in CALIBRATION_REFERENCE_SCALE.items() if token in name), 1.0)
        deviation_score = abs((median if median is not None else nominal) - nominal) / reference_scale
        scores.append(deviation_score)
        rows.append(
            {
                "calibration_column": name,
                "owner_station": name.split("_")[0].upper(),
                "target_coverage": round(coverage, 6),
                "source_and_other_station_coverage": round(source_coverage, 6),
                "coverage_gap": round(coverage - source_coverage, 6),
                "target_median": None if median is None else round(median, 6),
                "target_q10": None if finite.size == 0 else round(float(np.quantile(finite, 0.10)), 6),
                "target_q90": None if finite.size == 0 else round(float(np.quantile(finite, 0.90)), 6),
                "target_std": None if finite.size == 0 else round(float(finite.std()), 6),
                "declared_nominal": nominal,
                "normalized_deviation_score": round(deviation_score, 6),
                "meaning": "站点特有校准字段；其他站该列结构为空，不能用共同中位数静默替换后当作同源字段",
            }
        )

    common_rows: list[dict[str, Any]] = []
    for name in COMMON_CALIBRATION_FEATURES:
        if name not in index_map:
            continue
        source_values = source_X[:, index_map[name]]
        target_values = target_unlabeled_X[:, index_map[name]]
        common_rows.append(
            {
                "calibration_column": name,
                "source_median": round(float(np.nanmedian(source_values)), 6),
                "target_median": round(float(np.nanmedian(target_values)), 6),
                "source_missing_rate": round(float(np.isnan(source_values).mean()), 6),
                "target_missing_rate": round(float(np.isnan(target_values).mean()), 6),
                "psi": round(psi_for_column(source_values, target_values), 6),
            }
        )

    score = float(np.mean(scores)) if scores else 0.0
    return {
        "station_specific_column_count": len(extra_columns),
        "calibration_shift_score": round(score, 6),
        "structural_empty_columns": [name for name in extra_columns if name in index_map],
        "extra_column_rows": rows,
        "common_calibration_rows": common_rows,
        "interpretation": (
            "特有校准列只在目标工业区站有记录；其覆盖率、系数中心和共同校准列 PSI 共同解释校准记录偏移。"
        ),
    }
