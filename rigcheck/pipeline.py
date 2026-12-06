"""End-to-end pipeline orchestration and deterministic artifact layout.

Output tree::

    <out>/input_manifest.json
    <out>/report.json
    <out>/file_hashes.json
    <out>/segments/<segment_id>/
        trajectory_smoothed.csv  frame_residuals.csv
        joint_angles.csv         angle_errors.csv      limit_violations.csv
        skinned_positions.npy    fk_joint_positions.npy
        stretch_edges.csv        penetration_vertices.csv
        defects_summary.json     diagnosis.json        skinning_reference_check.json
        segment_summary.json     views/*.png

``run_full`` recomputes every segment; ``recompute_segment`` touches only one
segment directory and rebuilds the aggregate report from the committed segment
summaries, leaving every other segment artifact untouched.
"""

from __future__ import annotations

import json
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from . import __version__
from .defects import DefectReport, detect_defects
from .diagnose import build_aggregate_report, diagnose_segment
from .errors import OutputError
from .ik import IKResult, fk_positions_per_frame, solve_segment_ik
from .ingest import (
    Dataset,
    load_dataset,
    load_marker_track,
    load_reference_vertices,
    load_truth_angles,
    load_segment_markers,
)
from .math3d import (
    fk_world_matrices,
    linear_blend_skinning,
    quaternion_from_matrix,
    rotvec_to_matrix,
)
from .render import render_segment_views
from .store import ensure_clean_dir, hash_tree, sha256_file, write_csv, write_json
from .trajectory import reconstruction_stats, smooth_trajectory

SEGMENT_DIR = "segments"


@dataclass
class SegmentBundle:
    segment: dict[str, Any]
    marker_source: str
    marker_source_sha256: str | None
    track: Any
    trajectory: Any
    ik: IKResult
    reconstruction: dict[str, Any]
    skinned_positions: np.ndarray
    fk_positions: np.ndarray
    skinning_check: dict[str, Any]
    defects: DefectReport
    weight_defects: DefectReport
    diagnosis: dict[str, Any]
    view_paths: list[str] = field(default_factory=list)


def _merge_config(dataset: Dataset, overrides: dict[str, Any] | None) -> dict[str, Any]:
    config = dict(dataset.config)
    if overrides:
        config.update({key: value for key, value in overrides.items() if value is not None})
    return config


def process_segment(
    dataset: Dataset,
    segment: dict[str, Any],
    *,
    marker_override: str | Path | None = None,
    config_overrides: dict[str, Any] | None = None,
) -> SegmentBundle:
    config = _merge_config(dataset, config_overrides)
    segment_id = segment["segment_id"]

    marker_path = Path(marker_override) if marker_override else dataset.path(segment["marker_file"])
    if not marker_path.exists():
        from .errors import InputFormatError

        raise InputFormatError(f"Marker file not found for segment {segment_id}: {marker_path}",
                               details={"segment_id": segment_id, "path": str(marker_path)})
    marker_source = str(marker_override) if marker_override else segment["marker_file"]
    marker_hash = sha256_file(marker_path)

    track = load_segment_markers(dataset, segment, marker_override)
    trajectory = smooth_trajectory(
        segment_id, track.positions, track.observed, track.marker_ids,
        window=int(config.get("smoothing_window_frames", 7)),
        jitter_residual_m=float(config.get("jitter_residual_m", 0.012)),
    )

    truth_angles = load_truth_angles(
        dataset.path(segment["truth_angles_file"]), dataset.skeleton, track.frame_count)
    ik = solve_segment_ik(
        trajectory, dataset.marker_map, dataset.skeleton, truth_angles,
        tolerance_deg=float(config.get("ik_tolerance_deg", 2.0)),
    )

    clean_track = load_marker_track(
        dataset.path(segment["clean_markers_file"]), dataset.marker_map,
        dataset.units, segment_id)
    reconstruction = reconstruction_stats(trajectory.smoothed, clean_track.positions, track.observed)

    skeleton = dataset.skeleton
    bind_world = fk_world_matrices(skeleton.rest_offsets, skeleton.parent_indices, None)
    skinned_positions = np.zeros((track.frame_count, dataset.mesh.vertices.shape[0], 3),
                                 dtype=np.float64)
    truth_skinned = np.zeros_like(skinned_positions)
    for frame in range(track.frame_count):
        ik_world = fk_world_matrices(skeleton.rest_offsets, skeleton.parent_indices, ik.rotations[frame])
        skinned_positions[frame] = linear_blend_skinning(
            dataset.mesh.vertices, dataset.mesh.weights, ik_world, bind_world)
        truth_rotations = np.stack([
            rotvec_to_matrix(truth_angles[frame, joint]) for joint in range(len(skeleton.order))])
        truth_world = fk_world_matrices(skeleton.rest_offsets, skeleton.parent_indices,
                                         truth_rotations)
        truth_skinned[frame] = linear_blend_skinning(
            dataset.mesh.vertices, dataset.mesh.weights, truth_world, bind_world)

    reference = load_reference_vertices(
        dataset.path(segment["reference_vertices_file"]),
        dataset.mesh.vertices.shape[0], track.frame_count)
    skin_diff = np.abs(truth_skinned - reference)
    skinning_check = {
        "comparison": "LBS(truth angles, delivered weights) vs generator analytic reference vertices",
        "max_abs_diff_m": float(skin_diff.max()),
        "mean_abs_diff_m": float(skin_diff.mean()),
        "tolerance_m": 1e-8,
        "passed": bool(skin_diff.max() <= 1e-8),
    }

    defects = detect_defects(
        segment_id, skinned_positions, dataset.mesh.vertices,
        dataset.mesh.topology, dataset.mesh.weights, skeleton.order, config)
    weight_defects = detect_defects(
        segment_id + "_truth_attribution", truth_skinned, dataset.mesh.vertices,
        dataset.mesh.topology, dataset.mesh.weights, skeleton.order, config)
    diagnosis = diagnose_segment(segment_id, trajectory, ik, defects, reconstruction,
                                 config, attribution_defects=weight_defects)
    fk_positions = fk_positions_per_frame(skeleton, ik)

    return SegmentBundle(
        segment=segment, marker_source=marker_source, marker_source_sha256=marker_hash,
        track=track, trajectory=trajectory, ik=ik, reconstruction=reconstruction,
        skinned_positions=skinned_positions, fk_positions=fk_positions,
        skinning_check=skinning_check, defects=defects, weight_defects=weight_defects,
        diagnosis=diagnosis,
    )


def write_input_manifest(dataset: Dataset, out_dir: Path) -> Path:
    segments_manifest = []
    for segment in dataset.segments:
        marker_path = dataset.path(segment["marker_file"])
        with marker_path.open("r", encoding="utf-8") as handle:
            frame_count = sum(1 for _ in handle) - 1
        frame_count = max(frame_count // len(dataset.marker_map.markers), 0)
        segments_manifest.append({
            "segment_id": segment["segment_id"],
            "title": segment.get("title"),
            "scenario": segment.get("scenario"),
            "marker_file": segment["marker_file"],
            "truth_angles_file": segment["truth_angles_file"],
            "reference_vertices_file": segment["reference_vertices_file"],
            "frame_count": int(segment.get("frame_count", frame_count)),
            "frames": [{"frame": frame, "time_s": round(frame / dataset.units.fps, 6)}
                       for frame in range(int(segment.get("frame_count", frame_count)))],
        })
    manifest = {
        "schema": "rigcheck.input_manifest/v1",
        "tool_version": __version__,
        "seed": dataset.scene.get("seed"),
        "units": dataset.units.to_dict(),
        "coordinate_system": dataset.units.coordinate_system,
        "fps": dataset.units.fps,
        "dt_seconds": dataset.units.dt_seconds,
        "joint_index_table": [
            {
                "joint_index": index,
                "joint_id": joint_id,
                "aliases": dataset.skeleton.aliases.get(joint_id, []),
                "parent": (dataset.skeleton.order[int(dataset.skeleton.parent_indices[index])]
                           if dataset.skeleton.parent_indices[index] >= 0 else None),
                "rest_offset_m": [float(v) for v in dataset.skeleton.rest_offsets[index]],
                "limits_rad": {
                    "x": [float(dataset.skeleton.limits[index, 0, 0]),
                          float(dataset.skeleton.limits[index, 0, 1])],
                    "y": [float(dataset.skeleton.limits[index, 1, 0]),
                          float(dataset.skeleton.limits[index, 1, 1])],
                    "z": [float(dataset.skeleton.limits[index, 2, 0]),
                          float(dataset.skeleton.limits[index, 2, 1])],
                },
            }
            for index, joint_id in enumerate(dataset.skeleton.order)
        ],
        "marker_index_table": [
            {
                "marker_index": marker["marker_index"],
                "marker_id": marker["marker_id"],
                "joint_index": marker["joint_index"],
                "joint": marker["joint"],
                "role": marker["role"],
                "local_offset_m": [float(v) for v in marker["local_offset_m"]],
            }
            for marker in dataset.marker_map.markers
        ],
        "segments": segments_manifest,
        "pipeline_config": dataset.config,
    }
    path = out_dir / "input_manifest.json"
    write_json(path, manifest)
    return path


def write_segment_outputs(out_dir: str | Path, dataset: Dataset,
                          bundle: SegmentBundle) -> dict[str, Any]:
    out_root = Path(out_dir)
    segment_id = bundle.segment["segment_id"]
    seg_dir = out_root / SEGMENT_DIR / segment_id
    if seg_dir.exists():
        shutil.rmtree(seg_dir)
    seg_dir.mkdir(parents=True, exist_ok=True)
    trajectory = bundle.trajectory
    ik = bundle.ik
    skeleton = dataset.skeleton
    fps = dataset.units.fps

    smoothed_rows = []
    for frame in range(trajectory.frame_count):
        time_s = frame / fps
        for marker_index, marker_id in enumerate(trajectory.marker_ids):
            smoothed_rows.append([
                frame, f"{time_s:.6f}", marker_index, marker_id,
                f"{trajectory.smoothed[frame, marker_index, 0]:.9f}",
                f"{trajectory.smoothed[frame, marker_index, 1]:.9f}",
                f"{trajectory.smoothed[frame, marker_index, 2]:.9f}",
                int(trajectory.observed[frame, marker_index]),
                int(trajectory.interpolated[frame, marker_index]),
                f"{trajectory.residual_norm[frame, marker_index]:.9f}",
            ])
    write_csv(seg_dir / "trajectory_smoothed.csv",
              ["frame", "time_s", "marker_index", "marker_id",
               "smoothed_x_m", "smoothed_y_m", "smoothed_z_m",
               "observed", "interpolated", "residual_norm_m"], smoothed_rows)

    residual_rows = [
        [record["frame"], f"{record['frame'] / fps:.6f}",
         f"{record['residual_rms_m']:.9f}", f"{record['residual_max_m']:.9f}",
         int(record["jitter_flag"]), f"{record['jitter_score_m']:.9f}",
         record["missing_marker_count"], record["interpolated_marker_count"]]
        for record in trajectory.to_frame_records()
    ]
    write_csv(seg_dir / "frame_residuals.csv",
              ["frame", "time_s", "residual_rms_m", "residual_max_m", "jitter_flag",
               "jitter_score_m", "missing_marker_count", "interpolated_marker_count"],
              residual_rows)

    angle_rows = []
    for frame in range(ik.frame_count):
        for joint_index, joint_id in enumerate(ik.joint_order):
            rx, ry, rz = ik.rotvec[frame, joint_index]
            qw, qx, qy, qz = quaternion_from_matrix(ik.rotations[frame, joint_index])
            angle_rows.append([
                frame, f"{frame / fps:.6f}", joint_index, joint_id,
                f"{rx:.9f}", f"{ry:.9f}", f"{rz:.9f}",
                f"{qw:.12f}", f"{qx:.12f}", f"{qy:.12f}", f"{qz:.12f}",
            ])
    write_csv(seg_dir / "joint_angles.csv",
              ["frame", "time_s", "joint_index", "joint_id", "rx", "ry", "rz",
               "qw", "qx", "qy", "qz"], angle_rows)

    if ik.angle_errors_deg is not None:
        error_rows = []
        for frame in range(ik.frame_count):
            for joint_index, joint_id in enumerate(ik.joint_order):
                error_rows.append([
                    frame, joint_index, joint_id,
                    f"{ik.angle_errors_deg[frame, joint_index]:.6f}",
                    int(ik.within_tolerance[frame, joint_index]),
                ])
        write_csv(seg_dir / "angle_errors.csv",
                  ["frame", "joint_index", "joint_id", "angle_error_deg", "within_tolerance"],
                  error_rows)

    violation_rows = [
        [item["frame"], item["joint_index"], item["joint_id"], item["axis"],
         f"{item['raw_rad']:.9f}", f"{item["projected_rad"]:.9f}",
         f"{item["violation_rad"]:.9f}"]
        for item in ik.limit_violations
    ]
    write_csv(seg_dir / "limit_violations.csv",
              ["frame", "joint_index", "joint_id", "axis", "raw_rad",
               "projected_rad", "violation_rad"], violation_rows)

    np.save(seg_dir / "skinned_positions.npy", bundle.skinned_positions)
    np.save(seg_dir / "fk_joint_positions.npy", bundle.fk_positions)

    stretch_rows = [[
        item["frame"], item["edge_id"], item["vertex_a"], item["vertex_b"],
        f"{item["rest_length_m"]:.9f}", f"{item["now_length_m"]:.9f}",
        f"{item["ratio"]:.6f}", f"{item["excess_m"]:.9f}", item["primary_joint"],
        "|".join(item["joint_ids"]),
    ] for item in bundle.defects.stretch_records]
    write_csv(seg_dir / "stretch_edges.csv",
              ["frame", "edge_id", "vertex_a", "vertex_b", "rest_length_m",
               "now_length_m", "ratio", "excess_m", "primary_joint", "joint_ids"],
              stretch_rows)

    penetration_rows = [[
        item["frame"], item["vertex_id"], item["face_id"], item.get("edge_id", ""),
        item.get("method", "vertex_face_oriented"),
        f"{item["depth_m"]:.9f}", f"{item["signed_distance_m"]:.9f}",
        f"{item["barycentric_u"]:.9f}", f"{item["barycentric_w"]:.9f}",
        item["primary_joint"], "|".join(item["joint_ids"]),
    ] for item in bundle.defects.penetration_records]
    write_csv(seg_dir / "penetration_vertices.csv",
              ["frame", "vertex_id", "face_id", "edge_id", "method", "depth_m",
               "signed_distance_m", "barycentric_u", "barycentric_w",
               "primary_joint", "joint_ids"],
              penetration_rows)

    write_json(seg_dir / "defects_summary.json", bundle.defects.stats)
    write_json(seg_dir / "diagnosis.json", bundle.diagnosis)
    write_json(seg_dir / "skinning_reference_check.json", bundle.skinning_check)
    write_json(seg_dir / "weight_attribution_defects.json", {
        "basis": "Same delivered weights and mesh, skinned with embedded ground-truth joint angles.",
        "stats": bundle.weight_defects.stats,
        "top_stretch_edges": [
            {key: item[key] for key in ("frame", "edge_id", "vertex_a", "vertex_b",
                                        "rest_length_m", "now_length_m", "ratio",
                                        "primary_joint", "joint_ids")}
            for item in sorted(bundle.weight_defects.stretch_records,
                              key=lambda record: record["ratio"], reverse=True)[:50]
        ],
        "top_penetration_vertices": [
            {key: item[key] for key in ("frame", "vertex_id", "face_id", "edge_id", "method",
                                        "depth_m", "primary_joint", "joint_ids")}
            for item in sorted(bundle.weight_defects.penetration_records,
                              key=lambda record: record["depth_m"], reverse=True)[:50]
        ],
    })

    view_paths = render_segment_views(
        segment_id=segment_id, trajectory=trajectory, ik_result=ik,
        defects=bundle.defects, skinned_positions=bundle.skinned_positions,
        skeleton=skeleton, marker_map=dataset.marker_map, topology=dataset.mesh.topology,
        camera=dataset.camera, diagnosis_verdict=bundle.diagnosis["verdict"],
        out_dir=seg_dir,
    )
    bundle.view_paths = [Path(path).relative_to(out_root).as_posix() for path in view_paths]

    artifact_hashes = hash_tree(seg_dir, exclude_names={"segment_summary.json"})
    summary = {
        "schema": "rigcheck.segment_summary/v1",
        "segment_id": segment_id,
        "title": bundle.segment.get("title"),
        "scenario": bundle.segment.get("scenario"),
        "frame_count": trajectory.frame_count,
        "marker_source": bundle.marker_source,
        "marker_source_sha256": bundle.marker_source_sha256,
        "artifact_dir": f"{SEGMENT_DIR}/{segment_id}",
        "view_files": bundle.view_paths,
        "stats": {
            "trajectory": trajectory.stats,
            "ik": ik.stats,
            "reconstruction": bundle.reconstruction,
            "skinning_reference": bundle.skinning_check,
            "defects": bundle.defects.stats,
            "weight_attribution_defects": bundle.weight_defects.stats,
        },
        "diagnosis": bundle.diagnosis,
        "artifact_hashes": artifact_hashes,
    }
    write_json(seg_dir / "segment_summary.json", summary)
    return summary


def build_report(dataset: Dataset, summaries: list[dict[str, Any]]) -> dict[str, Any]:
    diagnoses = [summary["diagnosis"] for summary in summaries]
    aggregate = build_aggregate_report(diagnoses)
    segment_index = []
    for summary in summaries:
        segment_index.append({
            "segment_id": summary["segment_id"],
            "title": summary.get("title"),
            "scenario": summary.get("scenario"),
            "frame_count": summary["frame_count"],
            "marker_source": summary["marker_source"],
            "marker_source_sha256": summary.get("marker_source_sha256"),
            "artifact_dir": summary["artifact_dir"],
            "view_files": summary.get("view_files", []),
            "verdict": summary["diagnosis"]["verdict"],
            "actions": summary["diagnosis"]["actions"],
            "metrics": {
                "trajectory": summary["stats"]["trajectory"],
                "ik": {key: value for key, value in summary["stats"]["ik"].items()
                       if key not in ("per_joint_max_deg", "per_joint_mean_deg")},
                "reconstruction": summary["stats"]["reconstruction"],
                "skinning_reference": summary["stats"]["skinning_reference"],
                "defects": summary["stats"]["defects"],
                "weight_attribution_defects": summary["stats"]["weight_attribution_defects"],
            },
        })
    return {
        "schema": "rigcheck.report/v1",
        "tool": "rigcheck",
        "tool_version": __version__,
        "seed": dataset.scene.get("seed"),
        "config": dataset.config,
        "units": dataset.units.to_dict(),
        "input_manifest": "input_manifest.json",
        "segment_count": len(summaries),
        "segments": segment_index,
        "diagnosis_report": aggregate,
    }


def _write_file_hashes(out_dir: Path) -> dict[str, str]:
    hashes = hash_tree(out_dir, exclude_names={"file_hashes.json"})
    write_json(out_dir / "file_hashes.json", {"schema": "rigcheck.file_hashes/v1",
                                               "files": hashes})
    return hashes


def run_full(data_dir: str | Path, out_dir: str | Path, *,
             window: int | None = None) -> dict[str, Any]:
    dataset = load_dataset(data_dir)
    if window is not None:
        dataset.config["smoothing_window_frames"] = int(window)
    out_path = Path(out_dir)
    ensure_clean_dir(out_path)
    write_input_manifest(dataset, out_path)
    summaries = []
    for segment in dataset.segments:
        bundle = process_segment(dataset, segment)
        summaries.append(write_segment_outputs(out_path, dataset, bundle))
    report = build_report(dataset, summaries)
    write_json(out_path / "report.json", report)
    _write_file_hashes(out_path)
    return report


def recompute_segment(data_dir: str | Path, out_dir: str | Path, segment_id: str,
                      *, marker_file: str | Path | None = None,
                      window: int | None = None) -> dict[str, Any]:
    dataset = load_dataset(data_dir)
    if window is not None:
        dataset.config["smoothing_window_frames"] = int(window)
    out_path = Path(out_dir)
    report_path = out_path / "report.json"
    if not report_path.exists():
        raise OutputError(
            f"No full run found at {out_path} (report.json missing); run `rigcheck run` first.",
            details={"out_dir": str(out_path)})
    segment = dataset.segment(segment_id)
    bundle = process_segment(dataset, segment, marker_override=marker_file)
    write_segment_outputs(out_path, dataset, bundle)

    summaries = []
    for registered in dataset.segments:
        summary_path = out_path / SEGMENT_DIR / registered["segment_id"] / "segment_summary.json"
        if not summary_path.exists():
            raise OutputError(f"Missing segment summary {summary_path}; cannot rebuild report.")
        summaries.append(json.loads(summary_path.read_text(encoding="utf-8")))
    report = build_report(dataset, summaries)
    write_json(report_path, report)
    _write_file_hashes(out_path)
    return report


def load_report(out_dir: str | Path) -> dict[str, Any]:
    return json.loads((Path(out_dir) / "report.json").read_text(encoding="utf-8"))
