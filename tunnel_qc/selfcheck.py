"""Acceptance checks with an independent per-window SSIM implementation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .attribution import attribute_region
from .config import CLASS_IDS, CLASS_NAMES
from .validation import Dataset


def independent_patch_ssim(a: np.ndarray, b: np.ndarray, c1: float, c2: float) -> float:
    """Independent implementation of the patch-level SSIM used in the table.

    This deliberately avoids importing metric helpers: means and (co)variances
    are accumulated directly from the arrays.
    """
    av = np.asarray(a, dtype=np.float64).reshape(-1)
    bv = np.asarray(b, dtype=np.float64).reshape(-1)
    n = av.size
    if n == 0:
        return 0.0
    sum_a = float(av.sum())
    sum_b = float(bv.sum())
    sum_aa = float(np.dot(av, av))
    sum_bb = float(np.dot(bv, bv))
    sum_ab = float(np.dot(av, bv))
    mean_a = sum_a / n
    mean_b = sum_b / n
    var_a = max(0.0, sum_aa / n - mean_a * mean_a)
    var_b = max(0.0, sum_bb / n - mean_b * mean_b)
    cov = sum_ab / n - mean_a * mean_b
    numerator = (2.0 * mean_a * mean_b + c1) * (2.0 * cov + c2)
    denominator = (mean_a * mean_a + mean_b * mean_b + c1) * (var_a + var_b + c2)
    return float(numerator / denominator) if denominator else 0.0


def compare_window_ssim(pano: np.ndarray, ref: np.ndarray,
                        rows: list[dict[str, Any]], cfg: dict[str, Any]
                        ) -> dict[str, Any]:
    m = cfg["metrics"]
    c1, c2 = float(m["ssim_c1"]), float(m["ssim_c2"])
    max_abs = 0.0
    worst: dict[str, Any] | None = None
    for row in rows:
        x0, y0, x1, y1 = int(row["x0"]), int(row["y0"]), int(row["x1"]), int(row["y1"])
        value = independent_patch_ssim(pano[y0:y1, x0:x1], ref[y0:y1, x0:x1], c1, c2)
        diff = abs(value - float(row["ssim"]))
        if diff > max_abs:
            max_abs = diff
            worst = {"scale": row["scale"], "x0": x0, "y0": y0,
                     "reported": float(row["ssim"]), "independent": value, "abs_diff": diff}
    tolerance = 1e-7
    return {
        "status": "pass" if max_abs <= tolerance else "fail",
        "windows_compared": len(rows),
        "max_abs_ssim_difference": float(max_abs),
        "tolerance": tolerance,
        "worst_window": worst,
    }


def _majority_label(labels: np.ndarray, x0: int, x1: int, y0: int, y1: int) -> str:
    patch = labels[y0:y1, x0:x1]
    counts = np.bincount(patch.ravel(), minlength=len(CLASS_IDS))
    return CLASS_NAMES[int(np.argmax(counts))]


def ground_truth_checks(dataset: Dataset, truth_path: Path, labels: np.ndarray,
                        measurements: list[dict[str, Any]],
                        cfg: dict[str, Any]) -> dict[str, Any]:
    if not truth_path.exists():
        return {"status": "skipped", "reason": "ground_truth.json not present"}
    truth = json.loads(truth_path.read_text(encoding="utf-8"))
    measured = {m["segment_id"]: m for m in measurements}
    seam_failures: list[dict[str, Any]] = []
    for item in truth.get("seam_segments", []):
        mid = measured.get(item["segment_id"])
        if mid is None:
            seam_failures.append({"segment_id": item["segment_id"], "reason": "missing measurement"})
            continue
        dy_err = abs(float(mid["subpixel_displacement_px"])
                     - float(item["expected_displacement_px"]))
        br_err = abs(float(mid["brightness_delta_luma"])
                     - float(item["expected_brightness_delta_luma"]))
        if dy_err > 0.75 or br_err > 1.0:
            seam_failures.append({
                "segment_id": item["segment_id"],
                "displacement_error_px": dy_err,
                "brightness_error_luma": br_err,
                "expected_displacement": item["expected_displacement_px"],
                "measured_displacement": mid["subpixel_displacement_px"],
                "expected_brightness": item["expected_brightness_delta_luma"],
                "measured_brightness": mid["brightness_delta_luma"],
            })

    region_failures: list[dict[str, Any]] = []
    attribution_failures: list[dict[str, Any]] = []
    for region in truth.get("defect_regions", []):
        observed = _majority_label(labels, int(region["x0"]), int(region["x1"]),
                                   int(region["y0"]), int(region["y1"]))
        if observed != region["class"]:
            region_failures.append({
                "region_id": region["region_id"],
                "expected_class": region["class"],
                "observed_majority_class": observed,
            })
        attr = attribute_region(dataset, region, cfg)
        if attr.get("primary_frame") != region.get("primary_frame") \
                or attr.get("secondary_frame") != region.get("secondary_frame"):
            attribution_failures.append({
                "region_id": region["region_id"],
                "expected_primary": region.get("primary_frame"),
                "observed_primary": attr.get("primary_frame"),
                "expected_secondary": region.get("secondary_frame"),
                "observed_secondary": attr.get("secondary_frame"),
                "ranking": [c["frame_id"] for c in attr.get("ranking", [])[:4]],
            })
    status = "pass" if not (seam_failures or region_failures or attribution_failures) else "fail"
    return {
        "status": status,
        "seam_segments_checked": len(truth.get("seam_segments", [])),
        "displacement_tolerance_px": 0.75,
        "brightness_tolerance_luma": 1.0,
        "seam_failures": seam_failures,
        "regions_checked": len(truth.get("defect_regions", [])),
        "region_class_failures": region_failures,
        "attribution_failures": attribution_failures,
    }


def build_acceptance_report(dataset: Dataset, truth_path: Path, pano: np.ndarray,
                            ref: np.ndarray, rows: list[dict[str, Any]],
                            labels: np.ndarray, measurements: list[dict[str, Any]],
                            cfg: dict[str, Any]) -> dict[str, Any]:
    ssim_check = compare_window_ssim(pano, ref, rows, cfg)
    truth_check = ground_truth_checks(dataset, truth_path, labels, measurements, cfg)
    overall = "pass" if ssim_check["status"] == "pass" and truth_check["status"] in ("pass", "skipped") else "fail"
    return {
        "schema": "lining_acceptance_report/v1",
        "status": overall,
        "independent_window_ssim": ssim_check,
        "known_defect_ground_truth": truth_check,
    }
