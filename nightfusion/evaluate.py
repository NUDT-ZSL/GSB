from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List

import cv2
import numpy as np

from .io_utils import load_json, load_manifest


def _mask_from_manifest(root: Path, relative_path: str) -> np.ndarray:
    image = cv2.imread(str(root / relative_path), cv2.IMREAD_GRAYSCALE)
    if image is None:
        raise FileNotFoundError(root / relative_path)
    return image > 127


def evaluate_run(dataset_dir: str | Path, run_dir: str | Path) -> Dict[str, Any]:
    dataset_dir = Path(dataset_dir).resolve()
    run_dir = Path(run_dir).resolve()
    _, manifest = load_manifest(dataset_dir)
    registration = load_json(run_dir / "registration.json")
    region_result = load_json(run_dir / "regions.json")
    summary = load_json(run_dir / "summary.json")

    homography_errors: List[Dict[str, Any]] = []
    for frame in registration["frames"]:
        error = frame.get("truth_homography_error") or {}
        homography_errors.append(
            {
                "frame_id": frame["frame_id"],
                "mean_corner_px": float(error.get("mean_corner_px", 0.0)),
                "max_corner_px": float(error.get("max_corner_px", 0.0)),
                "inlier_count": int(frame.get("inlier_count", 0)),
                "suspicious": bool(frame.get("registration_suspicious", False)),
            }
        )
    non_reference = [
        item for item in homography_errors
        if item["frame_id"] != manifest["reference_frame"]
    ]
    mean_h_error = float(np.mean([item["mean_corner_px"] for item in non_reference])) if non_reference else 0.0
    max_h_error = float(np.max([item["max_corner_px"] for item in non_reference])) if non_reference else 0.0

    with np.load(run_dir / "weights.npz") as payload:
        weights = payload["weights"]
        total = weights.sum(axis=0)
    valid = total > 0
    normalization_error = float(np.max(np.abs(total[valid] - 1.0))) if np.any(valid) else 0.0

    ghost_mask = np.load(run_dir / "ghost_mask.npy").astype(bool)
    foreground_union = np.zeros_like(ghost_mask, dtype=bool)
    foreground_per_frame = []
    truth = manifest.get("truth", {})
    for frame in manifest["frames"]:
        mask = _mask_from_manifest(dataset_dir, frame["foreground"]["mask"])
        foreground_union |= mask
        foreground_per_frame.append(mask)
    ghost_truth_overlap = int(np.count_nonzero(ghost_mask & foreground_union))
    ghost_precision = ghost_truth_overlap / max(1, int(np.count_nonzero(ghost_mask)))
    ghost_recall = ghost_truth_overlap / max(1, int(np.count_nonzero(foreground_union)))
    alert_hits = []
    for alert in summary["fusion"]["ghost_alerts"]:
        bbox = alert["bbox"]
        ys = slice(bbox["y"], bbox["y"] + bbox["height"])
        xs = slice(bbox["x"], bbox["x"] + bbox["width"])
        region_mask = np.zeros_like(ghost_mask)
        region_mask[ys, xs] = True
        overlap_count = int(np.count_nonzero(region_mask & foreground_union))
        alert_hits.append(
            {
                "alert_id": alert["id"],
                "area": alert["area"],
                "foreground_truth_pixels": overlap_count,
                "hit": bool(overlap_count > 0),
                "frame_ids": alert["frame_ids"],
            }
        )

    truth_regions = {
        item["id"]: item for item in manifest["truth"]["regions"]
    }
    region_matches = []
    level_match_count = 0
    for item in region_result["regions"]:
        expected = truth_regions.get(item["id"])
        matched = bool(expected and expected["level"] == item["visibility_level"])
        level_match_count += int(matched)
        region_matches.append(
            {
                "region_id": item["id"],
                "expected": expected["level"] if expected else None,
                "actual": item["visibility_level"],
                "match": matched,
            }
        )
    region_accuracy = level_match_count / max(1, len(region_matches))
    mismatches = [item for item in region_matches if not item["match"]]
    return {
        "dataset_id": manifest["dataset_id"],
        "run_id": summary["run_id"],
        "homography": {
            "mean_corner_error_px": round(mean_h_error, 6),
            "max_corner_error_px": round(max_h_error, 6),
            "per_frame": homography_errors,
            "pass": bool(mean_h_error <= 3.0 and max_h_error <= 6.0),
        },
        "weights": {
            "max_normalization_error": normalization_error,
            "pass": bool(normalization_error <= 2e-6),
        },
        "ghost": {
            "alert_count": len(alert_hits),
            "mask_pixels": int(np.count_nonzero(ghost_mask)),
            "truth_foreground_pixels": int(np.count_nonzero(foreground_union)),
            "precision": round(float(ghost_precision), 6),
            "recall": round(float(ghost_recall), 6),
            "alerts": alert_hits,
            "pass": bool(summary["fusion"]["ghost_alert_count"] > 0 and ghost_precision >= 0.20),
        },
        "regions": {
            "accuracy": round(float(region_accuracy), 6),
            "matched": level_match_count,
            "total": len(region_matches),
            "mismatches": mismatches,
            "pass": bool(region_accuracy >= 0.95),
        },
        "pass": bool(
            mean_h_error <= 3.0
            and max_h_error <= 6.0
            and normalization_error <= 2e-6
            and region_accuracy >= 0.95
        ),
    }
