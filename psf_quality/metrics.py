from __future__ import annotations

import math
from typing import Any

import numpy as np


def psnr(reference: np.ndarray, test: np.ndarray, data_range: float = 1.0) -> float:
    mse = float(np.mean((reference.astype(np.float64) - test.astype(np.float64)) ** 2))
    if mse <= 0.0:
        return 99.0
    return float(10.0 * math.log10((data_range * data_range) / mse))


def _box_mean(values: np.ndarray, window: int) -> np.ndarray:
    if window <= 1:
        return values
    pad = window // 2
    padded = np.pad(values, ((pad, pad), (pad, pad)), mode="reflect")
    windows = np.lib.stride_tricks.sliding_window_view(
        padded, (window, window)
    )
    return windows.mean(axis=(-2, -1))


def ssim(
    reference: np.ndarray,
    test: np.ndarray,
    *,
    data_range: float = 1.0,
    window: int = 11,
) -> float:
    reference = reference.astype(np.float64)
    test = test.astype(np.float64)
    window = int(window)
    if window > min(reference.shape):
        window = min(reference.shape)
        if window % 2 == 0:
            window -= 1
        window = max(window, 1)
    c1 = (0.01 * data_range) ** 2
    c2 = (0.03 * data_range) ** 2
    mu_x = _box_mean(reference, window)
    mu_y = _box_mean(test, window)
    mu_x2 = mu_x * mu_x
    mu_y2 = mu_y * mu_y
    mu_xy = mu_x * mu_y
    sigma_x2 = _box_mean(reference * reference, window) - mu_x2
    sigma_y2 = _box_mean(test * test, window) - mu_y2
    sigma_xy = _box_mean(reference * test, window) - mu_xy
    numerator = (2.0 * mu_xy + c1) * (2.0 * sigma_xy + c2)
    denominator = (mu_x2 + mu_y2 + c1) * (sigma_x2 + sigma_y2 + c2)
    score_map = numerator / np.maximum(denominator, 1e-12)
    return float(np.clip(score_map.mean(), -1.0, 1.0))


def sobel_magnitude(image: np.ndarray) -> np.ndarray:
    values = image.astype(np.float64)
    padded = np.pad(values, 1, mode="reflect")
    gx = (
        -padded[:-2, :-2]
        + padded[:-2, 2:]
        - 2.0 * padded[1:-1, :-2]
        + 2.0 * padded[1:-1, 2:]
        - padded[2:, :-2]
        + padded[2:, 2:]
    )
    gy = (
        -padded[:-2, :-2]
        - 2.0 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
        + padded[2:, :-2]
        + 2.0 * padded[2:, 1:-1]
        + padded[2:, 2:]
    )
    return 0.25 * np.hypot(gx, gy)


def edge_sharpness(reference: np.ndarray, restored: np.ndarray) -> dict[str, Any]:
    reference_edges = sobel_magnitude(reference)
    restored_edges = sobel_magnitude(restored)
    positive = reference_edges[reference_edges > 1e-6]
    if positive.size < 8:
        return {
            "applicable": False,
            "ratio": 1.0,
            "reference_gradient_mean": 0.0,
            "restored_gradient_mean": 0.0,
            "edge_pixel_count": 0,
            "definition": (
                "Mean Sobel gradient on the strongest reference-edge pixels divided "
                "by the same mean on the reference; unavailable for edge-free regions."
            ),
        }
    threshold = max(float(np.percentile(positive, 90.0)), 0.015)
    mask = reference_edges >= threshold
    count = int(mask.sum())
    if count < 8:
        return {
            "applicable": False,
            "ratio": 1.0,
            "reference_gradient_mean": 0.0,
            "restored_gradient_mean": 0.0,
            "edge_pixel_count": count,
            "definition": (
                "Mean Sobel gradient on the strongest reference-edge pixels divided "
                "by the same mean on the reference; unavailable for edge-free regions."
            ),
        }
    ref_mean = float(reference_edges[mask].mean())
    res_mean = float(restored_edges[mask].mean())
    return {
        "applicable": True,
        "ratio": float(res_mean / max(ref_mean, 1e-12)),
        "reference_gradient_mean": ref_mean,
        "restored_gradient_mean": res_mean,
        "edge_pixel_count": count,
        "definition": (
            "Mean Sobel gradient on the strongest 10% reference-edge pixels divided "
            "by the same mean on the reference."
        ),
    }


def image_metrics(reference: np.ndarray, restored: np.ndarray) -> dict[str, Any]:
    sharpness = edge_sharpness(reference, restored)
    return {
        "psnr_db": psnr(reference, restored),
        "ssim": ssim(reference, restored),
        "edge_sharpness": sharpness["ratio"],
        "edge_sharpness_applicable": sharpness["applicable"],
        "edge_sharpness_detail": sharpness,
        "mse": float(np.mean((reference - restored) ** 2)),
    }


def merged_tolerances(
    tolerances: dict[str, Any], region_id: str
) -> dict[str, float]:
    global_values = dict(tolerances.get("global", {}))
    overrides = tolerances.get("region_overrides", {})
    if isinstance(overrides, dict):
        region_values = overrides.get(region_id, {})
        if isinstance(region_values, dict):
            global_values.update(region_values)
    return {
        "psnr_db_min": float(global_values.get("psnr_db_min", 23.0)),
        "ssim_min": float(global_values.get("ssim_min", 0.70)),
        "edge_sharpness_min": float(global_values.get("edge_sharpness_min", 0.60)),
    }


def evaluate_region(
    region: dict[str, Any],
    reference: np.ndarray,
    restored: np.ndarray,
    tolerances: dict[str, Any],
    *,
    indeterminate_reason: str | None = None,
) -> dict[str, Any]:
    x0, y0, x1, y1 = region["bbox"]
    ref_patch = reference[y0:y1, x0:x1]
    restored_patch = restored[y0:y1, x0:x1]
    values = image_metrics(ref_patch, restored_patch)
    limits = merged_tolerances(tolerances, str(region["id"]))
    checks = {
        "psnr_db": values["psnr_db"] >= limits["psnr_db_min"],
        "ssim": values["ssim"] >= limits["ssim_min"],
        "edge_sharpness": (
            values["edge_sharpness"] >= limits["edge_sharpness_min"]
            if values["edge_sharpness_applicable"]
            else True
        ),
    }
    failures: list[dict[str, Any]] = []
    metric_values = {
        "psnr_db": values["psnr_db"],
        "ssim": values["ssim"],
        "edge_sharpness": values["edge_sharpness"],
    }
    metric_limits = {
        "psnr_db": limits["psnr_db_min"],
        "ssim": limits["ssim_min"],
        "edge_sharpness": limits["edge_sharpness_min"],
    }
    for metric in ("psnr_db", "ssim", "edge_sharpness"):
        if metric == "edge_sharpness" and not values["edge_sharpness_applicable"]:
            continue
        if not checks[metric]:
            shortfall = float(metric_limits[metric] - metric_values[metric])
            failures.append(
                {
                    "metric": metric,
                    "direction": "minimum",
                    "value": float(metric_values[metric]),
                    "threshold": float(metric_limits[metric]),
                    "excess": float(shortfall),
                    "shortfall": float(shortfall),
                    "unit": "dB" if metric == "psnr_db" else "ratio",
                }
            )
    if indeterminate_reason is not None:
        status = "indeterminate"
        passed = None
    elif failures:
        status = "fail"
        passed = False
    else:
        status = "pass"
        passed = True
    return {
        "id": region["id"],
        "name": region.get("name", region["id"]),
        "kind": region.get("kind", "feature"),
        "bbox": list(region["bbox"]),
        "bbox_convention": "x0,y0,x1,y1; x1/y1 exclusive",
        "region_version": region.get("version"),
        "metrics": values,
        "tolerances": limits,
        "checks": checks,
        "status": status,
        "passed": passed,
        "indeterminate_reason": indeterminate_reason,
        "failures": failures,
    }
