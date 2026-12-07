"""End-to-end analysis orchestration and artifact persistence."""

from __future__ import annotations

import copy
import csv
import shutil
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .camera import pixel_to_ray, pose_reference
from .detector_tracker import detect_station, link_tracks
from .jsonio import read_json, write_json
from .pairing import build_correspondences, pair_candidates
from .rays import backproject_all
from .trajectory import fit_trajectory
from .triangulate import (
    compare_triangulation,
    independent_triangulate_point,
    triangulate_correspondence,
)
from .validation import evaluate_pair_truth, summarize_low_quality


def load_sample(sample_dir: str | Path) -> dict[str, Any]:
    root = Path(sample_dir)
    manifest = read_json(root / "manifest.json")
    config = read_json(root / "config.json")
    truth = read_json(root / "truth.json")
    stations: dict[str, dict[str, Any]] = {}
    cameras: dict[str, dict[str, Any]] = {}
    for station in truth["stations"]:
        station_id = str(station["station_id"])
        cameras[station_id] = copy.deepcopy(station["camera"])
        cameras[station_id]["station_position_enu_m"] = list(
            map(float, station["position_enu_m"])
        )
        cameras[station_id]["center_enu_m"] = list(
            map(float, station["position_enu_m"])
        )
        cameras[station_id]["pose_reference"] = pose_reference(
            station_id, cameras[station_id]
        )
        stations[station_id] = station
    station_ids = [str(station["station_id"]) for station in truth["stations"]]
    if len(station_ids) != 2:
        raise ValueError(
            f"two-station analysis requires exactly two stations, got {station_ids}"
        )
    return {
        "root": root,
        "manifest": manifest,
        "config": config,
        "truth": truth,
        "stations": stations,
        "cameras": cameras,
        "station_ids": station_ids,
    }


def _station_inputs(
    sample: Mapping[str, Any],
    station_id: str,
    *,
    threshold_sigma: float,
    minimum_area_px: int,
    max_frame_gap: int,
    gate_px: float,
    min_track_length: int,
) -> tuple[np.ndarray, list[list[dict[str, Any]]], list[dict[str, Any]], list[dict[str, Any]]]:
    station = sample["stations"][station_id]
    frames = np.load(
        Path(sample["root"]) / station["frame_file"], allow_pickle=False
    )
    per_frame, flat = detect_station(
        frames,
        fps=float(sample["manifest"]["frame_sequence"]["fps"]),
        timestamp_offset_ms=float(station.get("timestamp_offset_ms", 0.0)),
        threshold_sigma=threshold_sigma,
        minimum_area_px=minimum_area_px,
    )
    candidates = link_tracks(
        flat,
        station_id=station_id,
        max_frame_gap=max_frame_gap,
        gate_px=gate_px,
        min_track_length=min_track_length,
    )
    return frames, per_frame, flat, candidates


def _verify_points(
    points: list[dict[str, Any]],
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
    *,
    tolerance_m: float = 1.0,
) -> dict[str, Any]:
    records: list[dict[str, Any]] = []
    for point in points:
        uv_a = np.asarray(point["pixel_uv_station_A"], dtype=float)
        uv_b = np.asarray(point["pixel_uv_station_B"], dtype=float)
        independent = independent_triangulate_point(
            uv_a=uv_a,
            uv_b=uv_b,
            camera_a=camera_a,
            camera_b=camera_b,
        )
        comparison = compare_triangulation(
            point["position_enu_m"],
            independent["point_enu_m"],
            tolerance_m=tolerance_m,
        )
        records.append(
            {
                "point_id": point["point_id"],
                "primary_accepted": point["accepted"],
                "primary_position_enu_m": point["position_enu_m"],
                "independent_position_enu_m": independent["point_enu_m"],
                "difference_m": comparison["difference_m"],
                "tolerance_m": comparison["tolerance_m"],
                "passed": comparison["passed"],
                "independent_solver": {
                    key: independent[key]
                    for key in (
                        "success",
                        "status",
                        "message",
                        "initialization",
                        "residual_rms_px",
                        "nfev",
                    )
                },
            }
        )
    accepted_records = [record for record in records if record["primary_accepted"]]
    failures = [record for record in accepted_records if not record["passed"]]
    max_difference = (
        max(record["difference_m"] for record in accepted_records)
        if accepted_records
        else None
    )
    return {
        "implementation": (
            "SciPy nonlinear pixel-reprojection minimization initialized by "
            "linear DLT; independent of closest-ray closed form"
        ),
        "tolerance_m": round(float(tolerance_m), 9),
        "points_checked": len(accepted_records),
        "points_rejected_by_primary": len(records) - len(accepted_records),
        "max_difference_m": round(float(max_difference), 9)
        if max_difference is not None
        else None,
        "failed_point_count": len(failures),
        "passed": not failures,
        "points": records,
    }


def _write_pair_csv(path: Path, points: list[Mapping[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "point_id",
        "time_s",
        "nearest_frame_station_A",
        "nearest_frame_station_B",
        "interpolated_station_A",
        "interpolated_station_B",
        "pixel_u_station_A",
        "pixel_v_station_A",
        "pixel_u_station_B",
        "pixel_v_station_B",
        "position_east_m",
        "position_north_m",
        "position_up_m",
        "ray_angle_deg",
        "reprojection_error_rms_px",
        "ray_miss_distance_m",
        "depth_range_m",
        "depth_uncertainty_m",
        "accepted",
        "rejection_reasons",
        "truth_time_s",
        "truth_east_m",
        "truth_north_m",
        "truth_up_m",
        "point_truth_error_m",
    ]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(
            handle, fieldnames=fieldnames, lineterminator="\n"
        )
        writer.writeheader()
        for point in points:
            truth = point.get("truth_position_enu_m", [None, None, None])
            values = {
                "point_id": point["point_id"],
                "time_s": point["time_s"],
                "nearest_frame_station_A": point.get("nearest_frame_station_A"),
                "nearest_frame_station_B": point.get("nearest_frame_station_B"),
                "interpolated_station_A": point.get("interpolated_station_A"),
                "interpolated_station_B": point.get("interpolated_station_B"),
                "pixel_u_station_A": point["pixel_uv_station_A"][0],
                "pixel_v_station_A": point["pixel_uv_station_A"][1],
                "pixel_u_station_B": point["pixel_uv_station_B"][0],
                "pixel_v_station_B": point["pixel_uv_station_B"][1],
                "position_east_m": point["position_enu_m"][0],
                "position_north_m": point["position_enu_m"][1],
                "position_up_m": point["position_enu_m"][2],
                "ray_angle_deg": point["ray_angle_deg"],
                "reprojection_error_rms_px": point[
                    "reprojection_error_rms_px"
                ],
                "ray_miss_distance_m": point["ray_miss_distance_m"],
                "depth_range_m": point["depth_range_m"],
                "depth_uncertainty_m": point["depth_uncertainty_m"],
                "accepted": point["accepted"],
                "rejection_reasons": ";".join(point["rejection_reasons"]),
                "truth_time_s": point.get("truth_time_s"),
                "truth_east_m": truth[0],
                "truth_north_m": truth[1],
                "truth_up_m": truth[2],
                "point_truth_error_m": point.get("point_error_m"),
            }
            writer.writerow(values)


def _pair_summary(
    pair: Mapping[str, Any],
    trajectory: Mapping[str, Any],
    truth_validation: Mapping[str, Any],
    verification: Mapping[str, Any],
) -> dict[str, Any]:
    return {
        "pair_id": pair["pair_id"],
        "station_A_candidate_id": pair["station_A_candidate_id"],
        "station_B_candidate_id": pair["station_B_candidate_id"],
        "time_delta_ms": pair["time_delta_ms"],
        "confidence": pair["confidence"],
        "overlap_s": pair["time_association"]["overlap_s"],
        "mean_time_corrected_ray_angle_deg": pair["angular_evidence"][
            "mean_time_corrected_ray_angle_deg"
        ],
        "median_reprojection_error_px": pair["geometric_evidence"][
            "median_reprojection_error_px"
        ],
        "trajectory_fit_trusted": trajectory.get("trusted", False),
        "trajectory_fit_residual_rms_m": trajectory.get("fit_residual_rms_m"),
        "truth_event_id": truth_validation.get("truth_event_id"),
        "truth_rms_m": truth_validation.get(
            "trajectory_position_error_rms_m"
        ),
        "truth_direction_error_deg": truth_validation.get("direction_error_deg"),
        "low_quality": truth_validation.get("low_quality"),
        "low_quality_reasons": truth_validation.get("low_quality_reasons", []),
        "independent_recompute_passed": verification.get("passed", False),
        "independent_max_difference_m": verification.get("max_difference_m"),
        "artifact": f"pairs/{pair['pair_id']}.json",
        "points_csv": f"pairs/{pair['pair_id']}_points.csv",
    }


def analyze_sample(
    sample_dir: str | Path,
    output_dir: str | Path,
    *,
    overwrite: bool = False,
    threshold_sigma: float = 5.0,
    minimum_area_px: int = 2,
    max_frame_gap: int = 8,
    gate_px: float = 65.0,
    min_track_length: int = 4,
    min_parallax_deg: float = 0.35,
    max_reprojection_error_px: float = 4.0,
    independent_tolerance_m: float = 1.0,
    position_rms_limit_m: float = 50.0,
    position_max_limit_m: float = 120.0,
    direction_limit_deg: float = 0.5,
) -> dict[str, Any]:
    sample = load_sample(sample_dir)
    out = Path(output_dir)
    if out.exists():
        if not overwrite:
            raise FileExistsError(f"result directory already exists: {out}")
        shutil.rmtree(out)
    out.mkdir(parents=True, exist_ok=True)

    station_a_id, station_b_id = sample["station_ids"]
    detection_artifact: dict[str, Any] = {"schema_version": "1.0", "stations": {}}
    candidate_artifact: dict[str, Any] = {"schema_version": "1.0", "stations": {}}
    flat_by_station: dict[str, list[dict[str, Any]]] = {}
    candidates_by_station: dict[str, list[dict[str, Any]]] = {}
    for station_id in sample["station_ids"]:
        frames, per_frame, flat, candidates = _station_inputs(
            sample,
            station_id,
            threshold_sigma=threshold_sigma,
            minimum_area_px=minimum_area_px,
            max_frame_gap=max_frame_gap,
            gate_px=gate_px,
            min_track_length=min_track_length,
        )
        flat_by_station[station_id] = flat
        candidates_by_station[station_id] = candidates
        detection_artifact["stations"][station_id] = {
            "frame_count": int(frames.shape[0]),
            "detected_frame_count": sum(1 for frame in per_frame if frame),
            "detection_count": len(flat),
            "threshold_sigma": float(threshold_sigma),
            "minimum_area_px": int(minimum_area_px),
            "frames": per_frame,
        }
        candidate_artifact["stations"][station_id] = {
            "candidate_count": len(candidates),
            "candidates": candidates,
        }

    all_candidates = (
        candidates_by_station[station_a_id] + candidates_by_station[station_b_id]
    )
    ray_artifact = {
        "schema_version": "1.0",
        "coordinate_frame": "ENU, camera centers as ray origins",
        "ray_candidates": backproject_all(all_candidates, sample["cameras"]),
    }
    camera_a = sample["cameras"][station_a_id]
    camera_b = sample["cameras"][station_b_id]
    pairing_result = pair_candidates(
        candidates_by_station[station_a_id],
        candidates_by_station[station_b_id],
        camera_a,
        camera_b,
        min_parallax_deg=min_parallax_deg,
    )
    pairings = pairing_result["pairings"]
    pair_records: list[dict[str, Any]] = []
    truth_validations: list[dict[str, Any]] = []
    verification_summaries: list[dict[str, Any]] = []
    pair_summaries: list[dict[str, Any]] = []

    candidate_by_id = {
        str(candidate["candidate_id"]): candidate for candidate in all_candidates
    }
    for pair in pairings:
        candidate_a = candidate_by_id[str(pair["station_A_candidate_id"])]
        candidate_b = candidate_by_id[str(pair["station_B_candidate_id"])]
        correspondences = build_correspondences(
            candidate_a,
            candidate_b,
            clock_offset_b_s=float(pair["time_delta_ms"]) / 1000.0,
            fps_a=float(sample["manifest"]["frame_sequence"]["fps"]),
            fps_b=float(sample["manifest"]["frame_sequence"]["fps"]),
            overlap_start_s=pair["time_association"]["overlap_start_s"],
            overlap_end_s=pair["time_association"]["overlap_end_s"],
        )
        points: list[dict[str, Any]] = []
        for point_index, correspondence in enumerate(correspondences, start=1):
            uv_a = np.asarray(correspondence["pixel_uv_station_A"], dtype=float)
            uv_b = np.asarray(correspondence["pixel_uv_station_B"], dtype=float)
            direction_a, available_a = pixel_to_ray(uv_a, camera_a)
            direction_b, available_b = pixel_to_ray(uv_b, camera_b)
            triangulated = triangulate_correspondence(
                point_id=f"{pair['pair_id']}-p{point_index:03d}",
                time_s=correspondence["canonical_time_s"],
                uv_a=uv_a,
                uv_b=uv_b,
                direction_a=direction_a,
                direction_b=direction_b,
                camera_a=camera_a,
                camera_b=camera_b,
                min_parallax_deg=min_parallax_deg,
                max_reprojection_error_px=max_reprojection_error_px,
            )
            if not available_a or not available_b:
                triangulated["accepted"] = False
                if not available_a:
                    triangulated["rejection_reasons"].append(
                        "outside_fov_station_A"
                    )
                if not available_b:
                    triangulated["rejection_reasons"].append(
                        "outside_fov_station_B"
                    )
            point = {**triangulated, **correspondence}
            points.append(point)

        trajectory = fit_trajectory(points)
        verification = _verify_points(
            points,
            camera_a,
            camera_b,
            tolerance_m=independent_tolerance_m,
        )
        truth_validation = evaluate_pair_truth(
            pair={**pair, "trajectory": trajectory},
            points=points,
            candidate_a=candidate_a,
            candidate_b=candidate_b,
            station_a=sample["stations"][station_a_id],
            station_b=sample["stations"][station_b_id],
            truth=sample["truth"],
            verification=verification,
            position_rms_limit_m=position_rms_limit_m,
            position_max_limit_m=position_max_limit_m,
            direction_limit_deg=direction_limit_deg,
        )
        truth_validation["pair_id"] = pair["pair_id"]
        truth_validation["verification"] = {
            key: verification[key]
            for key in (
                "passed",
                "points_checked",
                "failed_point_count",
                "max_difference_m",
                "tolerance_m",
            )
        }
        verification["pair_id"] = pair["pair_id"]
        # Keep the point truth fields in the pair artifact and CSV.
        enriched_points = truth_validation.get("per_point_truth", points)
        pair_record = {
            "schema_version": "1.0",
            "sample_id": sample["manifest"]["sample_id"],
            **pair,
            "station_ids": [station_a_id, station_b_id],
            "camera_pose_references": {
                station_a_id: camera_a["pose_reference"],
                station_b_id: camera_b["pose_reference"],
            },
            "correspondences": correspondences,
            "triangulation_points": enriched_points,
            "trajectory": trajectory,
            "truth_validation": truth_validation,
            "independent_verification": verification,
        }
        write_json(out / "pairs" / f"{pair['pair_id']}.json", pair_record)
        _write_pair_csv(
            out / "pairs" / f"{pair['pair_id']}_points.csv", enriched_points
        )
        pair_records.append(pair_record)
        truth_validations.append(truth_validation)
        verification_summaries.append(verification)
        pair_summaries.append(
            _pair_summary(pair, trajectory, truth_validation, verification)
        )

    low_quality = summarize_low_quality(truth_validations)
    write_json(out / "detections.json", detection_artifact)
    write_json(out / "candidates.json", candidate_artifact)
    write_json(out / "ray_candidates.json", ray_artifact)
    write_json(
        out / "pairing_evaluations.json",
        {
            "schema_version": "1.0",
            "evaluations": pairing_result["evaluations"],
        },
    )
    write_json(
        out / "pairings.json",
        {"schema_version": "1.0", "pairs": pair_summaries},
    )
    write_json(
        out / "unpaired.json",
        {
            "schema_version": "1.0",
            "unpaired_candidates": pairing_result["unpaired"],
        },
    )
    write_json(
        out / "truth_validation.json",
        {
            "schema_version": "1.0",
            "pair_validations": truth_validations,
            "summary": low_quality,
        },
    )
    write_json(
        out / "independent_verification.json",
        {
            "schema_version": "1.0",
            "all_pairs_passed": all(
                summary["passed"] for summary in verification_summaries
            )
            if verification_summaries
            else False,
            "pair_verifications": verification_summaries,
        },
    )
    write_json(
        out / "low_quality_pairs.json",
        {"schema_version": "1.0", **low_quality},
    )
    analysis = {
        "schema_version": "1.0",
        "sample_id": sample["manifest"]["sample_id"],
        "seed": sample["manifest"]["seed"],
        "coordinate_frame": sample["manifest"]["coordinate_frame"],
        "camera_convention": sample["manifest"]["camera_convention"],
        "stations": sample["station_ids"],
        "summary": {
            "detection_count": {
                station_id: len(flat_by_station[station_id])
                for station_id in sample["station_ids"]
            },
            "candidate_count": {
                station_id: len(candidates_by_station[station_id])
                for station_id in sample["station_ids"]
            },
            "pair_count": len(pairings),
            "unpaired_candidate_count": len(pairing_result["unpaired"]),
            "independent_verification_all_passed": all(
                summary["passed"] for summary in verification_summaries
            )
            if verification_summaries
            else False,
            **low_quality,
        },
        "pair_ids": [pair["pair_id"] for pair in pairings],
        "pair_summaries": pair_summaries,
        "unpaired_candidates": pairing_result["unpaired"],
        "artifacts": {
            "detections": "detections.json",
            "candidates": "candidates.json",
            "ray_candidates": "ray_candidates.json",
            "pairing_evaluations": "pairing_evaluations.json",
            "pairings": "pairings.json",
            "unpaired": "unpaired.json",
            "truth_validation": "truth_validation.json",
            "independent_verification": "independent_verification.json",
            "low_quality_pairs": "low_quality_pairs.json",
            "pair_directory": "pairs/",
        },
    }
    write_json(out / "analysis.json", analysis)
    return analysis
