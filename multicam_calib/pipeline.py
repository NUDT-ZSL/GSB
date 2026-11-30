"""Calibration, bundle adjustment, triangulation and quality analysis."""

from __future__ import annotations

import math
from collections import defaultdict, deque
from itertools import combinations

import numpy as np

from .geometry import (
    EPS,
    angular_parallax_deg,
    average_rotations,
    estimate_homography,
    finite_difference_jacobian,
    homography_condition,
    hull_area,
    intrinsics_to_matrix,
    intrinsics_vector,
    levenberg_marquardt,
    point_uncertainty,
    pose_from_homography,
    project_camera_points,
    project_world_points,
    rotation_angle_deg,
    rotvec_from_matrix,
    rodrigues,
    triangulate_linear,
    undistort_pixels,
    vector_angle_deg,
    vector_to_intrinsics,
    zhang_intrinsics,
)


def _stats(values):
    values = np.asarray(values, dtype=float).reshape(-1)
    values = values[np.isfinite(values)]
    if len(values) == 0:
        return {
            "count": 0,
            "rms": None,
            "mean": None,
            "median": None,
            "p95": None,
            "max": None,
        }
    return {
        "count": int(len(values)),
        "rms": float(math.sqrt(float(np.mean(values * values)))),
        "mean": float(np.mean(values)),
        "median": float(np.median(values)),
        "p95": float(np.percentile(values, 95)),
        "max": float(np.max(values)),
    }


def _failure(code, message, metrics=None):
    return {
        "code": code,
        "message": message,
        "metrics": metrics or {},
    }


def _film_steps(x, groups):
    steps = np.empty_like(x)
    for start, end, kind, _ in groups:
        if kind == "intrinsics":
            for offset in range(4):
                steps[start + offset] = max(1e-3, abs(x[start + offset]) * 1e-6)
            steps[start + 4] = 1e-7
            steps[start + 5] = 1e-7
        elif kind == "rotation":
            steps[start : start + 3] = 1e-7
        elif kind == "translation":
            steps[start : start + 3] = np.maximum(1e-6, np.abs(x[start : start + 3]) * 1e-6)
        elif kind == "point":
            steps[start : start + 3] = np.maximum(1e-5, np.abs(x[start : start + 3]) * 1e-6)
        else:
            steps[start:end] = 1e-6
    return steps


def _intrinsics_initializations(camera, homographies):
    starts = []
    zhang, zhang_ok = zhang_intrinsics(
        homographies, (camera["width"], camera["height"])
    )
    scalar = max(camera["width"], camera["height"])
    if zhang_ok:
        starts.append(("zhang_homography_constraints", zhang))
    for factor in (1.05, 1.18):
        starts.append(
            (
                f"image_scale_prior_{factor:.2f}",
                {
                    "fx": factor * scalar,
                    "fy": factor * scalar,
                    "cx": camera["width"] * 0.5,
                    "cy": camera["height"] * 0.5,
                    "k1": 0.0,
                    "k2": 0.0,
                },
            )
        )
    return starts


def _board_frame_homographies(camera, board, thresholds):
    homographies = []
    diagnostics = {}
    max_condition = float(thresholds.get("max_homography_condition", 1e8))
    for frame in camera["frames"]:
        if not frame["valid"]:
            continue
        try:
            H, singular_values = estimate_homography(frame["board_xy"], frame["pixels"])
        except (ValueError, np.linalg.LinAlgError) as exc:
            diagnostics[frame["frame_id"]] = {
                "frame_id": frame["frame_id"],
                "homography_ok": False,
                "issue": f"homography failed: {exc}",
            }
            continue
        condition = homography_condition(singular_values)
        entry = {
            "frame_id": frame["frame_id"],
            "homography": H,
            "homography_condition": float(condition),
            "homography_ok": bool(condition <= max_condition),
        }
        diagnostics[frame["frame_id"]] = entry
        if entry["homography_ok"]:
            homographies.append((frame, H))
    return homographies, diagnostics


def _intrinsic_residual_function(frames, distortion_regularization):
    starts_by_frame = {
        frame["frame_id"]: 6 + 6 * index for index, frame in enumerate(frames)
    }
    reprojection_residuals = sum(2 * len(frame["pixels"]) for frame in frames)
    total_residuals = reprojection_residuals + 2
    k1_sigma, k2_sigma = distortion_regularization
    observations = [frame["pixels"] for frame in frames]

    def residual(x):
        intr = vector_to_intrinsics(x[:6])
        output = np.empty(total_residuals, dtype=float)
        cursor = 0
        for frame, obs in zip(frames, observations):
            start = starts_by_frame[frame["frame_id"]]
            R = rodrigues(x[start : start + 3])
            t = x[start + 3 : start + 6]
            local_3d = np.column_stack(
                [frame["board_xy"], np.zeros(len(frame["board_xy"]), dtype=float)]
            )
            points_camera = local_3d @ R.T + t
            uv, z = project_camera_points(points_camera, intr)
            if not np.isfinite(uv).all() or np.any(z <= 1e-6):
                return np.full(total_residuals, 1e8, dtype=float)
            count = len(obs)
            output[cursor : cursor + 2 * count] = (obs - uv).reshape(-1)
            cursor += 2 * count
        output[reprojection_residuals] = intr["k1"] / max(k1_sigma, EPS)
        output[reprojection_residuals + 1] = intr["k2"] / max(k2_sigma, EPS)
        return output

    return residual


def _optimize_intrinsics(camera, board, homographies, start_name, start_intrinsics, thresholds):
    camera_thresholds = thresholds.get("intrinsics", {})
    max_iterations = int(camera_thresholds.get("max_iterations", 80))
    convergence = float(camera_thresholds.get("convergence", 1e-9))
    k1_sigma = float(camera_thresholds.get("k1_prior_sigma", 0.15))
    k2_sigma = float(camera_thresholds.get("k2_prior_sigma", 0.04))
    K = intrinsics_to_matrix(start_intrinsics)
    frames = []
    initial_poses = {}
    for frame, H in homographies:
        R, t = pose_from_homography(H, K)
        frames.append(frame)
        initial_poses[frame["frame_id"]] = (R, t)
    x = np.concatenate(
        [
            intrinsics_vector(start_intrinsics),
            *[
                np.concatenate([rotvec_from_matrix(initial_poses[frame["frame_id"]][0]), initial_poses[frame["frame_id"]][1]])
                for frame in frames
            ],
        ]
    )
    groups = [(0, 6, "intrinsics", None)]
    for index in range(len(frames)):
        start = 6 + 6 * index
        groups.append((start, start + 3, "rotation", None))
        groups.append((start + 3, start + 6, "translation", None))
    steps = _film_steps(x, groups)
    residual = _intrinsic_residual_function(frames, (k1_sigma, k2_sigma))

    def jacobian(values):
        return finite_difference_jacobian(residual, values, steps)

    try:
        result = levenberg_marquardt(
            x,
            residual,
            jacobian,
            max_iterations=max_iterations,
            convergence=convergence,
        )
    except (ValueError, np.linalg.LinAlgError) as exc:
        return {
            "ok": False,
            "start": start_name,
            "error": str(exc),
        }
    intr = vector_to_intrinsics(result["x"][:6])
    poses = {}
    rms_values = []
    min_depth = float("inf")
    for index, frame in enumerate(frames):
        start = 6 + 6 * index
        R = rodrigues(result["x"][start : start + 3])
        t = result["x"][start + 3 : start + 6]
        local_3d = np.column_stack(
            [frame["board_xy"], np.zeros(len(frame["board_xy"]), dtype=float)]
        )
        uv, z = project_camera_points(local_3d @ R.T + t, intr)
        rms = float(math.sqrt(float(np.mean(np.sum((uv - frame["pixels"]) ** 2, axis=1)))))
        rms_values.append(rms)
        min_depth = min(min_depth, float(np.min(z)))
        poses[frame["frame_id"]] = {"R": R, "t": t, "rms_px": rms, "min_depth_mm": float(np.min(z))}
    width, height = camera["width"], camera["height"]
    reasonable = (
        intr["fx"] > 0
        and intr["fy"] > 0
        and 0.2 * max(width, height) < intr["fx"] < 8.0 * max(width, height)
        and 0.2 * max(width, height) < intr["fy"] < 8.0 * max(width, height)
        and -0.5 * width < intr["cx"] < 1.5 * width
        and -0.5 * height < intr["cy"] < 1.5 * height
        and abs(intr["k1"]) < 1.0
        and abs(intr["k2"]) < 0.5
        and min_depth > 0
    )
    return {
        "ok": bool(reasonable),
        "start": start_name,
        "intrinsics": intr,
        "poses": poses,
        "rms": float(math.sqrt(float(np.mean(np.square(rms_values))))),
        "cost": float(result["cost"]),
        "iterations": result["iterations"],
        "converged": bool(result["converged"]),
        "frame_rms_px": _stats(rms_values),
        "min_depth_mm": float(min_depth),
        "error": None if reasonable else "optimized parameters are outside physical bounds",
    }


def calibrate_camera(camera, board, thresholds):
    valid_frames = [frame for frame in camera["frames"] if frame["valid"]]
    failures = []
    min_valid = int(thresholds.get("min_valid_frames_per_camera", 3))
    min_effective = int(thresholds.get("min_effective_frames_per_camera", 3))
    if len(valid_frames) < min_valid:
        failures.append(
            _failure(
                "INSUFFICIENT_VALID_FRAMES",
                "camera has too few valid frames for intrinsic calibration",
                {"valid_frames": len(valid_frames), "minimum": min_valid},
            )
        )
        return {
            "status": "failed",
            "failure_reasons": failures,
            "intrinsics": None,
            "board_poses": {},
            "frame_diagnostics": {},
            "optimization": None,
        }
    homographies, diagnostics = _board_frame_homographies(camera, board, thresholds)
    if len(homographies) < min_valid:
        failures.append(
            _failure(
                "INSUFFICIENT_USABLE_HOMOGRAPHIES",
                "too few frames produced a well-conditioned plane homography",
                {"usable_homographies": len(homographies), "minimum": min_valid},
            )
        )
    initial_starts = _intrinsics_initializations(camera, [entry[1] for entry in homographies])
    initial_K = initial_starts[0][1] if initial_starts else None
    if initial_K is None:
        failures.append(
            _failure(
                "INTRINSICS_INITIALIZATION_FAILED",
                "could not initialize camera intrinsics from its own observations",
            )
        )
        return {
            "status": "failed",
            "failure_reasons": failures,
            "intrinsics": None,
            "board_poses": {},
            "frame_diagnostics": diagnostics,
            "optimization": None,
        }

    degenerate_tilt = float(thresholds.get("degenerate_tilt_deg", 4.0))
    min_frame_area = float(thresholds.get("min_frame_area_fraction", 0.002))
    effective_homographies = []
    degenerate_frames = []
    K_initial = intrinsics_to_matrix(initial_K)
    for frame, H in homographies:
        R, t = pose_from_homography(H, K_initial)
        local_3d = np.column_stack(
            [frame["board_xy"], np.zeros(len(frame["board_xy"]), dtype=float)]
        )
        uv, z = project_camera_points(local_3d @ R.T + t, initial_K)
        area_fraction = hull_area(uv) / max(camera["width"] * camera["height"], 1.0)
        tilt = math.degrees(math.acos(float(np.clip(abs(R[2, 2]), 0.0, 1.0))))
        entry = diagnostics[frame["frame_id"]]
        entry.update(
            {
                "tilt_deg": float(tilt),
                "projected_area_fraction": float(area_fraction),
                "initial_reprojection_rms_px": float(
                    math.sqrt(float(np.mean(np.sum((uv - frame["pixels"]) ** 2, axis=1))))
                ),
                "pose_initialized": True,
            }
        )
        is_degenerate = tilt < degenerate_tilt or area_fraction < min_frame_area or np.any(z <= 0)
        entry["degenerate_for_camera"] = bool(is_degenerate)
        if is_degenerate:
            degenerate_frames.append(frame["frame_id"])
        else:
            effective_homographies.append((frame, H))
    if len(effective_homographies) < min_effective:
        failures.append(
            _failure(
                "INSUFFICIENT_EFFECTIVE_FRAMES",
                "too few non-degenerate board poses remain after pose screening",
                {
                    "effective_frames": len(effective_homographies),
                    "minimum": min_effective,
                    "degenerate_frames": degenerate_frames,
                    "degenerate_tilt_threshold_deg": degenerate_tilt,
                },
            )
        )

    normals = []
    for frame, H in effective_homographies:
        R, _ = pose_from_homography(H, K_initial)
        normals.append(R[:, 2])
    max_normal_angle = 0.0
    if len(normals) >= 2:
        max_normal_angle = max(
            vector_angle_deg(normals[i], normals[j]) for i, j in combinations(range(len(normals)), 2)
        )
    min_tilt_diversity = float(thresholds.get("min_camera_tilt_diversity_deg", 8.0))
    if len(normals) >= 2 and max_normal_angle < min_tilt_diversity:
        failures.append(
            _failure(
                "DEGENERATE_CAMERA_POSE",
                "board normals observed by this camera have insufficient angular diversity",
                {
                    "max_pairwise_normal_angle_deg": max_normal_angle,
                    "minimum": min_tilt_diversity,
                },
            )
        )
    if failures:
        return {
            "status": "failed",
            "failure_reasons": failures,
            "intrinsics": None,
            "board_poses": {},
            "frame_diagnostics": diagnostics,
            "degenerate_frames": degenerate_frames,
            "optimization": None,
        }

    zhang_effective, _ = zhang_intrinsics(
        [entry[1] for entry in effective_homographies],
        (camera["width"], camera["height"]),
    )
    starts = []
    if zhang_effective is not None:
        starts.append(("zhang_homography_constraints", zhang_effective))
    starts.extend(initial_starts)
    candidates = []
    for start_name, start_intrinsics in starts:
        candidate = _optimize_intrinsics(
            camera,
            board,
            effective_homographies,
            start_name,
            start_intrinsics,
            thresholds,
        )
        candidates.append(candidate)
    valid_candidates = [candidate for candidate in candidates if candidate.get("ok")]
    chosen = min(valid_candidates, key=lambda item: item["cost"]) if valid_candidates else min(
        candidates, key=lambda item: item.get("cost", float("inf"))
    )
    max_rms = float(thresholds.get("intrinsics", {}).get("max_rms_px", 3.0))
    if not chosen.get("ok"):
        failures.append(
            _failure(
                "INTRINSICS_OPTIMIZATION_FAILED",
                "intrinsic optimization did not produce a physically valid camera",
                {"detail": chosen.get("error")},
            )
        )
    elif chosen["rms"] > max_rms:
        failures.append(
            _failure(
                "INTRINSICS_HIGH_REPROJECTION_ERROR",
                "intrinsic calibration residual exceeds threshold",
                {"rms_px": chosen["rms"], "maximum": max_rms},
            )
        )
    if failures:
        return {
            "status": "failed",
            "failure_reasons": failures,
            "intrinsics": None,
            "board_poses": {},
            "frame_diagnostics": diagnostics,
            "degenerate_frames": degenerate_frames,
            "optimization": {
                "best_start": chosen.get("start"),
                "best_rms_px": chosen.get("rms"),
                "starts_evaluated": [
                    {"start": item.get("start"), "ok": item.get("ok"), "rms_px": item.get("rms"), "error": item.get("error")}
                    for item in candidates
                ],
            },
        }
    intr = chosen["intrinsics"]
    # Recompute frame diagnostics with the final camera model.
    for frame, _ in effective_homographies:
        pose = chosen["poses"][frame["frame_id"]]
        local_3d = np.column_stack(
            [frame["board_xy"], np.zeros(len(frame["board_xy"]), dtype=float)]
        )
        uv, z = project_camera_points(local_3d @ pose["R"].T + pose["t"], intr)
        area_fraction = hull_area(uv) / max(camera["width"] * camera["height"], 1.0)
        tilt = math.degrees(
            math.acos(float(np.clip(abs(pose["R"][2, 2]), 0.0, 1.0)))
        )
        diagnostics[frame["frame_id"]].update(
            {
                "tilt_deg": float(tilt),
                "projected_area_fraction": float(area_fraction),
                "final_reprojection_rms_px": float(
                    math.sqrt(float(np.mean(np.sum((uv - frame["pixels"]) ** 2, axis=1))))
                ),
                "min_depth_mm": float(np.min(z)),
            }
        )
    return {
        "status": "ok",
        "camera": camera,
        "failure_reasons": [],
        "intrinsics": intr,
        "board_poses": {
            frame_id: {
                "R": pose["R"],
                "t": pose["t"],
                "rms_px": pose["rms_px"],
                "min_depth_mm": pose["min_depth_mm"],
            }
            for frame_id, pose in chosen["poses"].items()
        },
        "frame_diagnostics": diagnostics,
        "degenerate_frames": degenerate_frames,
        "optimization": {
            "best_start": chosen["start"],
            "initial_intrinsics": starts[[name for name, _ in starts].index(chosen["start"])][1],
            "final_rms_px": chosen["rms"],
            "converged": chosen["converged"],
            "iterations": chosen["iterations"],
            "starts_evaluated": [
                {
                    "start": item.get("start"),
                    "ok": item.get("ok"),
                    "rms_px": item.get("rms"),
                    "converged": item.get("converged"),
                    "error": item.get("error"),
                }
                for item in candidates
            ],
        },
    }


def _common_frame_links(calibrated):
    links = {}
    camera_ids = sorted(calibrated)
    for a, b in combinations(camera_ids, 2):
        frames_a = set(calibrated[a]["board_poses"])
        frames_b = set(calibrated[b]["board_poses"])
        common = sorted(frames_a & frames_b)
        if common:
            links[(a, b)] = common
            links[(b, a)] = common
    return links


def initialize_extrinsics(calibrated, reference_camera):
    links = _common_frame_links(calibrated)
    poses = {
        reference_camera: {
            "R": np.eye(3),
            "t": np.zeros(3),
            "sources": [],
            "status": "ok",
        }
    }
    queue = deque([reference_camera])
    while queue:
        current = queue.popleft()
        current_pose = poses[current]
        for target in sorted(calibrated):
            if target in poses:
                continue
            common = links.get((current, target))
            if not common:
                continue
            rotations = []
            translations = []
            source_frames = []
            for frame_id in common:
                base_board = calibrated[current]["board_poses"].get(frame_id)
                target_board = calibrated[target]["board_poses"].get(frame_id)
                if base_board is None or target_board is None:
                    continue
                # T_world_target = T_world_current * T_current_board * inv(T_target_board)
                R_cb = target_board["R"]
                t_cb = target_board["t"]
                R_bc = R_cb.T
                t_bc = -R_bc @ t_cb
                R_cur_b = base_board["R"]
                t_cur_b = base_board["t"]
                R_world_board = current_pose["R"] @ R_cur_b
                t_world_board = current_pose["R"] @ t_cur_b + current_pose["t"]
                R_world_target = R_world_board @ R_bc
                t_world_target = R_world_board @ t_bc + t_world_board
                rotations.append(R_world_target)
                translations.append(t_world_target)
                source_frames.append(frame_id)
            if not rotations:
                continue
            R_mean = average_rotations(rotations)
            t_mean = np.median(np.asarray(translations, dtype=float), axis=0)
            poses[target] = {
                "R": R_mean,
                "t": t_mean,
                "sources": source_frames,
                "status": "ok",
                "linked_via": current,
                "rotation_spread_deg": float(
                    max(rotation_angle_deg(R_mean, R) for R in rotations)
                ),
                "translation_spread_mm": float(
                    max(np.linalg.norm(np.asarray(t) - t_mean) for t in translations)
                ),
            }
            queue.append(target)
    return poses, links


def build_world_board_poses(calibrated, camera_poses):
    by_frame = defaultdict(list)
    for camera_id, camera_pose in camera_poses.items():
        for frame_id, board_pose in calibrated.get(camera_id, {}).get("board_poses", {}).items():
            R_w_b = camera_pose["R"] @ board_pose["R"]
            t_w_b = camera_pose["R"] @ board_pose["t"] + camera_pose["t"]
            by_frame[frame_id].append((camera_id, R_w_b, t_w_b))
    output = {}
    for frame_id, entries in by_frame.items():
        R_mean = average_rotations([entry[1] for entry in entries])
        t_mean = np.median(np.asarray([entry[2] for entry in entries]), axis=0)
        output[frame_id] = {
            "R": R_mean,
            "t": t_mean,
            "source_cameras": [entry[0] for entry in entries],
            "source_count": len(entries),
            "rotation_spread_deg": float(
                max(rotation_angle_deg(R_mean, entry[1]) for entry in entries)
            ),
            "translation_spread_mm": float(
                max(np.linalg.norm(entry[2] - t_mean) for entry in entries)
            ),
        }
    return output


def relative_pose_table(camera_poses, camera_ids, thresholds):
    relative_thresholds = thresholds.get("relative_pose", {})
    min_rotation = float(relative_thresholds.get("min_rotation_angle_deg", 2.0))
    min_axis = float(relative_thresholds.get("min_optical_axis_angle_deg", 2.0))
    min_baseline = float(relative_thresholds.get("min_baseline_mm", 15.0))
    rows = []
    for a, b in combinations(sorted(camera_ids), 2):
        Ra, ta = camera_poses[a]["R"], camera_poses[a]["t"]
        Rb, tb = camera_poses[b]["R"], camera_poses[b]["t"]
        # Maps points from camera a coordinates into camera b coordinates.
        R_ba = Rb.T @ Ra
        t_ba = Rb.T @ (ta - tb)
        rotation_angle = rotation_angle_deg(np.eye(3), R_ba)
        optical_axis_angle = vector_angle_deg(Ra[:, 2], Rb[:, 2])
        baseline = float(np.linalg.norm(ta - tb))
        degenerate = (
            rotation_angle < min_rotation
            and optical_axis_angle < min_axis
        ) or baseline < min_baseline
        rows.append(
            {
                "from_camera": a,
                "to_camera": b,
                "transform_convention": "X_to = R_from_to @ X_from + t_from_to_mm",
                "R_from_to": R_ba,
                "t_from_to_mm": t_ba,
                "rotation_angle_deg": float(rotation_angle),
                "optical_axis_angle_deg": float(optical_axis_angle),
                "baseline_mm": baseline,
                "degenerate": bool(degenerate),
                "criteria": {
                    "min_rotation_angle_deg": min_rotation,
                    "min_optical_axis_angle_deg": min_axis,
                    "min_baseline_mm": min_baseline,
                },
            }
        )
    return rows


def _projection_matrix_undistorted(pose, intrinsics):
    R_cw = pose["R"].T
    t_cw = -R_cw @ pose["t"]
    return np.column_stack([R_cw, t_cw])


def _refine_point(X, observations, camera_poses, intrinsics_by_camera, iterations=12):
    X = np.asarray(X, dtype=float).reshape(3).copy()
    for _ in range(iterations):
        residual_rows = []
        step = 1e-5
        base_uvs = []
        for obs in observations:
            camera_id = obs["camera_id"]
            uv, z, _ = project_world_points(
                X.reshape(1, 3),
                camera_poses[camera_id]["R"],
                camera_poses[camera_id]["t"],
                intrinsics_by_camera[camera_id],
            )
            if not np.isfinite(uv).all() or z[0] <= 1e-6:
                return None
            base_uvs.append(uv[0])
            residual_rows.extend((obs["pixel"] - uv[0]).tolist())
        J = np.zeros((2 * len(observations), 3), dtype=float)
        for axis in range(3):
            shifted = X.copy()
            shifted[axis] += step
            for obs_index, obs in enumerate(observations):
                camera_id = obs["camera_id"]
                uv, _, _ = project_world_points(
                    shifted.reshape(1, 3),
                    camera_poses[camera_id]["R"],
                    camera_poses[camera_id]["t"],
                    intrinsics_by_camera[camera_id],
                )
                derivative = (uv[0] - base_uvs[obs_index]) / step
                J[2 * obs_index, axis] = derivative[0]
                J[2 * obs_index + 1, axis] = derivative[1]
        r = np.asarray(residual_rows, dtype=float)
        # J is d(predicted pixel)/d(point); the residual is observed - predicted.
        delta = np.linalg.lstsq(J, r, rcond=None)[0]
        X += delta
        if np.linalg.norm(delta) < 1e-9:
            break
    return X


def triangulate_tie_points(
    tie_points, camera_poses, intrinsics_by_camera, thresholds, ransac_seed=0
):
    settings = thresholds.get("triangulation", {})
    min_observations = int(settings.get("min_observations", 2))
    min_parallax = float(settings.get("min_parallax_deg", 1.0))
    inlier_threshold = float(settings.get("inlier_threshold_px", 3.0))
    outlier_threshold = float(settings.get("outlier_threshold_px", 6.0))
    uncertainty_sigma = float(settings.get("uncertainty_sigma_px", 0.25))
    max_minimal_sets = int(settings.get("max_minimal_sets", 256))
    rng = np.random.default_rng(int(ransac_seed))
    accepted = []
    rejected = []
    camera_ids = set(camera_poses)
    for raw_point in tie_points:
        point_id = raw_point["point_id"]
        available = []
        ignored_cameras = []
        seen_cameras = set()
        for obs in raw_point["observations"]:
            camera_id = obs["camera_id"]
            if camera_id not in camera_ids or camera_id not in intrinsics_by_camera:
                ignored_cameras.append(camera_id)
                continue
            if camera_id in seen_cameras:
                ignored_cameras.append(camera_id)
                continue
            seen_cameras.add(camera_id)
            available.append(obs)
        if len(available) < min_observations:
            rejected.append(
                {
                    "point_id": point_id,
                    "reason": "INSUFFICIENT_OBSERVATIONS",
                    "metrics": {
                        "usable_observations": len(available),
                        "minimum": min_observations,
                        "ignored_cameras": sorted(set(ignored_cameras)),
                    },
                }
            )
            continue
        all_minimal_sets = list(combinations(range(len(available)), 2))
        if len(all_minimal_sets) > max_minimal_sets:
            selected = rng.choice(
                len(all_minimal_sets), size=max_minimal_sets, replace=False
            )
            minimal_sets = [all_minimal_sets[int(index)] for index in sorted(selected)]
            ransac_mode = "seeded_random_minimal_sets"
        else:
            minimal_sets = all_minimal_sets
            ransac_mode = "exhaustive_minimal_sets"
        candidates = []
        observed_minima = []
        for pair in minimal_sets:
            pair_obs = [available[index] for index in pair]
            projections = [
                _projection_matrix_undistorted(camera_poses[obs["camera_id"]], intrinsics_by_camera[obs["camera_id"]])
                for obs in pair_obs
            ]
            normalized = [
                undistort_pixels(obs["pixel"].reshape(1, 2), intrinsics_by_camera[obs["camera_id"]])[0]
                for obs in pair_obs
            ]
            X = triangulate_linear(projections, normalized)
            if X is None or not np.isfinite(X).all():
                continue
            depths = []
            errors = []
            all_valid = True
            for obs in available:
                camera_id = obs["camera_id"]
                uv, z, _ = project_world_points(
                    X.reshape(1, 3),
                    camera_poses[camera_id]["R"],
                    camera_poses[camera_id]["t"],
                    intrinsics_by_camera[camera_id],
                )
                if not np.isfinite(uv).all() or z[0] <= 1e-6:
                    all_valid = False
                    break
                depths.append(float(z[0]))
                errors.append(float(np.linalg.norm(obs["pixel"] - uv[0])))
            if not all_valid:
                observed_minima.append("NEGATIVE_DEPTH")
                continue
            inliers = [index for index, error in enumerate(errors) if error <= inlier_threshold]
            if len(inliers) < min_observations:
                continue
            centers = [camera_poses[available[index]["camera_id"]]["t"] for index in inliers]
            parallax = angular_parallax_deg(centers, X)
            score_errors = sorted(errors[index] for index in inliers)
            candidates.append(
                {
                    "X": X,
                    "inliers": inliers,
                    "errors": errors,
                    "depths": depths,
                    "parallax_deg": parallax,
                    "median_error": float(np.median(score_errors)),
                }
            )
        if not candidates:
            reason = "NEGATIVE_DEPTH" if "NEGATIVE_DEPTH" in observed_minima else "TRIANGULATION_FAILED"
            rejected.append(
                {
                    "point_id": point_id,
                    "reason": reason,
                    "metrics": {
                        "usable_observations": len(available),
                        "ignored_cameras": sorted(set(ignored_cameras)),
                        "minimal_sets_evaluated": len(minimal_sets),
                    },
                }
            )
            continue
        candidates.sort(
            key=lambda candidate: (
                -len(candidate["inliers"]),
                candidate["median_error"],
                -candidate["parallax_deg"],
            )
        )
        chosen = candidates[0]
        inlier_observations = [available[index] for index in chosen["inliers"]]
        # Re-triangulate linearly from all inliers, then refine with the full distortion model.
        projections = [
            _projection_matrix_undistorted(camera_poses[obs["camera_id"]], intrinsics_by_camera[obs["camera_id"]])
            for obs in inlier_observations
        ]
        normalized = [
            undistort_pixels(obs["pixel"].reshape(1, 2), intrinsics_by_camera[obs["camera_id"]])[0]
            for obs in inlier_observations
        ]
        X = triangulate_linear(projections, normalized)
        if X is None:
            X = chosen["X"]
        refined = _refine_point(X, inlier_observations, camera_poses, intrinsics_by_camera)
        if refined is not None and np.isfinite(refined).all():
            X = refined
        errors = []
        depths = []
        valid_depths = True
        for obs in inlier_observations:
            camera_id = obs["camera_id"]
            uv, z, _ = project_world_points(
                X.reshape(1, 3),
                camera_poses[camera_id]["R"],
                camera_poses[camera_id]["t"],
                intrinsics_by_camera[camera_id],
            )
            if not np.isfinite(uv).all() or z[0] <= 1e-6:
                valid_depths = False
                break
            errors.append(float(np.linalg.norm(obs["pixel"] - uv[0])))
            depths.append(float(z[0]))
        inlier_camera_ids = [obs["camera_id"] for obs in inlier_observations]
        outlier_cameras = [
            obs["camera_id"]
            for index, obs in enumerate(available)
            if index not in chosen["inliers"]
        ]
        outlier_camera_errors = {
            obs["camera_id"]: float(chosen["errors"][index])
            for index, obs in enumerate(available)
            if index not in chosen["inliers"]
        }
        centers = [camera_poses[camera_id]["t"] for camera_id in inlier_camera_ids]
        parallax = angular_parallax_deg(centers, X) if np.isfinite(X).all() else 0.0
        max_error = max(errors) if errors else float("inf")
        rms_error = (
            float(math.sqrt(float(np.mean(np.square(errors))))) if errors else float("inf")
        )
        if not valid_depths:
            rejected.append(
                {
                    "point_id": point_id,
                    "reason": "NEGATIVE_DEPTH",
                    "metrics": {
                        "usable_observations": len(available),
                        "inlier_cameras": inlier_camera_ids,
                        "ignored_cameras": sorted(set(ignored_cameras)),
                    },
                }
            )
            continue
        if len(inlier_observations) < min_observations:
            rejected.append(
                {
                    "point_id": point_id,
                    "reason": "INSUFFICIENT_INLIERS",
                    "metrics": {
                        "inlier_observations": len(inlier_observations),
                        "usable_observations": len(available),
                    },
                }
            )
            continue
        if parallax < min_parallax:
            rejected.append(
                {
                    "point_id": point_id,
                    "reason": "INSUFFICIENT_PARALLAX",
                    "metrics": {
                        "parallax_deg": float(parallax),
                        "minimum_parallax_deg": min_parallax,
                        "inlier_cameras": inlier_camera_ids,
                        "outlier_cameras": outlier_cameras,
                    },
                }
            )
            continue
        if max_error > outlier_threshold:
            rejected.append(
                {
                    "point_id": point_id,
                    "reason": "REPROJECTION_OUTLIER",
                    "metrics": {
                        "max_reprojection_error_px": float(max_error),
                        "threshold_px": outlier_threshold,
                        "inlier_cameras": inlier_camera_ids,
                        "outlier_cameras": outlier_cameras,
                    },
                }
            )
            continue
        uncertainty = point_uncertainty(
            X,
            inlier_observations,
            camera_poses,
            intrinsics_by_camera,
            max(uncertainty_sigma, rms_error),
        )
        if uncertainty is None:
            rejected.append(
                {
                    "point_id": point_id,
                    "reason": "UNCERTAINTY_ESTIMATION_FAILED",
                    "metrics": {"inlier_cameras": inlier_camera_ids},
                }
            )
            continue
        accepted.append(
            {
                "point_id": point_id,
                "X_world_mm": X,
                "participating_cameras": inlier_camera_ids,
                "outlier_cameras": outlier_cameras,
                "outlier_reprojection_errors_px": outlier_camera_errors,
                "ignored_cameras": sorted(set(ignored_cameras)),
                "reprojection_errors_px": {
                    obs["camera_id"]: float(error)
                    for obs, error in zip(inlier_observations, errors)
                },
                "inlier_pixels_px": {
                    obs["camera_id"]: obs["pixel"].copy()
                    for obs in inlier_observations
                },
                "reprojection_rms_px": float(rms_error),
                "reprojection_max_px": float(max_error),
                "depths_mm": {
                    obs["camera_id"]: float(depth)
                    for obs, depth in zip(inlier_observations, depths)
                },
                "parallax_deg": float(parallax),
                "uncertainty": {
                    "covariance_mm2": uncertainty["covariance_mm2"],
                    "sigma_trace_mm": uncertainty["sigma_trace_mm"],
                    "semi_axes_mm": uncertainty["semi_axes_mm"],
                    "jacobian_rank": uncertainty["jacobian_rank"],
                    "residual_rms_px": uncertainty["residual_rms_px"],
                },
                "ransac": {
                    "minimal_sets_evaluated": len(minimal_sets),
                    "minimal_sets_available": len(all_minimal_sets),
                    "mode": ransac_mode,
                    "seed": int(ransac_seed),
                    "inlier_count": len(inlier_observations),
                    "available_observation_count": len(available),
                    "inlier_threshold_px": inlier_threshold,
                },
                "_inlier_observations": inlier_observations,
            }
        )
    return accepted, rejected


def _board_groups(calibrated, camera_poses, board_poses_world):
    groups = []
    for camera_id, pose in camera_poses.items():
        for frame_id, board_pose in calibrated.get(camera_id, {}).get("board_poses", {}).items():
            if frame_id not in board_poses_world:
                continue
            camera = calibrated[camera_id]["camera"]
            frame = next(
                (item for item in camera["frames"] if item["frame_id"] == frame_id and item["valid"]),
                None,
            )
            if frame is None:
                continue
            groups.append(
                {
                    "camera_id": camera_id,
                    "frame_id": frame_id,
                    "board_xy": frame["board_xy"],
                    "pixels": frame["pixels"],
                }
            )
    return groups


def _ba_problem(
    calibrated,
    camera_poses,
    intrinsics_by_camera,
    board_poses_world,
    accepted_tie_points,
    reference_camera,
    thresholds,
):
    camera_ids = sorted(camera_poses)
    groups = _board_groups(calibrated, camera_poses, board_poses_world)
    frame_ids = sorted({group["frame_id"] for group in groups})
    ba_points = [
        point
        for point in accepted_tie_points
        if len(point.get("_inlier_observations", [])) >= 2
    ]
    layout = {"intrinsics": {}, "extrinsics": {}, "board_poses": {}, "points": {}}
    values = []
    for camera_id in camera_ids:
        layout["intrinsics"][camera_id] = (len(values), len(values) + 6, "intrinsics")
        values.extend(intrinsics_vector(intrinsics_by_camera[camera_id]).tolist())
    for camera_id in camera_ids:
        if camera_id == reference_camera:
            continue
        pose = camera_poses[camera_id]
        layout["extrinsics"][camera_id] = (len(values), len(values) + 6, "extrinsics")
        values.extend(np.concatenate([rotvec_from_matrix(pose["R"]), pose["t"]]).tolist())
    for frame_id in frame_ids:
        pose = board_poses_world[frame_id]
        layout["board_poses"][frame_id] = (len(values), len(values) + 6, "board_pose")
        values.extend(np.concatenate([rotvec_from_matrix(pose["R"]), pose["t"]]).tolist())
    for point in ba_points:
        layout["points"][point["point_id"]] = (len(values), len(values) + 3, "point")
        values.extend(np.asarray(point["X_world_mm"], dtype=float).tolist())
    x0 = np.asarray(values, dtype=float)
    steps = np.empty_like(x0)
    for group_map, kind in (
        (layout["intrinsics"], "intrinsics"),
        (layout["extrinsics"], "extrinsics"),
        (layout["board_poses"], "board_pose"),
        (layout["points"], "point"),
    ):
        for start, end, step_kind in group_map.values():
            del end
            if step_kind == "intrinsics":
                for offset in range(4):
                    steps[start + offset] = max(1e-3, abs(x0[start + offset]) * 1e-6)
                steps[start + 4] = 1e-7
                steps[start + 5] = 1e-7
            elif step_kind in ("extrinsics", "board_pose"):
                steps[start : start + 3] = 1e-7
                steps[start + 3 : start + 6] = np.maximum(
                    1e-6, np.abs(x0[start + 3 : start + 6]) * 1e-6
                )
            else:
                steps[start : start + 3] = np.maximum(
                    1e-5, np.abs(x0[start : start + 3]) * 1e-6
                )
    del kind
    k1_sigma = float(thresholds.get("intrinsics", {}).get("k1_prior_sigma", 0.5))
    k2_sigma = float(thresholds.get("intrinsics", {}).get("k2_prior_sigma", 0.02))
    board_residual_count = sum(2 * len(group["pixels"]) for group in groups)
    tie_residual_count = sum(
        2 * len(point["_inlier_observations"]) for point in ba_points
    )
    prior_count = 2 * len(camera_ids)
    total = board_residual_count + tie_residual_count + prior_count

    def unpack(x):
        intr = {}
        for camera_id, (start, _, _) in layout["intrinsics"].items():
            intr[camera_id] = vector_to_intrinsics(x[start : start + 6])
        poses = {reference_camera: {"R": np.eye(3), "t": np.zeros(3)}}
        for camera_id, (start, _, _) in layout["extrinsics"].items():
            poses[camera_id] = {
                "R": rodrigues(x[start : start + 3]),
                "t": x[start + 3 : start + 6].copy(),
            }
        board_poses = {}
        for frame_id, (start, _, _) in layout["board_poses"].items():
            board_poses[frame_id] = {
                "R": rodrigues(x[start : start + 3]),
                "t": x[start + 3 : start + 6].copy(),
            }
        point_values = {}
        for point_id, (start, _, _) in layout["points"].items():
            point_values[point_id] = x[start : start + 3].copy()
        return intr, poses, board_poses, point_values

    def residual(x):
        intr, poses, board_poses, point_values = unpack(x)
        output = np.empty(total, dtype=float)
        cursor = 0
        for group in groups:
            camera_id = group["camera_id"]
            frame_id = group["frame_id"]
            R_wb = board_poses[frame_id]["R"]
            t_wb = board_poses[frame_id]["t"]
            local_3d = np.column_stack(
                [group["board_xy"], np.zeros(len(group["board_xy"]), dtype=float)]
            )
            points_world = local_3d @ R_wb.T + t_wb
            uv, z, _ = project_world_points(
                points_world, poses[camera_id]["R"], poses[camera_id]["t"], intr[camera_id]
            )
            if not np.isfinite(uv).all() or np.any(z <= 1e-6):
                return np.full(total, 1e8, dtype=float)
            count = len(group["pixels"])
            output[cursor : cursor + 2 * count] = (group["pixels"] - uv).reshape(-1)
            cursor += 2 * count
        for point in ba_points:
            X = point_values[point["point_id"]]
            for obs in point["_inlier_observations"]:
                camera_id = obs["camera_id"]
                uv, z, _ = project_world_points(
                    X.reshape(1, 3),
                    poses[camera_id]["R"],
                    poses[camera_id]["t"],
                    intr[camera_id],
                )
                if not np.isfinite(uv).all() or z[0] <= 1e-6:
                    return np.full(total, 1e8, dtype=float)
                output[cursor : cursor + 2] = obs["pixel"] - uv[0]
                cursor += 2
        for camera_id in camera_ids:
            output[cursor] = intr[camera_id]["k1"] / max(k1_sigma, EPS)
            output[cursor + 1] = intr[camera_id]["k2"] / max(k2_sigma, EPS)
            cursor += 2
        return output

    def jacobian(x):
        return finite_difference_jacobian(residual, x, steps)

    return {
        "x0": x0,
        "steps": steps,
        "layout": layout,
        "groups": groups,
        "points": ba_points,
        "unpack": unpack,
        "residual": residual,
        "jacobian": jacobian,
        "residual_count": total,
        "board_residual_count": board_residual_count,
        "tie_residual_count": tie_residual_count,
    }


def _reprojection_stats_from_params(problem, x, include_board=True, include_tie=True):
    intr, poses, board_poses, point_values = problem["unpack"](x)
    board_errors = []
    tie_errors = []
    if include_board:
        for group in problem["groups"]:
            local_3d = np.column_stack(
                [group["board_xy"], np.zeros(len(group["board_xy"]), dtype=float)]
            )
            points_world = local_3d @ board_poses[group["frame_id"]]["R"].T + board_poses[group["frame_id"]]["t"]
            uv, _, _ = project_world_points(
                points_world,
                poses[group["camera_id"]]["R"],
                poses[group["camera_id"]]["t"],
                intr[group["camera_id"]],
            )
            board_errors.extend(np.linalg.norm(group["pixels"] - uv, axis=1).tolist())
    if include_tie:
        for point in problem["points"]:
            X = point_values[point["point_id"]]
            for obs in point["_inlier_observations"]:
                uv, _, _ = project_world_points(
                    X.reshape(1, 3),
                    poses[obs["camera_id"]]["R"],
                    poses[obs["camera_id"]]["t"],
                    intr[obs["camera_id"]],
                )
                tie_errors.append(float(np.linalg.norm(obs["pixel"] - uv[0])))
    return {
        "board_points": _stats(board_errors),
        "tie_points": _stats(tie_errors),
        "all": _stats(board_errors + tie_errors),
    }


def bundle_adjust(problem, max_iterations, convergence):
    result = levenberg_marquardt(
        problem["x0"],
        problem["residual"],
        problem["jacobian"],
        max_iterations=max_iterations,
        convergence=convergence,
    )
    return result

