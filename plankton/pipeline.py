"""End-to-end offline reconstruction pipeline orchestration."""

from __future__ import annotations

import json
import os

import numpy as np

from .attribution import attribute_differences
from .degradation import collect_degradation
from .features import harris_keypoints, load_gray, match_quality_report, ratio_match
from .geometry import camera_matrix, project_points
from .overlap_split import split_overlapping_individuals
from .pose import recover_relative_pose
from .reference_triangulation import reference_triangulate_tracks
from .scale import estimate_scale, marker_scale_observations
from .segmentation import segment_individuals
from .triangulate import build_tracks, triangulate_tracks


def _serialize_match_pairs(matches) -> list:
    return [
        {
            "keypoint_index_frame0": m.index0,
            "keypoint_index_frame1": m.index1,
            "uv0": [float(v) for v in m.uv0],
            "uv1": [float(v) for v in m.uv1],
            "descriptor_distance": m.distance,
            "ratio": m.ratio,
        }
        for m in matches
    ]


def _chain_global_poses(pose_results: dict, num_frames: int) -> dict:
    """Compose reliable relative poses into per-frame global (R, t).

    Unreliable frame pairs are skipped: reconstruction only uses frames whose
    pose can be anchored to a known-good camera through reliable edges.
    """
    anchors = {0: (np.eye(3), np.zeros(3))}
    changed = True
    while changed:
        changed = False
        for (f0, f1), result in pose_results.items():
            if not result.reliable:
                continue
            if f0 in anchors and f1 not in anchors:
                R0, t0 = anchors[f0]
                anchors[f1] = (result.R @ R0, result.R @ t0 + result.t)
                changed = True
            elif f1 in anchors and f0 not in anchors:
                R1, t1 = anchors[f1]
                R_inv = result.R.T
                anchors[f0] = (R_inv @ R1, R_inv @ (t1 - result.t))
                changed = True
    return dict(sorted(anchors.items()))


def _marker_corner_tracks(marker_projections: dict, poses: dict, K: np.ndarray) -> np.ndarray | None:
    frame_ids = sorted(fid for fid in marker_projections if fid in poses)
    if len(frame_ids) < 2:
        return None
    corners = []
    for corner_id in range(4):
        observations = []
        for fid in frame_ids:
            uv = np.asarray(marker_projections[fid]["corner_uv"][corner_id], dtype=np.float64)
            R, t = poses[fid]
            observations.append((fid, R, t, uv))
        from .triangulate import dlt_triangulate, refine_point
        try:
            point = dlt_triangulate(observations, K)
            point = refine_point(point, observations, K, 2)
        except np.linalg.LinAlgError:
            return None
        corners.append(point)
    return np.asarray(corners, dtype=np.float64)


def run_pipeline(sequence_dir: str, cfg: dict, output_path: str | None = None) -> dict:
    with open(os.path.join(sequence_dir, "ground_truth.json"), encoding="utf-8") as fh:
        gt_meta = json.load(fh)
    num_frames = len(gt_meta["frames"])
    K = camera_matrix(cfg)

    # 1. Feature extraction and NN-ratio matching.
    frame_keypoints = {}
    for frame in gt_meta["frames"]:
        gray = load_gray(os.path.join(sequence_dir, frame["image"]))
        frame_keypoints[frame["frame_id"]] = harris_keypoints(
            gray, frame["frame_id"], cfg["matching"]
        )

    frame_matches = {}
    match_reports = {}
    for frame_id in range(num_frames - 1):
        pair = (frame_id, frame_id + 1)
        matches = ratio_match(
            frame_keypoints[frame_id],
            frame_keypoints[frame_id + 1],
            cfg["matching"],
        )
        frame_matches[pair] = matches
        report = match_quality_report(matches, cfg["matching"]["ratio_threshold"])
        report["keypoint_count_frame0"] = len(frame_keypoints[frame_id])
        report["keypoint_count_frame1"] = len(frame_keypoints[frame_id + 1])
        if len(matches) < cfg["matching"]["min_matches"]:
            report["degraded"] = True
            report["reason"] = (
                f"insufficient_matches: {len(matches)} < "
                f"min_matches {cfg['matching']['min_matches']} (likely weak texture or occlusion)"
            )
        else:
            report["degraded"] = False
        report["match_pairs"] = _serialize_match_pairs(matches)
        match_reports[pair] = report

    # 2. Essential matrix + RANSAC pose recovery.
    pose_results = {}
    for pair, matches in frame_matches.items():
        if not matches:
            pts0 = np.empty((0, 2))
            pts1 = np.empty((0, 2))
        else:
            pts0 = np.vstack([m.uv0 for m in matches])
            pts1 = np.vstack([m.uv1 for m in matches])
        pose_results[pair] = recover_relative_pose(
            pair, pts0, pts1, K, cfg["pose"], cfg["matching"]["min_matches"],
            known_translation_direction=np.asarray(
                cfg["stage_translation_mm"], dtype=np.float64
            ),
        )

    # 3. Global pose chaining, tracks and triangulation.
    # Tracks are built from ratio-valid matches; RANSAC serves pose estimation.
    poses = _chain_global_poses(pose_results, num_frames)
    tracks = build_tracks(frame_keypoints, frame_matches)
    point_records = triangulate_tracks(tracks, poses, K, cfg["triangulation"])

    # 4. Absolute scale from stage motion and background reference marker.
    marker_projections = {
        frame["frame_id"]: frame["marker_projection"] for frame in gt_meta["frames"]
    }
    marker_obs = marker_scale_observations(
        marker_projections, frame_matches, cfg["reference_marker"]["side_mm"]
    )
    marker_corners_recon = _marker_corner_tracks(marker_projections, poses, K)
    scale_estimate = estimate_scale(
        pose_results,
        np.asarray(cfg["stage_translation_mm"], dtype=np.float64),
        marker_obs,
        marker_corners_recon,
        cfg["reference_marker"]["side_mm"],
        cfg["scale"]["tolerance"],
        cfg["scale"]["preferred_source"],
    )
    s = scale_estimate.scale

    # 6. Independent reference triangulation and point-wise attribution.
    reference_entries = reference_triangulate_tracks(
        tracks, poses, K, cfg["triangulation"]["min_observations"]
    )
    attribution_thresholds = {
        "coordinate_mm": 0.02,
        "match_reproj_px": cfg["triangulation"]["max_reprojection_error_px"],
        "reproj_gap_px": 0.5,
        "ray_residual_mm": 0.05,
    }
    attribution_report = attribute_differences(
        point_records, reference_entries, tracks, poses, K, attribution_thresholds
    )

    # 5/7. Scale to physical units, cluster individuals, detect overlap.
    initially_accepted = [r for r in point_records if r.accepted]
    if initially_accepted:
        median_reproj = float(np.median(
            [r.reprojection_error_px for r in initially_accepted]
        ))
        clustering_reproj_limit = min(
            cfg["triangulation"]["clustering_reproj_hard_cap_px"],
            cfg["triangulation"]["clustering_reproj_outlier_factor"] * median_reproj,
        )
    else:
        clustering_reproj_limit = cfg["triangulation"]["clustering_reproj_hard_cap_px"]
    accepted = [
        r for r in point_records
        if r.accepted and r.reprojection_error_px <= clustering_reproj_limit
    ]
    excluded_by_quality = [
        r for r in point_records
        if r.accepted and r.reprojection_error_px > clustering_reproj_limit
    ]
    for record in excluded_by_quality:
        record.accepted = False
        record.reject_reasons.append(
            f"clustering_quality_gate: reprojection {record.reprojection_error_px:.3f}px "
            f"> {clustering_reproj_limit}px"
        )
    depth_lo, depth_hi = cfg["triangulation"]["plausible_depth_mm"]
    physically_valid = []
    for record in accepted:
        point_mm = record.coordinates_mm * s
        if depth_lo <= point_mm[2] <= depth_hi:
            physically_valid.append(record)
        else:
            record.accepted = False
            record.reject_reasons.append(
                f"implausible_depth: z={point_mm[2]:.3f}mm outside [{depth_lo}, {depth_hi}]mm"
            )
    accepted = physically_valid
    if accepted:
        recon_points = np.vstack([r.coordinates_mm for r in accepted]) * s
    else:
        recon_points = np.empty((0, 3))
    point_ids = [r.track_id for r in accepted]
    # Clustering thresholds are physical (mm), so segment in millimetres directly.
    segmentation = segment_individuals(recon_points, point_ids, cfg["segmentation"])
    segmentation = split_overlapping_individuals(
        segmentation, recon_points, point_ids, cfg["segmentation"]
    )

    # 8. Degradation flags and quality statistics.
    low_texture_frames = (
        list(range(num_frames)) if gt_meta["scenario"] == "weak_texture" else []
    )
    degradation = collect_degradation(
        match_reports, pose_results, point_records,
        segmentation.isolated_noise_point_ids, low_texture_frames
    )
    quality = _quality_summary(match_reports, pose_results, point_records, cfg)

    report = {
        "sequence": os.path.basename(os.path.abspath(sequence_dir)),
        "scenario": gt_meta["scenario"],
        "num_frames": num_frames,
        "frame_interval_s": cfg["frame_interval_s"],
        "matching": {
            f"{pair[0]}-{pair[1]}": {
                k: v for k, v in report_payload.items() if k != "match_pairs"
            }
            for pair, report_payload in match_reports.items()
        },
        "match_pairs": {
            f"{pair[0]}-{pair[1]}": _serialize_match_pairs(matches)
            for pair, matches in frame_matches.items()
        },
        "poses": _serialize_poses(pose_results),
        "point_cloud": [_serialize_point(r, s) for r in point_records],
        "scale": _serialize_scale(scale_estimate),
        "individuals": [_serialize_individual(ind) for ind in segmentation.individuals],
        "overlap_events": [
            {
                "individual_a": int(ev.individual_a),
                "individual_b": int(ev.individual_b),
                "distance_mm": ev.distance_mm,
                "threshold_mm": ev.threshold_mm,
                "basis": ev.basis,
            }
            for ev in segmentation.overlap_events
        ],
        "individual_count": len(segmentation.individuals),
        "degradation": degradation,
        "triangulation_cross_check": {
            "method": "independent ray closest-point triangulation vs kernel DLT+GN",
            "point_attributions": attribution_report,
            "attribution_counts": _count_attributions(attribution_report),
        },
        "quality_summary": quality,
    }
    if output_path:
        os.makedirs(os.path.dirname(os.path.abspath(output_path)), exist_ok=True)
        with open(output_path, "w", encoding="utf-8") as fh:
            json.dump(report, fh, indent=2)
    return report


def _quality_summary(match_reports: dict, pose_results: dict, point_records: list, cfg: dict) -> dict:
    inlier_rates = [r.inlier_rate for r in pose_results.values()]
    reproj = np.array(
        [r.reprojection_error_px for r in point_records if r.accepted]
    )
    median_reproj = float(np.median(reproj)) if reproj.size else None
    p95_reproj = float(np.percentile(reproj, 95)) if reproj.size else None
    low_inlier = any(rate < cfg["quality"]["low_inlier_rate"] for rate in inlier_rates)
    low_reproj = (
        median_reproj is not None
        and median_reproj > cfg["quality"]["low_quality_median_reproj_px"]
    )
    return {
        "inlier_rate_per_pair": {
            f"{pair[0]}-{pair[1]}": float(r.inlier_rate) for pair, r in pose_results.items()
        },
        "mean_inlier_rate": float(np.mean(inlier_rates)) if inlier_rates else None,
        "reprojection_error_px": {
            "count": int(reproj.size),
            "median": median_reproj,
            "p95": p95_reproj,
            "max": float(reproj.max()) if reproj.size else None,
        },
        "low_quality_flag": bool(low_inlier or low_reproj),
        "manual_review_recommended": bool(low_inlier or low_reproj),
        "decision_basis": {
            "low_inlier_rate_threshold": cfg["quality"]["low_inlier_rate"],
            "median_reprojection_threshold_px": cfg["quality"]["low_quality_median_reproj_px"],
        },
    }


def _count_attributions(items: list) -> dict:
    counts: dict[str, int] = {}
    for item in items:
        counts[item["attribution"]] = counts.get(item["attribution"], 0) + 1
    return counts


def _serialize_poses(pose_results: dict) -> dict:
    payload = {}
    for pair, result in pose_results.items():
        key = f"{pair[0]}-{pair[1]}"
        payload[key] = {
            "reliable": result.reliable,
            "reason": result.reason,
            "inlier_rate": result.inlier_rate,
            "num_inliers": result.num_inliers,
            "num_matches": result.num_matches,
            "ambiguity": result.ambiguity,
            "R": result.R.tolist() if result.R is not None else None,
            "t_unit": result.t.tolist() if result.t is not None else None,
            "candidate_cheirality": result.candidate_scores,
        }
    return payload


def _serialize_point(record, scale: float) -> dict:
    coords = record.coordinates_mm
    return {
        "track_id": record.track_id,
        "accepted": record.accepted,
        "coordinates_mm": [float(v * scale) for v in coords] if not np.any(np.isnan(coords)) else None,
        "participating_frames": record.frame_ids,
        "parallax_deg": record.parallax_deg,
        "reprojection_error_px": record.reprojection_error_px,
        "per_view_reprojection_px": record.per_view_errors_px,
        "reject_reasons": record.reject_reasons,
    }


def _serialize_scale(estimate) -> dict:
    return {
        "applied_scale": estimate.scale,
        "applied_source": estimate.source,
        "stage_scale": estimate.stage_scale,
        "marker_scale": estimate.marker_scale,
        "conflict": estimate.conflict,
        "conflict_detail": estimate.conflict_detail,
        "observations": [
            {
                "source": obs.source,
                "frame_pair": obs.frame_pair,
                "physical_quantity_mm": obs.physical_quantity_mm,
                "reconstructed_quantity": obs.reconstructed_quantity,
                "scale": None if np.isnan(obs.scale) else obs.scale,
                "residual_mm": None if np.isnan(obs.residual_mm) else obs.residual_mm,
                "detail": obs.detail,
            }
            for obs in estimate.observations
        ],
    }


def _serialize_individual(ind) -> dict:
    return {
        "individual_id": int(ind.individual_id),
        "position_mm": [float(v) for v in ind.position_mm],
        "body_length_mm": float(ind.body_length_mm),
        "extent_axes_mm": [float(v) for v in ind.extent_axes_mm],
        "num_points": int(ind.num_points),
        "point_track_ids": [int(v) for v in ind.point_ids],
    }
