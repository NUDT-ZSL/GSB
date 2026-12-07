"""Acceptance verification helpers.

This is the only module in the kernel that reads ``ground_truth`` files.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .io import list_relative_files, read_json, read_png, sha256_bytes, sha256_file
from .masks import (
    bbox,
    boundary_coords,
    centroid,
    nearest_distances,
)


def _rounded(value: float, ndigits: int = 8) -> float:
    out = round(float(value), ndigits)
    return 0.0 if out == -0.0 else out


def verify_run(
    run_dir: str | Path,
    data_dir: str | Path | None = None,
) -> dict[str, Any]:
    root = Path(run_dir)
    ledger = read_json(root / "ledger.json")
    run_config = read_json(root / "run_config.json")
    if data_dir is None:
        value = run_config.get("data_dir")
        if value is None:
            raise ValueError("dataset path unavailable; pass --data")
        data_dir = value
    data_root = Path(data_dir)
    alignment = read_json(root / "alignment.json")
    entries = {e["frame_id"]: e for e in alignment["frames"]}
    truth_dir = data_root / "ground_truth"

    frames_checked = 0
    failures: list[dict[str, Any]] = []
    frame_reports: list[dict[str, Any]] = []
    for record in ledger["frames"]:
        frame_id = record["frame_id"]
        entry = entries[frame_id]
        if not record["editable"]:
            edited_exists = (root / "edited" / f"{frame_id}.png").is_file()
            if edited_exists:
                failures.append(
                    {
                        "frame_id": frame_id,
                        "checks": {"skipped_has_no_edited_output": False},
                    }
                )
            frame_reports.append(
                {
                    "frame_id": frame_id,
                    "status": "skipped",
                    "reasons": record["reasons"],
                    "passed": not edited_exists,
                }
            )
            continue

        frames_checked += 1
        frame = read_png(data_root / entry["frame_file"])
        mask = read_png(data_root / entry["mask_file"]) > 0
        edited = read_png(root / record["refs"]["edited"])
        truth_path = truth_dir / f"{frame_id}.json"
        truth = read_json(truth_path)
        checks: dict[str, Any] = {}
        details: dict[str, Any] = {}

        changed_outside = int(
            np.count_nonzero(
                np.any(edited[~mask] != frame[~mask], axis=1)
            )
        )
        checks["outside_pixels_unchanged"] = changed_outside == 0
        checks["fidelity_record_is_zero"] = float(record["fidelity"]) == 0.0
        details["outside_changed_pixels"] = changed_outside

        mask_sha = sha256_bytes(mask.astype(np.uint8).tobytes())
        checks["mask_sha_matches_truth"] = mask_sha == truth["mask_sha256"]
        actual_bb = bbox(mask)
        checks["bbox_matches_truth"] = (
            list(actual_bb) == list(truth["bbox_xyxy"])
            if actual_bb is not None
            else False
        )
        center = centroid(mask)
        h, w = mask.shape
        tx0, ty0, tx1, ty1 = truth["bbox_xyxy"]
        clipped = tx0 <= 0 or ty0 <= 0 or tx1 >= w or ty1 >= h
        if center is None:
            checks["center_matches_truth"] = False
            details["center_distance_px"] = None
        elif clipped:
            details["center_distance_px"] = _rounded(
                float(
                    np.hypot(
                        center[0] - float(truth["center"][0]),
                        center[1] - float(truth["center"][1]),
                    )
                )
            )
            details["center_check_applicable"] = False
            checks["center_matches_truth"] = True
        else:
            distance = float(
                np.hypot(
                    center[0] - float(truth["center"][0]),
                    center[1] - float(truth["center"][1]),
                )
            )
            details["center_distance_px"] = _rounded(distance)
            details["center_check_applicable"] = True
            checks["center_matches_truth"] = distance <= 1.0

        actual_boundary = np.asarray(boundary_coords(mask), dtype=np.float64)
        truth_boundary = np.asarray(truth["boundary"], dtype=np.float64)
        _, boundary_mean, boundary_max = nearest_distances(
            actual_boundary, truth_boundary
        )
        details["boundary_distance_mean_px"] = _rounded(boundary_mean)
        details["boundary_distance_max_px"] = _rounded(boundary_max)
        checks["boundary_matches_truth"] = boundary_max <= 1.0

        comp = record.get("composite") or {}
        details["boundary_gradient_continuity"] = comp.get(
            "boundary_gradient_continuity"
        )
        details["boundary_delta_mean"] = comp.get("boundary_delta_mean")
        checks["boundary_gradient_continuous"] = float(
            comp.get("boundary_gradient_continuity", 0.0)
        ) >= 0.90
        checks["edited_object_inside_mask"] = bool(
            np.all(edited[~mask] == frame[~mask])
        )

        log_path = root / record["refs"]["step_log"]
        step_log = read_json(log_path)
        checks["step_log_has_every_step"] = len(step_log["step_log"]) == int(
            step_log["steps"]
        )
        checks["step_log_has_weights_and_residuals"] = all(
            "weight" in step and "residual_before" in step
            and "residual_after" in step
            for step in step_log["step_log"]
        )
        checks["ledger_has_drift_basis"] = "basis" in record["drift"]
        checks["ledger_has_boundary_coords"] = len(
            record["drift"]["boundary_coords"]
        ) == int(comp.get("boundary_pixels", 0))

        passed = all(bool(v) for v in checks.values())
        frame_reports.append(
            {
                "frame_id": frame_id,
                "status": "edited",
                "passed": passed,
                "checks": checks,
                "details": details,
            }
        )
        if not passed:
            failures.append(
                {
                    "frame_id": frame_id,
                    "checks": checks,
                    "details": details,
                }
            )

    return {
        "format": "tomato-timelapse-verification-v1",
        "run_dir": str(root),
        "data_dir": str(data_root),
        "pass": len(failures) == 0,
        "frames_checked": frames_checked,
        "failures": failures,
        "frames": frame_reports,
    }


def _run_files(root: Path) -> list[str]:
    suffixes = (".png", ".json")
    return list_relative_files(root, suffixes=suffixes)


def compare_runs(a: str | Path, b: str | Path) -> dict[str, Any]:
    """Byte-for-byte compare edited video, logs and consistency ledgers."""

    root_a, root_b = Path(a), Path(b)
    allowed_prefixes = (
        "edited/",
        "object/",
        "object_mask/",
        "logs/",
        "ledger/",
        "aligned/",
        "alignment.json",
        "ledger.json",
        "manifest.json",
    )
    files_a = {
        p for p in _run_files(root_a) if p.startswith(allowed_prefixes)
    }
    files_b = {
        p for p in _run_files(root_b) if p.startswith(allowed_prefixes)
    }
    only_a = sorted(files_a - files_b)
    only_b = sorted(files_b - files_a)
    differing = []
    matched = []
    for rel in sorted(files_a & files_b):
        sha_a = sha256_file(root_a / rel)
        sha_b = sha256_file(root_b / rel)
        if sha_a != sha_b:
            differing.append({"file": rel, "a": sha_a, "b": sha_b})
        else:
            matched.append(rel)
    return {
        "format": "tomato-timelapse-compare-v1",
        "a": str(root_a),
        "b": str(root_b),
        "identical": not only_a and not only_b and not differing,
        "matched_files": len(matched),
        "only_in_a": only_a,
        "only_in_b": only_b,
        "differing": differing,
    }
