"""End-to-end calibration runner and JSON report assembly."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from . import __version__
from .data import BoardConfig, sha256_file, validate_dataset
from .errors import CalibrationError
from .geometry import (
    project_world_points,
    rotation_angle_deg,
)
from .pipeline import (
    _ba_problem,
    _reprojection_stats_from_params,
    _stats,
    build_world_board_poses,
    bundle_adjust,
    calibrate_camera,
    initialize_extrinsics,
    relative_pose_table,
    triangulate_tie_points,
)
from .verification import verify_ground_truth


def to_jsonable(value):
    if isinstance(value, dict):
        return {
            str(key): to_jsonable(item)
            for key, item in value.items()
            if not str(key).startswith("_")
        }
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return to_jsonable(value.tolist())
    if isinstance(value, (np.floating, float)):
        number = float(value)
        return number if math.isfinite(number) else None
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, (np.integer, int)):
        return int(value)
    return value


def _camera_validation_report(camera):
    return {
        "camera_id": camera["id"],
        "image_size": [camera["width"], camera["height"]],
        "valid_frame_count": camera["valid_frame_count"],
        "invalid_frame_count": camera["invalid_frame_count"],
        "coverage": camera["coverage"],
        "frames": [
            {
                "frame_id": frame["frame_id"],
                "status": "valid" if frame["valid"] else "invalid",
                "issues": frame["issues"],
                "reported_marker_count": frame["reported_marker_count"],
                "usable_marker_count": frame["usable_marker_count"],
            }
            for frame in camera["frames"]
        ],
    }


def _camera_board_rms(calibrated, camera_id, camera_poses, intrinsics, board_poses):
    errors = []
    for frame_id, _ in calibrated.get(camera_id, {}).get("board_poses", {}).items():
        if frame_id not in board_poses:
            continue
        camera = calibrated[camera_id]["camera"]
        frame = next(
            (entry for entry in camera["frames"] if entry["frame_id"] == frame_id),
            None,
        )
        if frame is None:
            continue
        bp = board_poses[frame_id]
        local_3d = np.column_stack(
            [frame["board_xy"], np.zeros(len(frame["board_xy"]), dtype=float)]
        )
        points_world = local_3d @ bp["R"].T + bp.get("t_mm", bp.get("t"))
        uv, _, _ = project_world_points(
            points_world,
            camera_poses[camera_id]["R"],
            camera_poses[camera_id]["t"],
            intrinsics[camera_id],
        )
        errors.extend(np.linalg.norm(frame["pixels"] - uv, axis=1).tolist())
    return _stats(errors)


def _add_frame_validation_defects(defects, dataset):
    for camera in dataset["cameras"]:
        for frame in camera["frames"]:
            if frame["valid"]:
                continue
            for issue in frame["issues"]:
                defects.append(
                    {
                        "code": issue["code"],
                        "severity": "error",
                        "scope": "frame",
                        "message": issue["message"],
                        "camera_ids": [camera["id"]],
                        "frame_ids": [frame["frame_id"]],
                        "point_ids": [],
                        "metrics": {
                            **issue.get("metrics", {}),
                            "frame_status": "unavailable",
                        },
                    }
                )


def _add_coverage_defects(defects, dataset, thresholds):
    coverage_thresholds = thresholds.get("coverage", {})
    min_board_fraction = float(
        coverage_thresholds.get("min_board_area_fraction", 0.25)
    )
    min_image_fraction = float(
        coverage_thresholds.get("min_image_area_fraction", 0.025)
    )
    min_quadrants = int(coverage_thresholds.get("min_quadrants", 3))
    max_single = float(coverage_thresholds.get("max_single_quadrant_fraction", 0.85))
    for camera in dataset["cameras"]:
        coverage = camera["coverage"]
        if (
            coverage["board_area_fraction"] < min_board_fraction
            or coverage["image_area_fraction"] < min_image_fraction
        ):
            defects.append(
                {
                    "code": "BOARD_COVERAGE_LOW",
                    "severity": "warning",
                    "scope": "camera",
                    "message": "calibration observations cover too little of the board/image",
                    "camera_ids": [camera["id"]],
                    "frame_ids": [],
                    "point_ids": [],
                    "metrics": {
                        "board_area_fraction": coverage["board_area_fraction"],
                        "minimum_board_area_fraction": min_board_fraction,
                        "image_area_fraction": coverage["image_area_fraction"],
                        "minimum_image_area_fraction": min_image_fraction,
                    },
                }
            )
        occupied_quadrants = sum(
            1 for count in coverage["image_quadrant_counts"] if count > 0
        )
        dominant_fraction = max(coverage["image_quadrant_fractions"], default=0.0)
        if occupied_quadrants < min_quadrants or dominant_fraction > max_single:
            defects.append(
                {
                    "code": "COVERAGE_CONCENTRATED",
                    "severity": "warning",
                    "scope": "camera",
                    "message": "observations are concentrated in too few image quadrants",
                    "camera_ids": [camera["id"]],
                    "frame_ids": [],
                    "point_ids": [],
                    "metrics": {
                        "occupied_image_quadrants": occupied_quadrants,
                        "minimum_quadrants": min_quadrants,
                        "dominant_quadrant_fraction": dominant_fraction,
                        "maximum_single_quadrant_fraction": max_single,
                        "quadrant_counts": coverage["image_quadrant_counts"],
                    },
                }
            )


def _defect_from_camera_failure(camera_id, failure):
    return {
        "code": failure["code"],
        "severity": "error",
        "scope": "camera",
        "message": failure["message"],
        "camera_ids": [camera_id],
        "frame_ids": failure.get("metrics", {}).get("degenerate_frames", []),
        "point_ids": [],
        "metrics": failure.get("metrics", {}),
    }


def build_report(
    observation_document,
    board,
    thresholds,
    input_meta,
    board_path,
    max_iterations,
    convergence,
    seed,
    ground_truth=None,
):
    dataset = validate_dataset(observation_document, board, thresholds)
    defects = []
    _add_frame_validation_defects(defects, dataset)
    _add_coverage_defects(defects, dataset, thresholds)
    calibration_results = {}
    for camera in dataset["cameras"]:
        calibration_results[camera["id"]] = calibrate_camera(camera, board, thresholds)
    calibrated_ok = {
        camera_id: result
        for camera_id, result in calibration_results.items()
        if result["status"] == "ok"
    }
    for camera_id, result in calibration_results.items():
        if result["status"] == "ok":
            for frame_id in result.get("degenerate_frames", []):
                diagnostic = result.get("frame_diagnostics", {}).get(frame_id, {})
                defects.append(
                    {
                        "code": "DEGENERATE_FRAME_POSE",
                        "severity": "warning",
                        "scope": "frame",
                        "message": "board pose is near frontoparallel for this camera and was excluded from intrinsic fitting",
                        "camera_ids": [camera_id],
                        "frame_ids": [frame_id],
                        "point_ids": [],
                        "metrics": {
                            "tilt_deg": diagnostic.get("tilt_deg"),
                            "minimum_tilt_deg": thresholds.get("degenerate_tilt_deg", 4.0),
                            "projected_area_fraction": diagnostic.get("projected_area_fraction"),
                        },
                    }
                )
        else:
            for failure in result.get("failure_reasons", []):
                defects.append(_defect_from_camera_failure(camera_id, failure))

    reference_camera = None
    active_camera_ids = []
    camera_poses = {}
    intrinsics = {}
    board_poses_world = {}
    relative_poses = []
    ba_report = {
        "status": "not_run",
        "max_iterations": int(max_iterations),
        "convergence_threshold": float(convergence),
        "iterations": [],
        "before": None,
        "after": None,
        "parameter_counts": {},
    }
    accepted_points = []
    rejected_points = []
    final_camera_entries = []
    active_lookup = {}
    if calibrated_ok:
        reference_camera = sorted(
            calibrated_ok,
            key=lambda camera_id: (
                -len(calibrated_ok[camera_id].get("board_poses", {})),
                camera_id,
            ),
        )[0]
        extrinsics_initial, links = initialize_extrinsics(
            calibrated_ok, reference_camera
        )
        for camera_id, result in calibrated_ok.items():
            if camera_id not in extrinsics_initial:
                failure = {
                    "code": "NO_SYNCHRONIZED_BOARD_LINK",
                    "message": "camera could not be linked to the reference camera through a synchronized board pose",
                    "metrics": {},
                }
                result.setdefault("failure_reasons", []).append(failure)
                result["extrinsics_status"] = "failed"
                defects.append(_defect_from_camera_failure(camera_id, failure))
        active_lookup = {
            camera_id: result
            for camera_id, result in calibrated_ok.items()
            if camera_id in extrinsics_initial
        }
        active_camera_ids = sorted(active_lookup)
        camera_poses = {
            camera_id: {
                "R": extrinsics_initial[camera_id]["R"],
                "t": extrinsics_initial[camera_id]["t"],
            }
            for camera_id in active_camera_ids
        }
        intrinsics = {
            camera_id: active_lookup[camera_id]["intrinsics"]
            for camera_id in active_camera_ids
        }
        board_poses_world = build_world_board_poses(active_lookup, camera_poses)
        relative_poses = relative_pose_table(
            camera_poses, active_camera_ids, thresholds
        )
        accepted_points, rejected_points = triangulate_tie_points(
            dataset["tie_points"], camera_poses, intrinsics, thresholds, ransac_seed=seed
        )
        if len(active_camera_ids) >= 1:
            problem = _ba_problem(
                active_lookup,
                camera_poses,
                intrinsics,
                board_poses_world,
                accepted_points,
                reference_camera,
                thresholds,
            )
            before = _reprojection_stats_from_params(problem, problem["x0"])
            result = bundle_adjust(problem, max_iterations, convergence)
            after = _reprojection_stats_from_params(problem, result["x"])
            intr_final, poses_final, board_poses_final, point_values = problem["unpack"](
                result["x"]
            )
            intrinsics = intr_final
            camera_poses = poses_final
            board_poses_world = {
                frame_id: {
                    "R": pose["R"],
                    "t_mm": pose["t"],
                    "source_cameras": board_poses_world[frame_id].get(
                        "source_cameras", []
                    ),
                    "source_count": board_poses_world[frame_id].get("source_count", 0),
                }
                for frame_id, pose in board_poses_final.items()
            }
            relative_poses = relative_pose_table(
                camera_poses, active_camera_ids, thresholds
            )
            accepted_points, rejected_points = triangulate_tie_points(
                dataset["tie_points"], camera_poses, intrinsics, thresholds, ransac_seed=seed
            )
            ba_report = {
                "status": "converged" if result["converged"] else "iteration_limit",
                "max_iterations": int(max_iterations),
                "convergence_threshold": float(convergence),
                "iterations": result["iterations"],
                "before": before,
                "after": after,
                "converged": bool(result["converged"]),
                "parameter_counts": {
                    "intrinsics": len(problem["layout"]["intrinsics"]),
                    "extrinsics": len(problem["layout"]["extrinsics"]),
                    "board_poses": len(problem["layout"]["board_poses"]),
                    "tie_points_3d": len(problem["layout"]["points"]),
                    "total": len(problem["x0"]),
                },
                "residual_counts": {
                    "board_coordinates": problem["board_residual_count"],
                    "tie_point_coordinates": problem["tie_residual_count"],
                    "distortion_priors": 2 * len(active_camera_ids),
                    "total": problem["residual_count"],
                },
                "residual_definition": "sqrt(mean((observed_pixel - projected_pixel)^2)) over scalar pixel coordinates; prior terms are included only in LM cost, not in reprojection statistics",
                "initial_cost": float(
                    np.dot(problem["residual"](problem["x0"]), problem["residual"](problem["x0"]))
                ),
                "final_cost": float(result["cost"]),
                "rms_reduction_fraction": (
                    float(
                        1.0
                        - after["all"]["rms"] / before["all"]["rms"]
                    )
                    if before["all"]["rms"] and after["all"]["rms"] is not None
                    else None
                ),
            }
            if not result["converged"]:
                defects.append(
                    {
                        "code": "BUNDLE_ADJUSTMENT_ITERATION_LIMIT",
                        "severity": "warning",
                        "scope": "bundle_adjustment",
                        "message": "bundle adjustment reached the configured iteration limit before convergence",
                        "camera_ids": active_camera_ids,
                        "frame_ids": [],
                        "point_ids": [],
                        "metrics": {
                            "max_iterations": int(max_iterations),
                            "last_residual_rms": result["iterations"][-1][
                                "residual_rms"
                            ]
                            if result["iterations"]
                            else None,
                        },
                    }
                )
    else:
        defects.append(
            {
                "code": "ALL_CAMERAS_FAILED",
                "severity": "error",
                "scope": "global",
                "message": "no camera completed intrinsic calibration",
                "camera_ids": sorted(calibration_results),
                "frame_ids": [],
                "point_ids": [],
                "metrics": {
                    "camera_count": len(calibration_results),
                    "calibrated_camera_count": 0,
                },
            }
        )

    if len(active_camera_ids) == 1:
        defects.append(
            {
                "code": "INSUFFICIENT_CALIBRATED_CAMERAS",
                "severity": "error",
                "scope": "global",
                "message": "at least two calibrated cameras are required for relative pose and triangulation",
                "camera_ids": active_camera_ids,
                "frame_ids": [],
                "point_ids": [],
                "metrics": {"active_cameras": len(active_camera_ids), "minimum": 2},
            }
        )

    for row in relative_poses:
        if row["degenerate"]:
            defects.append(
                {
                    "code": "RELATIVE_POSE_DEGENERATE",
                    "severity": "warning",
                    "scope": "camera_pair",
                    "message": "camera pair has insufficient baseline or relative pose separation",
                    "camera_ids": [row["from_camera"], row["to_camera"]],
                    "frame_ids": [],
                    "point_ids": [],
                    "metrics": {
                        "baseline_mm": row["baseline_mm"],
                        "rotation_angle_deg": row["rotation_angle_deg"],
                        "optical_axis_angle_deg": row["optical_axis_angle_deg"],
                        "criteria": row["criteria"],
                    },
                }
            )

    distortion_thresholds = thresholds.get("distortion", {})
    k1_range = distortion_thresholds.get("k1_range", [-0.6, 0.6])
    k2_range = distortion_thresholds.get("k2_range", [-0.2, 0.2])
    principal_margin = float(
        distortion_thresholds.get("principal_point_margin_fraction", 0.35)
    )
    for camera_id in active_camera_ids:
        intr = intrinsics[camera_id]
        camera = active_lookup[camera_id]["camera"]
        if not (float(k1_range[0]) <= intr["k1"] <= float(k1_range[1])):
            defects.append(
                {
                    "code": "DISTORTION_COEFFICIENT_OUT_OF_RANGE",
                    "severity": "error",
                    "scope": "camera",
                    "message": "estimated k1 is outside the configured plausible range",
                    "camera_ids": [camera_id],
                    "frame_ids": [],
                    "point_ids": [],
                    "metrics": {
                        "coefficient": "k1",
                        "value": intr["k1"],
                        "allowed_range": k1_range,
                    },
                }
            )
        if not (float(k2_range[0]) <= intr["k2"] <= float(k2_range[1])):
            defects.append(
                {
                    "code": "DISTORTION_COEFFICIENT_OUT_OF_RANGE",
                    "severity": "error",
                    "scope": "camera",
                    "message": "estimated k2 is outside the configured plausible range",
                    "camera_ids": [camera_id],
                    "frame_ids": [],
                    "point_ids": [],
                    "metrics": {
                        "coefficient": "k2",
                        "value": intr["k2"],
                        "allowed_range": k2_range,
                    },
                }
            )
        if (
            intr["cx"] < -principal_margin * camera["width"]
            or intr["cx"] > (1.0 + principal_margin) * camera["width"]
            or intr["cy"] < -principal_margin * camera["height"]
            or intr["cy"] > (1.0 + principal_margin) * camera["height"]
        ):
            defects.append(
                {
                    "code": "PRINCIPAL_POINT_OUTSIDE_IMAGE",
                    "severity": "error",
                    "scope": "camera",
                    "message": "estimated principal point is implausibly far outside the image",
                    "camera_ids": [camera_id],
                    "frame_ids": [],
                    "point_ids": [],
                    "metrics": {
                        "cx_px": intr["cx"],
                        "cy_px": intr["cy"],
                        "image_size": [camera["width"], camera["height"]],
                    },
                }
            )

    triangulation_thresholds = thresholds.get("triangulation", {})
    outlier_threshold = float(
        triangulation_thresholds.get("outlier_threshold_px", 6.0)
    )
    for point in accepted_points:
        if point.get("outlier_cameras"):
            defects.append(
                {
                    "code": "TIE_POINT_OUTLIER_CAMERA",
                    "severity": "warning",
                    "scope": "tie_point",
                    "message": "RANSAC rejected at least one same-name observation for this 3D point",
                    "camera_ids": point["outlier_cameras"],
                    "frame_ids": [],
                    "point_ids": [point["point_id"]],
                    "metrics": {
                        "participating_cameras": point["participating_cameras"],
                        "reprojection_errors_px": point["reprojection_errors_px"],
                        "outlier_reprojection_errors_px": point.get(
                            "outlier_reprojection_errors_px", {}
                        ),
                        "reprojection_max_px": point["reprojection_max_px"],
                        "outlier_threshold_px": outlier_threshold,
                    },
                }
            )
        if point["reprojection_max_px"] > outlier_threshold:
            defects.append(
                {
                    "code": "TIE_POINT_HIGH_REPROJECTION_ERROR",
                    "severity": "warning",
                    "scope": "tie_point",
                    "message": "accepted tie point exceeds the per-point reprojection error threshold",
                    "camera_ids": point["participating_cameras"],
                    "frame_ids": [],
                    "point_ids": [point["point_id"]],
                    "metrics": {
                        "reprojection_max_px": point["reprojection_max_px"],
                        "threshold_px": outlier_threshold,
                    },
                }
            )
    rejection_codes = {
        "INSUFFICIENT_OBSERVATIONS": "TIE_POINT_INSUFFICIENT_OBSERVATIONS",
        "INSUFFICIENT_INLIERS": "TIE_POINT_INSUFFICIENT_INLIERS",
        "INSUFFICIENT_PARALLAX": "TIE_POINT_LOW_PARALLAX",
        "NEGATIVE_DEPTH": "TIE_POINT_NEGATIVE_DEPTH",
        "REPROJECTION_OUTLIER": "TIE_POINT_HIGH_REPROJECTION_ERROR",
        "TRIANGULATION_FAILED": "TIE_POINT_TRIANGULATION_FAILED",
        "UNCERTAINTY_ESTIMATION_FAILED": "TIE_POINT_UNCERTAINTY_FAILED",
    }
    for rejection in rejected_points:
        defects.append(
            {
                "code": rejection_codes.get(
                    rejection["reason"], "TIE_POINT_REJECTED"
                ),
                "severity": "error"
                if rejection["reason"] in ("NEGATIVE_DEPTH",)
                else "warning",
                "scope": "tie_point",
                "message": f"same-name point rejected: {rejection['reason']}",
                "camera_ids": rejection.get("metrics", {}).get(
                    "inlier_cameras",
                    rejection.get("metrics", {}).get("outlier_cameras", []),
                ),
                "frame_ids": [],
                "point_ids": [rejection["point_id"]],
                "metrics": rejection.get("metrics", {}),
            }
        )

    camera_status = {}
    for camera in dataset["cameras"]:
        camera_id = camera["id"]
        calibration = calibration_results[camera_id]
        entry = {
            "camera_id": camera_id,
            "status": "ok" if camera_id in active_camera_ids else "failed",
            "intrinsics": None,
            "extrinsics": None,
            "intrinsics_status": calibration["status"],
            "extrinsics_status": calibration.get("extrinsics_status", "not_attempted"),
            "failure_reasons": calibration.get("failure_reasons", []),
            "calibrated_frames": sorted(calibration.get("board_poses", {})),
            "effective_frame_ids": sorted(calibration.get("board_poses", {})),
            "degenerate_frames": calibration.get("degenerate_frames", []),
            "frame_diagnostics": [],
            "calibration_rms_px": calibration.get("optimization", {}).get(
                "final_rms_px"
            )
            if calibration.get("optimization")
            else None,
        }
        for frame_id, diagnostic in calibration.get("frame_diagnostics", {}).items():
            entry["frame_diagnostics"].append(
                {
                    "frame_id": frame_id,
                    "homography_ok": diagnostic.get("homography_ok"),
                    "homography_condition": diagnostic.get("homography_condition"),
                    "tilt_deg": diagnostic.get("tilt_deg"),
                    "projected_area_fraction": diagnostic.get(
                        "projected_area_fraction"
                    ),
                    "degenerate_for_camera": diagnostic.get(
                        "degenerate_for_camera", False
                    ),
                    "final_reprojection_rms_px": diagnostic.get(
                        "final_reprojection_rms_px"
                    ),
                }
            )
        if camera_id in active_camera_ids:
            pose = camera_poses[camera_id]
            entry["intrinsics"] = {
                **intrinsics[camera_id],
                "model": "pinhole_radial_k1_k2",
                "skew": 0.0,
            }
            entry["extrinsics"] = {
                "convention": "camera_to_world",
                "camera_to_world_R": pose["R"],
                "camera_to_world_t_mm": pose["t"],
                "camera_center_mm": pose["t"],
                "world_to_camera_R": pose["R"].T,
                "world_to_camera_t_mm": -pose["R"].T @ pose["t"],
                "initial_sources": extrinsics_initial[camera_id].get("sources", []),
                "initial_rotation_spread_deg": extrinsics_initial[camera_id].get(
                    "rotation_spread_deg"
                ),
                "initial_translation_spread_mm": extrinsics_initial[camera_id].get(
                    "translation_spread_mm"
                ),
            }
            entry["extrinsics_status"] = "ok"
            entry["calibration_rms_px"] = _camera_board_rms(
                active_lookup,
                camera_id,
                camera_poses,
                intrinsics,
                board_poses_world,
            )
        elif calibration["status"] == "ok":
            entry["intrinsics"] = {
                **calibration["intrinsics"],
                "model": "pinhole_radial_k1_k2",
                "skew": 0.0,
            }
            entry["extrinsics_status"] = "failed"
        camera_status[camera_id] = entry["status"]
        final_camera_entries.append(entry)

    error_count = sum(1 for defect in defects if defect["severity"] == "error")
    warning_count = sum(1 for defect in defects if defect["severity"] == "warning")
    if len(active_camera_ids) < 2 or ba_report["status"] in ("not_run",):
        quality_status = "fail"
    elif error_count > 0:
        quality_status = "partial"
    elif warning_count > 0:
        quality_status = "partial"
    else:
        quality_status = "pass"
    usable_for_measurement = (
        len(active_camera_ids) >= 2
        and ba_report["status"] in ("converged", "iteration_limit")
        and len(accepted_points) >= 1
        and ba_report.get("after", {}).get("all", {}).get("rms") is not None
    )
    quality_summary = {
        "status": quality_status,
        "usable_for_measurement": bool(usable_for_measurement),
        "reference_camera": reference_camera,
        "active_cameras": active_camera_ids,
        "failed_cameras": [
            camera_id
            for camera_id in sorted(calibration_results)
            if camera_id not in active_camera_ids
        ],
        "defect_counts": {
            "error": error_count,
            "warning": warning_count,
            "total": len(defects),
        },
        "board_reprojection_rms_before_px": (ba_report.get("before") or {})
        .get("board_points", {})
        .get("rms"),
        "board_reprojection_rms_after_px": (ba_report.get("after") or {})
        .get("board_points", {})
        .get("rms"),
        "accepted_tie_points": len(accepted_points),
        "rejected_tie_points": len(rejected_points),
        "criteria": {
            "minimum_active_cameras": 2,
            "bundle_adjustment_required": True,
            "at_least_one_accepted_tie_point": True,
        },
    }

    report = {
        "schema_version": "1.0",
        "report_type": "multicamera_calibration_quality_report",
        "software": {
            "name": "multicam_calib",
            "version": __version__,
        },
        "input": {
            **input_meta,
            "board_path": str(board_path),
            "board_sha256": sha256_file(board_path),
            "ground_truth_available": ground_truth is not None,
        },
        "configuration": {
            "max_iterations": int(max_iterations),
            "convergence_threshold": float(convergence),
            "seed": int(seed),
            "thresholds": thresholds,
            "verifier_tolerance": float(thresholds.get("verifier_tolerance", 1e-6)),
        },
        "board": board.summary(),
        "validation": {
            "cameras": [_camera_validation_report(camera) for camera in dataset["cameras"]],
            "global_issues": dataset["global_issues"],
        },
        "calibration": {
            "status": "ok"
            if len(active_camera_ids) == len(dataset["cameras"])
            else "partial"
            if active_camera_ids
            else "failed",
            "reference_camera": reference_camera,
            "reference_frame": "reference camera coordinates"
            if reference_camera
            else None,
            "cameras": final_camera_entries,
            "relative_poses": relative_poses,
            "world_board_poses": board_poses_world,
        },
        "bundle_adjustment": ba_report,
        "triangulation": {
            "settings": {
                **thresholds.get("triangulation", {}),
                "seed": int(seed),
                "mode": "deterministic exhaustive minimal-set consensus when pair count <= max_minimal_sets; otherwise seeded random minimal-set sampling",
            },
            "accepted": accepted_points,
            "rejected": rejected_points,
            "statistics": {
                "accepted_count": len(accepted_points),
                "rejected_count": len(rejected_points),
                "accepted_reprojection_rms_px": _stats(
                    [
                        point["reprojection_rms_px"]
                        for point in accepted_points
                    ]
                ),
                "accepted_uncertainty_sigma_mm": _stats(
                    [
                        point["uncertainty"]["sigma_trace_mm"]
                        for point in accepted_points
                    ]
                ),
            },
        },
        "defects": defects,
        "quality_summary": quality_summary,
    }
    if ground_truth is not None:
        report["ground_truth_verification"] = verify_ground_truth(
            ground_truth,
            board,
            reference_camera,
            camera_status,
            intrinsics,
            camera_poses,
            accepted_points,
            rejected_points,
            defects,
            relative_poses,
            thresholds,
        )
    else:
        report["ground_truth_verification"] = {"available": False}
    return to_jsonable(report)


def write_report(report, report_path):
    path = Path(report_path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, indent=2, ensure_ascii=False, allow_nan=False)
            handle.write("\n")
    except OSError as exc:
        raise CalibrationError(
            "REPORT_WRITE_FAILED",
            f"cannot write calibration report: {exc}",
            {"path": str(path)},
            exit_code=5,
        ) from exc
    return str(path)

