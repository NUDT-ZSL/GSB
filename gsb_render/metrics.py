from __future__ import annotations

from typing import Any

import numpy as np

from .tracer import LUMINANCE, luminance


def mean_absolute_error(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> float:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    diff = np.abs(a - b)
    if mask is not None:
        if not np.any(mask):
            return float("nan")
        return float(np.mean(diff[mask]))
    return float(np.mean(diff))


def root_mean_square_error(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> float:
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    diff = a - b
    if mask is not None:
        if not np.any(mask):
            return float("nan")
        return float(np.sqrt(np.mean(diff[mask] ** 2)))
    return float(np.sqrt(np.mean(diff ** 2)))


def normalized_mae(a: np.ndarray, b: np.ndarray, mask: np.ndarray | None = None) -> float:
    mae = mean_absolute_error(a, b, mask)
    if mask is not None:
        scale = float(np.mean(np.abs(b[mask]))) + 1e-9
    else:
        scale = float(np.mean(np.abs(b))) + 1e-9
    return float(mae / scale)


def map_comparison(main_rgb: np.ndarray, reference_rgb: np.ndarray, analytic_rgb: np.ndarray | None = None) -> dict[str, Any]:
    main_lum = luminance(main_rgb)
    ref_lum = luminance(reference_rgb)
    result: dict[str, Any] = {
        "main_vs_reference": {
            "mae_rgb": mean_absolute_error(main_rgb, reference_rgb),
            "rmse_rgb": root_mean_square_error(main_rgb, reference_rgb),
            "mae_luminance": mean_absolute_error(main_lum, ref_lum),
            "normalized_mae_luminance": normalized_mae(main_lum, ref_lum),
            "mean_main_luminance": float(np.mean(main_lum)),
            "mean_reference_luminance": float(np.mean(ref_lum)),
        },
    }
    if analytic_rgb is not None:
        analytic_lum = luminance(analytic_rgb)
        result["main_vs_analytic"] = {
            "mae_rgb": mean_absolute_error(main_rgb, analytic_rgb),
            "rmse_rgb": root_mean_square_error(main_rgb, analytic_rgb),
            "mae_luminance": mean_absolute_error(main_lum, analytic_lum),
            "normalized_mae_luminance": normalized_mae(main_lum, analytic_lum),
            "mean_analytic_luminance": float(np.mean(analytic_lum)),
        }
        result["reference_vs_analytic"] = {
            "mae_luminance": mean_absolute_error(ref_lum, analytic_lum),
            "normalized_mae_luminance": normalized_mae(ref_lum, analytic_lum),
        }
    return result


def variance_comparison(main_variance: np.ndarray, reference_variance: np.ndarray) -> dict[str, float]:
    main_variance = np.asarray(main_variance, dtype=float)
    reference_variance = np.asarray(reference_variance, dtype=float)
    safe_ref = np.maximum(reference_variance, 1e-12)
    absolute_bias = float(np.mean(np.abs(main_variance - reference_variance)))
    relative_bias = float(np.mean(np.abs(main_variance - reference_variance) / safe_ref))
    return {
        "mean_main_variance": float(np.mean(main_variance)),
        "mean_reference_variance": float(np.mean(reference_variance)),
        "variance_absolute_bias": absolute_bias,
        "variance_relative_bias": relative_bias,
        "variance_correlation": float(
            np.corrcoef(main_variance.ravel(), reference_variance.ravel())[0, 1]
            if np.std(main_variance) > 1e-12 and np.std(reference_variance) > 1e-12
            else 0.0
        ),
    }


def region_masks_from_surface_ids(surface_ids: np.ndarray) -> dict[str, np.ndarray]:
    ids = np.asarray(surface_ids, dtype=str)
    return {
        "all": np.ones(len(ids), dtype=bool),
        "glass": np.array([("glass" in sid) for sid in ids], dtype=bool),
        "water": ids == "water_surface",
        "water_caustic_screen": ids == "water_caustic_screen",
        "photo": np.array([("photo" in sid) for sid in ids], dtype=bool),
        "cabinet": np.array([sid.startswith("cabinet_") for sid in ids], dtype=bool),
        "architecture": np.array(
            [sid in {"corridor_floor", "street_photo_wall", "pool_bottom"} or sid.startswith("water_rim") for sid in ids],
            dtype=bool,
        ),
    }


def region_statistics(
    main_rgb: np.ndarray,
    reference_rgb: np.ndarray,
    analytic_rgb: np.ndarray,
    variance: np.ndarray,
    masks: dict[str, np.ndarray],
) -> list[dict[str, Any]]:
    main_lum = luminance(main_rgb)
    ref_lum = luminance(reference_rgb)
    analytic_lum = luminance(analytic_rgb)
    rows: list[dict[str, Any]] = []
    for region, mask in masks.items():
        count = int(np.sum(mask))
        if count == 0:
            continue
        rows.append({
            "region": region,
            "pixel_count": count,
            "main_mae_analytic_lum": mean_absolute_error(main_lum, analytic_lum, mask),
            "main_nmae_analytic_lum": normalized_mae(main_lum, analytic_lum, mask),
            "main_mae_reference_lum": mean_absolute_error(main_lum, ref_lum, mask),
            "main_nmae_reference_lum": normalized_mae(main_lum, ref_lum, mask),
            "mean_main_luminance": float(np.mean(main_lum[mask])),
            "mean_analytic_luminance": float(np.mean(analytic_lum[mask])),
            "mean_variance": float(np.mean(variance[mask])),
            "max_variance": float(np.max(variance[mask])),
        })
    return rows


def convergence_summary(budget_rows: list[dict[str, Any]]) -> dict[str, Any]:
    rows = sorted(budget_rows, key=lambda row: int(row["samples"]))
    budgets = [int(row["samples"]) for row in rows]
    mae = np.array([float(row["mean_mae_analytic_lum"]) for row in rows], dtype=float)
    nmae = np.array([float(row["mean_nmae_analytic_lum"]) for row in rows], dtype=float)
    ratio = float(mae[-1] / max(mae[0], 1e-12)) if len(mae) >= 2 else 1.0
    log_slope = float(np.polyfit(np.log(budgets), np.log(np.maximum(mae, 1e-12)), 1)[0]) if len(mae) >= 2 else 0.0
    monotonic_last = bool(mae[-1] < mae[max(0, len(mae) - 2)]) if len(mae) >= 2 else False
    monotonic_all = bool(len(mae) >= 2 and all(mae[i] >= mae[i + 1] - 1e-12 for i in range(len(mae) - 1)))
    return {
        "budgets": budgets,
        "mae_luminance": [float(v) for v in mae],
        "nmae_luminance": [float(v) for v in nmae],
        "error_ratio_last_over_first": ratio,
        "log_log_slope": log_slope,
        "last_step_decreases": monotonic_last,
        "monotonic_decreasing": monotonic_all,
        "converges": bool(monotonic_all and ratio <= 0.85 and log_slope < -0.05),
    }
