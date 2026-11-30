"""Ground-truth scoring and independent report verification."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from .data import BoardConfig, load_json, load_observations, sha256_file, validate_dataset
from .geometry import project_world_points, rotation_angle_deg


def _max_or_none(values):
    values = [value for value in values if value is not None and math.isfinite(value)]
    return float(max(values)) if values else None


def _mean_or_none(values):
    values = [value for value in values if value is not None and math.isfinite(value)]
    return float(np.mean(values)) if values else None


def verify_ground_truth(
    truth,
    board,
    reference_camera,
    camera_status,
    intrinsics_by_camera,
    camera_poses,
    accepted_points,
    rejected_points,
    defects,
    relative_poses,
    thresholds,
):
    truth_cameras = {camera["id"]: camera for camera in truth.get("cameras", [])}
    tolerances = dict(truth.get("verification_tolerances", {}))
    overrides = thresholds.get("verification", {})
    tolerances.update(overrides)
    checks = []
    metrics = {}
    if reference_camera not in truth_cameras:
        return {
            "available": True,
            "passed": False,
            "error": "estimated reference camera is absent from ground truth",
            "checks": [],
            "metrics": {},
        }
    R_ref = np.asarray(truth_cameras[reference_camera]["camera_to_world_R"], dtype=float)
    t_ref = np.asarray(truth_cameras[reference_camera]["camera_to_world_t_mm"], dtype=float)

    intrinsic_rows = []
    for camera_id, truth_camera in truth_cameras.items():
        if not truth_camera.get("expected_calibrated", True):
            continue
        estimated = intrinsics_by_camera.get(camera_id)
        truth_intr = truth_camera["intrinsics"]
        if estimated is None:
            intrinsic_rows.append(
                {
                    "camera_id": camera_id,
                    "available": False,
                }
            )
            continue
        row = {
            "camera_id": camera_id,
            "available": True,
            "fx_abs_error_px": float(abs(estimated["fx"] - truth_intr["fx"])),
            "fy_abs_error_px": float(abs(estimated["fy"] - truth_intr["fy"])),
            "fx_relative_error": float(abs(estimated["fx"] - truth_intr["fx"]) / truth_intr["fx"]),
            "fy_relative_error": float(abs(estimated["fy"] - truth_intr["fy"]) / truth_intr["fy"]),
            "principal_point_error_px": float(
                math.hypot(estimated["cx"] - truth_intr["cx"], estimated["cy"] - truth_intr["cy"])
            ),
            "k1_abs_error": float(abs(estimated["k1"] - truth_intr["k1"])),
            "k2_abs_error": float(abs(estimated["k2"] - truth_intr["k2"])),
        }
        intrinsic_rows.append(row)
    available_intrinsic_rows = [row for row in intrinsic_rows if row.get("available")]
    missing_intrinsic_cameras = [
        row["camera_id"] for row in intrinsic_rows if not row.get("available")
    ]
    metrics["intrinsics"] = intrinsic_rows
    metrics["intrinsics_summary"] = {
        "max_relative_focal_error": _max_or_none(
            [
                row["fx_relative_error"]
                for row in available_intrinsic_rows
            ]
            + [
                row["fy_relative_error"]
                for row in available_intrinsic_rows
            ]
        ),
        "max_principal_point_error_px": _max_or_none(
            [row["principal_point_error_px"] for row in available_intrinsic_rows]
        ),
        "max_k1_abs_error": _max_or_none(
            [row["k1_abs_error"] for row in available_intrinsic_rows]
        ),
        "max_k2_abs_error": _max_or_none(
            [row["k2_abs_error"] for row in available_intrinsic_rows]
        ),
        "missing_cameras": missing_intrinsic_cameras,
    }
    summary = metrics["intrinsics_summary"]
    checks.append(
        {
            "name": "intrinsics_recovered",
            "passed": bool(not missing_intrinsic_cameras),
            "value": missing_intrinsic_cameras,
            "limit": [],
        }
    )
    tolerance_rel = float(tolerances.get("max_intrinsics_relative_error", 0.03))
    checks.append(
        {
            "name": "focal_length_relative_error",
            "passed": bool(
                summary["max_relative_focal_error"] is not None
                and summary["max_relative_focal_error"] <= tolerance_rel
            ),
            "value": summary["max_relative_focal_error"],
            "limit": tolerance_rel,
        }
    )
    tolerance_pp = float(tolerances.get("max_principal_point_error_px", 4.0))
    checks.append(
        {
            "name": "principal_point_error_px",
            "passed": bool(
                summary["max_principal_point_error_px"] is not None
                and summary["max_principal_point_error_px"] <= tolerance_pp
            ),
            "value": summary["max_principal_point_error_px"],
            "limit": tolerance_pp,
        }
    )
    tolerance_k1 = float(tolerances.get("max_radial_coefficient_error", 0.02))
    checks.append(
        {
            "name": "radial_k1_error",
            "passed": bool(
                summary["max_k1_abs_error"] is not None
                and summary["max_k1_abs_error"] <= tolerance_k1
            ),
            "value": summary["max_k1_abs_error"],
            "limit": tolerance_k1,
        }
    )
    tolerance_k2 = float(tolerances.get("max_k2_coefficient_error", 0.02))
    checks.append(
        {
            "name": "radial_k2_error",
            "passed": bool(
                summary["max_k2_abs_error"] is not None
                and summary["max_k2_abs_error"] <= tolerance_k2
            ),
            "value": summary["max_k2_abs_error"],
            "limit": tolerance_k2,
        }
    )

    truth_pose_by_camera = {}
    camera_rows = []
    for camera_id, truth_camera in truth_cameras.items():
        if not truth_camera.get("expected_calibrated", True):
            continue
        estimated = camera_poses.get(camera_id)
        truth_R = np.asarray(truth_camera["camera_to_world_R"], dtype=float)
        truth_t = np.asarray(truth_camera["camera_to_world_t_mm"], dtype=float)
        truth_pose_by_camera[camera_id] = (truth_R, truth_t)
        if estimated is None:
            camera_rows.append({"camera_id": camera_id, "available": False})
            continue
        estimated_R = R_ref @ estimated["R"]
        estimated_t = R_ref @ estimated["t"] + t_ref
        camera_rows.append(
            {
                "camera_id": camera_id,
                "available": True,
                "center_error_mm": float(np.linalg.norm(estimated_t - truth_t)),
                "rotation_error_deg": float(rotation_angle_deg(estimated_R, truth_R)),
            }
        )
    available_camera_rows = [row for row in camera_rows if row.get("available")]
    max_center = _max_or_none([row["center_error_mm"] for row in available_camera_rows])
    max_rotation = _max_or_none([row["rotation_error_deg"] for row in available_camera_rows])
    metrics["extrinsics"] = camera_rows
    metrics["extrinsics_summary"] = {
        "max_center_error_mm": max_center,
        "max_rotation_error_deg": max_rotation,
        "missing_cameras": [
            row["camera_id"] for row in camera_rows if not row.get("available")
        ],
    }
    checks.append(
        {
            "name": "extrinsics_recovered",
            "passed": bool(not metrics["extrinsics_summary"]["missing_cameras"]),
            "value": metrics["extrinsics_summary"]["missing_cameras"],
            "limit": [],
        }
    )
    center_limit = float(tolerances.get("max_camera_center_error_mm", 4.0))
    checks.append(
        {
            "name": "camera_center_error_mm",
            "passed": bool(max_center is not None and max_center <= center_limit),
            "value": max_center,
            "limit": center_limit,
        }
    )
    rotation_limit = float(tolerances.get("max_camera_rotation_error_deg", 0.5))
    checks.append(
        {
            "name": "camera_rotation_error_deg",
            "passed": bool(max_rotation is not None and max_rotation <= rotation_limit),
            "value": max_rotation,
            "limit": rotation_limit,
        }
    )

    truth_points = {entry["point_id"]: entry for entry in truth.get("tie_points", [])}
    expected_rejections = {
        entry["point_id"]
        for entry in truth.get("tie_points", [])
        if entry.get("expected_rejection")
    }
    accepted_by_id = {point["point_id"]: point for point in accepted_points}
    rejected_by_id = {point["point_id"]: point for point in rejected_points}
    tie_rows = []
    for point_id, truth_point in truth_points.items():
        if point_id in expected_rejections:
            continue
        estimate = accepted_by_id.get(point_id)
        if estimate is None:
            tie_rows.append({"point_id": point_id, "available": False})
            continue
        X_truth_base = np.asarray(truth_point["X_base_mm"], dtype=float)
        X_mapped = R_ref @ np.asarray(estimate["X_world_mm"], dtype=float) + t_ref
        tie_rows.append(
            {
                "point_id": point_id,
                "available": True,
                "coordinate_error_mm": float(np.linalg.norm(X_mapped - X_truth_base)),
                "reprojection_rms_px": float(estimate["reprojection_rms_px"]),
                "uncertainty_sigma_mm": float(estimate["uncertainty"]["sigma_trace_mm"]),
            }
        )
    available_tie_rows = [row for row in tie_rows if row.get("available")]
    tie_mean = _mean_or_none([row["coordinate_error_mm"] for row in available_tie_rows])
    tie_max = _max_or_none([row["coordinate_error_mm"] for row in available_tie_rows])
    tie_reproj_max = _max_or_none(
        [row["reprojection_rms_px"] for row in available_tie_rows]
    )
    metrics["triangulation"] = tie_rows
    metrics["triangulation_summary"] = {
        "expected_point_count": len(tie_rows),
        "recovered_point_count": len(available_tie_rows),
        "mean_coordinate_error_mm": tie_mean,
        "max_coordinate_error_mm": tie_max,
        "max_reprojection_rms_px": tie_reproj_max,
        "missing_point_ids": [
            row["point_id"] for row in tie_rows if not row.get("available")
        ],
    }
    checks.append(
        {
            "name": "triangulated_points_recovered",
            "passed": len(available_tie_rows) == len(tie_rows) and len(tie_rows) > 0,
            "value": len(available_tie_rows),
            "limit": len(tie_rows),
        }
    )
    tie_mean_limit = float(tolerances.get("max_tie_point_mean_error_mm", 2.0))
    checks.append(
        {
            "name": "tie_point_mean_error_mm",
            "passed": bool(tie_mean is not None and tie_mean <= tie_mean_limit),
            "value": tie_mean,
            "limit": tie_mean_limit,
        }
    )
    tie_max_limit = float(tolerances.get("max_tie_point_max_error_mm", 5.0))
    checks.append(
        {
            "name": "tie_point_max_error_mm",
            "passed": bool(tie_max is not None and tie_max <= tie_max_limit),
            "value": tie_max,
            "limit": tie_max_limit,
        }
    )

    expected_mismatches = truth.get("expected", {}).get("mismatch_cameras_by_point", {})
    mismatch_rows = []
    for point_id, camera_id in expected_mismatches.items():
        estimate = accepted_by_id.get(point_id)
        rejection = rejected_by_id.get(point_id)
        detected = False
        detail = None
        if estimate is not None:
            detected = camera_id in estimate.get("outlier_cameras", [])
            detail = {
                "outlier_cameras": estimate.get("outlier_cameras", []),
                "participating_cameras": estimate.get("participating_cameras", []),
            }
        elif rejection is not None:
            detected = camera_id in rejection.get("metrics", {}).get("outlier_cameras", [])
            detail = rejection.get("metrics", {})
        mismatch_rows.append(
            {
                "point_id": point_id,
                "expected_outlier_camera": camera_id,
                "detected": bool(detected),
                "detail": detail,
            }
        )
    mismatch_count = sum(1 for row in mismatch_rows if row["detected"])
    detection_fraction = (
        float(mismatch_count / len(mismatch_rows)) if mismatch_rows else 1.0
    )
    metrics["mismatch_detection"] = {
        "expected_count": len(mismatch_rows),
        "detected_count": mismatch_count,
        "detection_fraction": detection_fraction,
        "points": mismatch_rows,
    }
    mismatch_limit = float(tolerances.get("min_mismatch_detection_fraction", 1.0))
    checks.append(
        {
            "name": "mismatch_outliers_detected",
            "passed": detection_fraction >= mismatch_limit,
            "value": detection_fraction,
            "limit": mismatch_limit,
        }
    )

    expected_rejection_rows = []
    for point_id in sorted(expected_rejections):
        truth_point = truth_points[point_id]
        rejection = rejected_by_id.get(point_id)
        expected_reason = truth_point.get("expected_rejection")
        detected = rejection is not None and (
            rejection.get("reason") == expected_reason
            or expected_reason == "INSUFFICIENT_OBSERVATIONS"
        )
        expected_rejection_rows.append(
            {
                "point_id": point_id,
                "expected_reason": expected_reason,
                "observed_reason": None if rejection is None else rejection.get("reason"),
                "detected": bool(detected),
            }
        )
    metrics["expected_rejections"] = expected_rejection_rows
    checks.append(
        {
            "name": "expected_rejections_identified",
            "passed": all(row["detected"] for row in expected_rejection_rows),
            "value": sum(row["detected"] for row in expected_rejection_rows),
            "limit": len(expected_rejection_rows),
        }
    )

    degenerate_expected = truth.get("expected", {}).get("degenerate_frames", [])
    degenerate_defects = set()
    for entry in defects:
        if entry.get("code") not in ("DEGENERATE_FRAME_POSE", "DEGENERATE_CAMERA_POSE"):
            continue
        for camera_id in entry.get("camera_ids", []):
            for frame_id in entry.get("frame_ids", []):
                degenerate_defects.add((camera_id, frame_id))
    degenerate_rows = []
    for entry in degenerate_expected:
        key = (entry.get("camera_id"), entry.get("frame_id"))
        degenerate_rows.append(
            {
                "camera_id": key[0],
                "frame_id": key[1],
                "detected": key in degenerate_defects,
            }
        )
    metrics["degenerate_pose_detection"] = degenerate_rows
    require_degenerate = bool(
        tolerances.get("require_degenerate_frame_detection", True)
    )
    checks.append(
        {
            "name": "degenerate_pose_detected",
            "passed": (not require_degenerate) or all(row["detected"] for row in degenerate_rows),
            "value": sum(row["detected"] for row in degenerate_rows),
            "limit": len(degenerate_rows),
        }
    )

    expected_failed = truth.get("expected", {}).get("expected_failed_cameras", [])
    failure_rows = [
        {
            "camera_id": camera_id,
            "detected": camera_status.get(camera_id, "missing") != "ok",
            "status": camera_status.get(camera_id, "missing"),
        }
        for camera_id in expected_failed
    ]
    metrics["expected_camera_failures"] = failure_rows
    require_failure = bool(
        tolerances.get("require_expected_camera_failure", True)
    )
    checks.append(
        {
            "name": "expected_camera_failure_detected",
            "passed": (not require_failure) or all(row["detected"] for row in failure_rows),
            "value": sum(row["detected"] for row in failure_rows),
            "limit": len(failure_rows),
        }
    )

    near_pair = truth.get("expected", {}).get("near_degenerate_camera_pair")
    near_pair_detected = None
    if near_pair:
        target = set(near_pair)
        near_pair_detected = any(
            {row["from_camera"], row["to_camera"]} == target and row.get("degenerate")
            for row in relative_poses
        )
    metrics["relative_pose_degeneracy"] = {
        "expected_pair": near_pair,
        "detected": near_pair_detected,
    }
    if near_pair:
        checks.append(
            {
                "name": "relative_pose_degeneracy_detected",
                "passed": bool(near_pair_detected),
                "value": near_pair_detected,
                "limit": True,
            }
        )
    passed = all(check["passed"] for check in checks)
    return {
        "available": True,
        "passed": bool(passed),
        "checks": checks,
        "metrics": metrics,
    }


def verify_report(report_path, input_path, board_path=None):
    report = load_json(report_path, "REPORT_FORMAT_INVALID", "calibration report")
    if not isinstance(report, dict):
        raise ValueError("report must be a JSON object")
    if report.get("schema_version") != "1.0":
        raise ValueError("unsupported report schema_version")
    input_document, input_meta = load_observations(input_path)
    if board_path is None:
        candidate = Path(input_path)
        board_path = candidate / "board.json" if candidate.is_dir() else candidate.parent / "board.json"
    board_document = load_json(board_path, "BOARD_FORMAT_INVALID", "board config")
    board = BoardConfig(board_document, board_path)
    thresholds = report.get("configuration", {}).get("thresholds", {})
    dataset = validate_dataset(input_document, board, thresholds)
    checks = []
    reported_hashes = sorted(
        report.get("input", {}).get("file_sha256", {}).values()
    )
    actual_hashes = sorted(input_meta.get("file_sha256", {}).values())
    checks.append(
        {
            "name": "input_hash_matches",
            "passed": reported_hashes == actual_hashes,
            "detail": {
                "reported_hashes": reported_hashes,
                "actual_hashes": actual_hashes,
                "reported_file_count": len(reported_hashes),
                "actual_file_count": len(actual_hashes),
            },
        }
    )
    board_expected_hash = report.get("input", {}).get("board_sha256")
    if board_expected_hash:
        actual_board_hash = sha256_file(board_path)
        checks.append(
            {
                "name": "board_hash_matches",
                "passed": actual_board_hash == board_expected_hash,
                "detail": {
                    "path": str(board_path),
                    "expected": board_expected_hash,
                    "actual": actual_board_hash,
                },
            }
        )
    camera_report = {
        camera["camera_id"]: camera
        for camera in report.get("calibration", {}).get("cameras", [])
    }
    board_poses = report.get("calibration", {}).get("world_board_poses", {})
    board_errors = []
    for camera in dataset["cameras"]:
        entry = camera_report.get(camera["id"])
        if entry is None or entry.get("status") != "ok":
            continue
        intr = entry["intrinsics"]
        pose = {
            "R": np.asarray(entry["extrinsics"]["camera_to_world_R"], dtype=float),
            "t": np.asarray(entry["extrinsics"]["camera_to_world_t_mm"], dtype=float),
        }
        effective = set(entry.get("effective_frame_ids", []))
        for frame in camera["frames"]:
            if not frame["valid"] or frame["frame_id"] not in effective:
                continue
            if frame["frame_id"] not in board_poses:
                continue
            bp = board_poses[frame["frame_id"]]
            R_wb = np.asarray(bp["R"], dtype=float)
            t_wb = np.asarray(bp["t_mm"], dtype=float)
            local_3d = np.column_stack(
                [frame["board_xy"], np.zeros(len(frame["board_xy"]), dtype=float)]
            )
            points_world = local_3d @ R_wb.T + t_wb
            uv, _, _ = project_world_points(points_world, pose["R"], pose["t"], intr)
            board_errors.extend(np.linalg.norm(frame["pixels"] - uv, axis=1).tolist())
    if board_errors:
        recomputed_rms = float(math.sqrt(float(np.mean(np.square(board_errors)))))
    else:
        recomputed_rms = None
    reported_rms = report.get("bundle_adjustment", {}).get("after", {}).get("board_points", {}).get("rms")
    tolerance = float(report.get("configuration", {}).get("verifier_tolerance", 1e-6))
    checks.append(
        {
            "name": "board_reprojection_recomputed",
            "passed": (
                recomputed_rms is not None
                and reported_rms is not None
                and abs(recomputed_rms - reported_rms) <= max(tolerance, 1e-8)
            ),
            "detail": {
                "reported_rms_px": reported_rms,
                "recomputed_rms_px": recomputed_rms,
                "observation_count": len(board_errors),
            },
        }
    )
    tie_checks = []
    for point in report.get("triangulation", {}).get("accepted", []):
        X = np.asarray(point["X_world_mm"], dtype=float)
        recorded = point.get("reprojection_errors_px", {})
        recomputed = {}
        for camera_id, error in recorded.items():
            if camera_id not in camera_report or camera_report[camera_id].get("status") != "ok":
                continue
            entry = camera_report[camera_id]
            pose_R = np.asarray(entry["extrinsics"]["camera_to_world_R"], dtype=float)
            pose_t = np.asarray(entry["extrinsics"]["camera_to_world_t_mm"], dtype=float)
            # Tie observations are recovered from the reported inlier table.
            observed = point.get("inlier_pixels_px", {}).get(camera_id)
            if observed is None:
                continue
            uv, _, _ = project_world_points(
                X.reshape(1, 3), pose_R, pose_t, entry["intrinsics"]
            )
            recomputed[camera_id] = float(
                np.linalg.norm(np.asarray(observed, dtype=float) - uv[0])
            )
        differences = [
            abs(recomputed[camera_id] - recorded[camera_id])
            for camera_id in recomputed
            if camera_id in recorded
        ]
        tie_checks.append(
            {
                "point_id": point["point_id"],
                "max_error_difference_px": max(differences) if differences else None,
                "cameras_checked": len(differences),
            }
        )
    max_tie_diff = _max_or_none(
        [entry["max_error_difference_px"] for entry in tie_checks]
    )
    checks.append(
        {
            "name": "tie_point_reprojection_recomputed",
            "passed": max_tie_diff is not None and max_tie_diff <= max(tolerance, 1e-8),
            "detail": {
                "point_count": len(tie_checks),
                "max_error_difference_px": max_tie_diff,
            },
        }
    )
    quality = report.get("quality_summary", {})
    checks.append(
        {
            "name": "report_has_required_sections",
            "passed": all(
                key in report
                for key in (
                    "validation",
                    "calibration",
                    "bundle_adjustment",
                    "triangulation",
                    "defects",
                    "quality_summary",
                )
            )
            and quality.get("status") in ("pass", "partial", "fail"),
            "detail": {"quality_status": quality.get("status")},
        }
    )
    ground_truth = report.get("ground_truth_verification", {})
    if ground_truth.get("available"):
        checks.append(
            {
                "name": "ground_truth_verification_passed",
                "passed": bool(ground_truth.get("passed")),
                "detail": {
                    "failed_checks": [
                        check["name"]
                        for check in ground_truth.get("checks", [])
                        if not check.get("passed")
                    ]
                },
            }
        )
    passed = all(check["passed"] for check in checks)
    return {
        "passed": bool(passed),
        "checks": checks,
        "triangulation_checks": tie_checks,
        "report_quality_status": quality.get("status"),
    }

