"""Minimal-closure incremental recomputation and full-vs-local comparison."""

from __future__ import annotations
import json
from pathlib import Path
from typing import Any

import numpy as np

from .mapping import analyze_beat, determine_affected_shot_ids
from .pipeline import (
    PipelineResult,
    build_accounting,
    build_quality_rows,
    build_shot_summaries,
    build_shot_table,
    compute_track_result,
    enrich_asset_quality,
)
from .schema import Project


MOTION_STAT_KEYS = [
    "motion_magnitude_mean_px",
    "motion_magnitude_max_px",
    "motion_vector_block_count",
    "mean_consistency_error_px",
    "max_consistency_error_px",
    "conflict_block_count",
    "conflict_block_ratio",
    "conflict_pixel_ratio",
    "me_failed_block_count",
    "me_failure_ratio",
    "occlusion_pixel_count",
    "occlusion_pixel_ratio",
    "mean_best_ssd",
    "prediction_diff_mean",
    "prediction_diff_max",
]


def load_baseline_report(baseline_dir: str | Path) -> tuple[dict[str, Any], np.lib.npyio.NpzFile]:
    base = Path(baseline_dir)
    report_path = base / "pipeline_report.json"
    if not report_path.is_file():
        report_path = base / "baseline" / "mapping_baseline.json"
    report = json.loads(report_path.read_text(encoding="utf-8"))
    artifact_path = base / "artifacts" / "interpolated_frames.npz"
    if not artifact_path.is_file():
        artifact_path = report_path.parent.parent / "artifacts" / "interpolated_frames.npz"
    artifact = np.load(artifact_path, allow_pickle=False)
    return report, artifact


def _baseline_assets_by_key(
    baseline_report: dict[str, Any],
    artifact: np.lib.npyio.NpzFile,
) -> dict[str, list[dict[str, Any]]]:
    ids = artifact["inserted_ids"].astype(str)
    id_to_index = {str(identifier): int(index) for index, identifier in enumerate(ids)}
    quality_by_id = {row["inserted_id"]: row for row in baseline_report.get("quality_rows", [])}
    grouped: dict[str, list[dict[str, Any]]] = {}

    for track in baseline_report["track_results"]:
        key = track["key"]
        assets: list[dict[str, Any]] = []
        for record in track["frames"]:
            if not record.get("is_inserted"):
                continue
            inserted_id = record["inserted_id"]
            artifact_index = id_to_index[inserted_id]
            quality_row = quality_by_id.get(inserted_id, {})
            mapping_fps = float(track["mapping_source_fps"])
            start = float(track["start_timestamp_s"])
            motion = {key_name: quality_row.get(key_name) for key_name in MOTION_STAT_KEYS if key_name in quality_row}
            # Record-level motion fields are the fallback for older baseline JSON.
            for key_name in MOTION_STAT_KEYS:
                motion.setdefault(key_name, record.get(key_name))
            asset = {
                "inserted_id": inserted_id,
                "shot_id": track["shot_id"],
                "camera_id": track["camera_id"],
                "role": track["binding_role"],
                "target_frame": record["target_frame"],
                "target_time_s": record["target_time_s"],
                "left_source_frame": record["left_source_frame"],
                "right_source_frame": record["right_source_frame"],
                "weight": record["interpolation_weight"],
                "left_source_time_s": start + int(record["left_source_frame"]) / mapping_fps,
                "right_source_time_s": start + int(record["right_source_frame"]) / mapping_fps,
                "frame": artifact["frames"][artifact_index],
                "occlusion_mask": artifact["occlusion_masks"][artifact_index],
                "conflict_mask": artifact["conflict_masks"][artifact_index],
                "me_failure_mask": artifact["me_failure_masks"][artifact_index],
                "motion_vectors_forward": artifact["motion_vectors_forward"][artifact_index],
                "motion_vectors_backward": artifact["motion_vectors_backward"][artifact_index],
                "motion": motion,
                "quality": None,
                "classification": None,
            }
            assets.append(asset)
        grouped[key] = assets
    return grouped


def run_incremental(
    project: Project,
    tracks: dict[str, Any],
    truth_frames: np.ndarray | None,
    baseline_dir: str | Path,
    revision: dict[str, Any] | None = None,
) -> tuple[PipelineResult, dict[str, Any]]:
    if revision is None:
        revision_path = project.root / "revision.json"
        revision = json.loads(revision_path.read_text(encoding="utf-8")) if revision_path.is_file() else {"changes": []}

    affected_shot_ids, closure_events = determine_affected_shot_ids(revision, project)
    baseline_report, artifact = load_baseline_report(baseline_dir)
    baseline_assets_by_key = _baseline_assets_by_key(baseline_report, artifact)
    baseline_tracks_by_key = {track["key"]: track for track in baseline_report["track_results"]}

    recomputed_track_keys: list[str] = []
    new_track_by_key: dict[str, dict[str, Any]] = {}
    new_assets_by_key: dict[str, list[dict[str, Any]]] = {}
    for binding in project.bindings:
        key = f"{binding.shot_id}|{binding.camera_id}"
        if binding.shot_id not in affected_shot_ids or key in new_track_by_key:
            continue
        shot = project.shot(binding.shot_id)
        track_result, track_assets = compute_track_result(
            project, tracks[binding.camera_id], shot, binding, truth_frames
        )
        new_track_by_key[key] = track_result
        new_assets_by_key[key] = track_assets
        recomputed_track_keys.append(key)

    merged_track_results: list[dict[str, Any]] = []
    merged_assets: list[dict[str, Any]] = []
    reused_track_keys: list[str] = []
    for binding in project.bindings:
        key = f"{binding.shot_id}|{binding.camera_id}"
        if key in new_track_by_key:
            merged_track_results.append(new_track_by_key[key])
            key_assets = new_assets_by_key[key]
        else:
            if key not in baseline_tracks_by_key:
                raise KeyError(f"baseline missing track {key}; cannot perform incremental merge")
            baseline_track = baseline_tracks_by_key[key]
            merged_track_results.append(baseline_track)
            key_assets = baseline_assets_by_key.get(key, [])
            reused_track_keys.append(key)
        for asset in key_assets:
            asset["asset_index"] = len(merged_assets)
            enrich_asset_quality(asset, truth_frames, project.policies)
            merged_assets.append(asset)

    shot_table = build_shot_table(project, merged_track_results)
    baseline_beats_by_id = {beat["beat_id"]: beat for beat in baseline_report["beat_results"]}
    beat_results: list[dict[str, Any]] = []
    recomputed_beats: list[str] = []
    reused_beats: list[str] = []
    for beat in sorted(project.beats, key=lambda item: item.seq):
        if beat.shot_id in affected_shot_ids:
            shot = project.shot(beat.shot_id)
            key = f"{shot.shot_id}|{shot.master_camera_id}"
            canonical_result = next(item for item in merged_track_results if item["key"] == key)
            beat_result = analyze_beat(
                beat, project, shot, tracks[shot.master_camera_id], canonical_result["frames"]
            )
            recomputed_beats.append(beat.beat_id)
        else:
            beat_result = baseline_beats_by_id[beat.beat_id]
            reused_beats.append(beat.beat_id)
        beat_results.append(beat_result)

    quality_rows = build_quality_rows(merged_assets)
    shot_summaries = build_shot_summaries(project, merged_track_results, beat_results)
    failures_by_shot: dict[str, list[str]] = {}
    for row in quality_rows:
        if row["below_quality_limit"]:
            failures_by_shot.setdefault(row["shot_id"], []).append(row["inserted_id"])
    for summary in shot_summaries:
        summary["quality_failure_ids"] = failures_by_shot.get(summary["shot_id"], [])
        summary["quality_failure_count"] = len(summary["quality_failure_ids"])

    result = PipelineResult(
        project=project,
        shot_table=shot_table,
        track_results=merged_track_results,
        beat_results=beat_results,
        shot_summaries=shot_summaries,
        quality_rows=quality_rows,
        assets=merged_assets,
        accounting={},
    )
    result.accounting = build_accounting(project, result, tracks)

    meta = {
        "revision": revision,
        "affected_shot_ids": sorted(affected_shot_ids),
        "closure_events": closure_events,
        "recomputed_track_keys": recomputed_track_keys,
        "reused_baseline_track_keys": reused_track_keys,
        "recomputed_beats": recomputed_beats,
        "reused_beats": reused_beats,
        "baseline_report": str(Path(baseline_dir) / "pipeline_report.json"),
    }
    return result, meta


def _compare_frame_records(full: PipelineResult, incremental: PipelineResult) -> dict[str, Any]:
    full_by_key = {track["key"]: track for track in full.track_results}
    inc_by_key = {track["key"]: track for track in incremental.track_results}
    mismatches: list[dict[str, Any]] = []
    compared = 0
    hash_mismatches = 0
    for key in full_by_key:
        full_frames = full_by_key[key]["frames"]
        inc_frames = inc_by_key.get(key, {}).get("frames", [])
        if len(full_frames) != len(inc_frames):
            mismatches.append({"key": key, "issue": "frame_count", "full": len(full_frames), "incremental": len(inc_frames)})
            continue
        for full_record, inc_record in zip(full_frames, inc_frames):
            compared += 1
            for field in (
                "target_frame", "source_position", "left_source_frame", "right_source_frame",
                "interpolation_weight", "method", "is_inserted", "inserted_id", "output_sha256",
            ):
                full_value = full_record.get(field)
                inc_value = inc_record.get(field)
                if isinstance(full_value, float) or isinstance(inc_value, float):
                    equal = abs(float(full_value) - float(inc_value)) < 1e-12
                else:
                    equal = full_value == inc_value
                if not equal:
                    mismatches.append(
                        {
                            "key": key,
                            "target_frame": full_record.get("target_frame"),
                            "field": field,
                            "full": full_value,
                            "incremental": inc_value,
                        }
                    )
            if full_record.get("output_sha256") != inc_record.get("output_sha256"):
                hash_mismatches += 1
    return {
        "compared_frame_records": compared,
        "mapping_mismatch_count": len(mismatches),
        "frame_hash_mismatch_count": hash_mismatches,
        "mismatches": mismatches[:50],
    }


def _compare_beats(full: PipelineResult, incremental: PipelineResult) -> dict[str, Any]:
    full_by_id = {beat["beat_id"]: beat for beat in full.beat_results}
    inc_by_id = {beat["beat_id"]: beat for beat in incremental.beat_results}
    mismatches: list[dict[str, Any]] = []
    fields = [
        "beat_time_s", "target_frame", "target_time_s", "resampled_beat_deviation_s",
        "within_tolerance", "primary_attribution", "attribution_codes",
    ]
    for beat_id, full_beat in full_by_id.items():
        inc_beat = inc_by_id.get(beat_id)
        if inc_beat is None:
            mismatches.append({"beat_id": beat_id, "issue": "missing"})
            continue
        for field in fields:
            if full_beat.get(field) != inc_beat.get(field):
                mismatches.append(
                    {"beat_id": beat_id, "field": field, "full": full_beat.get(field), "incremental": inc_beat.get(field)}
                )
    return {"compared_beats": len(full_by_id), "beat_mismatch_count": len(mismatches), "mismatches": mismatches[:50]}


def _compare_quality(full: PipelineResult, incremental: PipelineResult) -> dict[str, Any]:
    full_by_id = {row["inserted_id"]: row for row in full.quality_rows}
    inc_by_id = {row["inserted_id"]: row for row in incremental.quality_rows}
    mismatches: list[dict[str, Any]] = []
    for inserted_id, full_row in full_by_id.items():
        inc_row = inc_by_id.get(inserted_id)
        if inc_row is None:
            mismatches.append({"inserted_id": inserted_id, "issue": "missing"})
            continue
        for field in ("psnr_db", "ssim", "mse" if "mse" in full_row else "mae", "primary_cause", "below_quality_limit"):
            if field not in full_row:
                continue
            full_value = full_row[field]
            inc_value = inc_row.get(field)
            if isinstance(full_value, float):
                equal = abs(full_value - float(inc_value)) < 1e-10
            else:
                equal = full_value == inc_value
            if not equal:
                mismatches.append({"inserted_id": inserted_id, "field": field, "full": full_value, "incremental": inc_value})
    return {"compared_quality_rows": len(full_by_id), "quality_mismatch_count": len(mismatches), "mismatches": mismatches[:50]}


def compare_pipeline_results(full: PipelineResult, incremental: PipelineResult, incremental_meta: dict[str, Any]) -> dict[str, Any]:
    frame_comparison = _compare_frame_records(full, incremental)
    beat_comparison = _compare_beats(full, incremental)
    quality_comparison = _compare_quality(full, incremental)

    artifact_checks: dict[str, Any] = {}
    if len(full.assets) != len(incremental.assets):
        artifact_checks["asset_count"] = {"full": len(full.assets), "incremental": len(incremental.assets), "equal": False}
    else:
        for array_name, getter in (
            ("frames", lambda asset: asset["frame"]),
            ("occlusion_masks", lambda asset: asset["occlusion_mask"]),
            ("motion_vectors_forward", lambda asset: asset["motion_vectors_forward"]),
            ("motion_vectors_backward", lambda asset: asset["motion_vectors_backward"]),
        ):
            full_array = np.stack([getter(asset) for asset in full.assets])
            inc_array = np.stack([getter(asset) for asset in incremental.assets])
            equal = bool(full_array.shape == inc_array.shape and np.array_equal(full_array, inc_array))
            artifact_checks[array_name] = {"shape": list(full_array.shape), "exact_equal": equal}

    mapping_ok = frame_comparison["mapping_mismatch_count"] == 0 and frame_comparison["frame_hash_mismatch_count"] == 0
    beat_ok = beat_comparison["beat_mismatch_count"] == 0
    quality_ok = quality_comparison["quality_mismatch_count"] == 0
    artifacts_ok = all(check.get("exact_equal", False) for check in artifact_checks.values()) if artifact_checks else True
    consistent = mapping_ok and beat_ok and quality_ok and artifacts_ok

    return {
        "conclusion": "CONSISTENT" if consistent else "MISMATCH",
        "acceptance_rule": "Revised local closure recomputation must equal full recomputation for every shot, frame mapping, output hash, beat diagnostic, quality row, and interpolated pixel array.",
        "revision": incremental_meta.get("revision"),
        "affected_shot_ids": incremental_meta.get("affected_shot_ids"),
        "recomputed_track_keys": incremental_meta.get("recomputed_track_keys"),
        "reused_baseline_track_keys": incremental_meta.get("reused_baseline_track_keys"),
        "recomputed_beats": incremental_meta.get("recomputed_beats"),
        "reused_beats": incremental_meta.get("reused_beats"),
        "scope_guard": "Only bindings belonging to affected shot intervals were recomputed; no camera-wide or project-wide frame recomputation was performed.",
        "counts": {
            "full_tracks": len(full.track_results),
            "incremental_tracks": len(incremental.track_results),
            "full_assets": len(full.assets),
            "incremental_assets": len(incremental.assets),
        },
        "frame_comparison": frame_comparison,
        "beat_comparison": beat_comparison,
        "quality_comparison": quality_comparison,
        "artifact_checks": artifact_checks,
        "checks": {
            "mapping_and_frame_hashes_ok": mapping_ok,
            "beat_diagnostics_ok": beat_ok,
            "quality_rows_ok": quality_ok,
            "interpolated_pixels_exact_ok": artifacts_ok,
        },
    }


def write_consistency_report(path: str | Path, comparison: dict[str, Any]) -> Path:
    output = Path(path)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(comparison, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    return output
