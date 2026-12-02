"""End-to-end mapping, interpolation, QC, accounting, and persistence."""

from __future__ import annotations

import csv
import json
import math
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .mapping import (
    SourceTrack,
    analyze_beat,
    conversion_decision,
    map_target_frame,
    prepare_track,
    sha256_bytes,
    shot_frame_range,
    source_dependency_closure,
)
from .motion import interpolate_bidirectional
from .quality import classify_quality, compute_quality
from .schema import Project, SchemaIssue, load_project_bundle


@dataclass
class PipelineResult:
    project: Project
    shot_table: list[dict[str, Any]]
    track_results: list[dict[str, Any]]
    beat_results: list[dict[str, Any]]
    shot_summaries: list[dict[str, Any]]
    quality_rows: list[dict[str, Any]]
    assets: list[dict[str, Any]]
    accounting: dict[str, Any]


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.floating):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, Path):
        return str(value)
    return value


def enrich_asset_quality(asset: dict[str, Any], truth_frames: np.ndarray | None, policies: dict[str, float]) -> dict[str, Any]:
    if truth_frames is None:
        asset["quality"] = None
        asset["classification"] = None
        return asset
    truth = truth_frames[int(asset["target_frame"])]
    quality = compute_quality(asset["frame"], truth)
    classification = classify_quality(quality, asset["motion"], policies)
    asset["quality"] = quality
    asset["classification"] = classification
    return asset


def compute_track_result(
    project: Project,
    track: SourceTrack,
    shot: Any,
    binding: Any,
    truth_frames: np.ndarray | None = None,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    policies = project.policies
    decision = conversion_decision(track, project.target_fps, float(policies["integer_ratio_tolerance"]))
    start_frame, end_frame = shot_frame_range(shot, project.target_fps)

    records: list[dict[str, Any]] = []
    assets: list[dict[str, Any]] = []
    for target_frame in range(start_frame, end_frame):
        record = map_target_frame(target_frame, track, project.target_fps, decision)
        if record["is_inserted"]:
            inserted_id = f"{shot.shot_id}|{track.camera_id}|T{target_frame:04d}"
            record["inserted_id"] = inserted_id
            left_frame = track.frames[int(record["left_source_frame"])]
            right_frame = track.frames[int(record["right_source_frame"])]
            motion = interpolate_bidirectional(
                left_frame,
                right_frame,
                float(record["interpolation_weight"]),
                block_size=int(policies["motion_block_size"]),
                search_radius=int(policies["motion_search_radius"]),
                occlusion_diff_threshold=float(policies["occlusion_diff_threshold"]),
                consistency_tolerance_px=float(policies["consistency_tolerance_px"]),
            )
            frame = motion.pop("frame")
            asset = {
                "inserted_id": inserted_id,
                "shot_id": shot.shot_id,
                "camera_id": track.camera_id,
                "role": binding.role,
                "target_frame": target_frame,
                "target_time_s": record["target_time_s"],
                "left_source_frame": record["left_source_frame"],
                "right_source_frame": record["right_source_frame"],
                "weight": record["interpolation_weight"],
                "left_source_time_s": track.start_timestamp_s + record["left_source_frame"] / track.mapping_fps,
                "right_source_time_s": track.start_timestamp_s + record["right_source_frame"] / track.mapping_fps,
                "frame": frame,
                "occlusion_mask": motion.pop("occlusion_mask"),
                "conflict_mask": motion.pop("conflict_mask"),
                "me_failure_mask": motion.pop("me_failure_mask"),
                "motion_vectors_forward": motion.pop("motion_vectors_forward"),
                "motion_vectors_backward": motion.pop("motion_vectors_backward"),
                "motion": motion,
            }
            enrich_asset_quality(asset, truth_frames, policies)
            record["output_sha256"] = sha256_bytes(frame.tobytes())
            for key in (
                "motion_magnitude_mean_px",
                "motion_magnitude_max_px",
                "conflict_block_ratio",
                "conflict_pixel_ratio",
                "me_failure_ratio",
                "occlusion_pixel_ratio",
                "mean_consistency_error_px",
                "max_consistency_error_px",
                "mean_best_ssd",
            ):
                record[key] = motion[key]
            assets.append(asset)
        else:
            output_index = int(record["output_source_index"])
            output_frame = track.frames[output_index]
            record["output_sha256"] = sha256_bytes(np.asarray(output_frame).tobytes())

        records.append(record)

    camera_spec = project.camera(track.camera_id)
    max_offset = max(abs(float(record["frame_offset_s"])) for record in records)
    inserted_count = sum(1 for record in records if record["is_inserted"])
    result = {
        "key": f"{shot.shot_id}|{track.camera_id}",
        "shot_id": shot.shot_id,
        "shot_title": shot.title,
        "camera_id": track.camera_id,
        "camera_name": camera_spec.name,
        "camera_role": camera_spec.role,
        "binding_role": binding.role,
        "master_camera_id": shot.master_camera_id,
        "is_canonical": binding.camera_id == shot.master_camera_id,
        "target_fps": project.target_fps,
        "recorded_source_fps": track.recorded_fps,
        "mapping_source_fps": track.mapping_fps,
        "start_timestamp_s": track.start_timestamp_s,
        "interlaced": track.interlaced,
        "deinterlace": {
            "raw_field_fps": track.recorded_fps if track.interlaced else None,
            "restored_frame_fps": track.mapping_fps if track.interlaced else None,
            "pair_midpoint_offset_s": track.pair_midpoint_offset_s,
            "field_span_s": track.field_span_s,
            "trailing_field_count": track.trailing_field_count,
        },
        "shot_start_frame": start_frame,
        "shot_end_frame_exclusive": end_frame,
        "shot_start_time_s": start_frame / project.target_fps,
        "shot_end_time_s": end_frame / project.target_fps,
        "shot_duration_s": (end_frame - start_frame) / project.target_fps,
        "conversion": decision,
        "output_frame_count": len(records),
        "inserted_frame_count": inserted_count,
        "real_output_frame_count": len(records) - inserted_count,
        "interpolation_ratio": inserted_count / len(records) if records else 0.0,
        "max_abs_frame_offset_s": max_offset,
        "frames": records,
        "dependency_closure": source_dependency_closure(records, track),
    }
    return result, assets


def build_shot_table(project: Project, track_results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    table: list[dict[str, Any]] = []
    for shot in project.shots:
        canonical = next(item for item in track_results if item["key"] == f"{shot.shot_id}|{shot.master_camera_id}")
        table.append(
            {
                "shot_id": shot.shot_id,
                "title": shot.title,
                "declared_start_time_s": shot.start_time_s,
                "declared_end_time_s": shot.end_time_s,
                "start_frame": canonical["shot_start_frame"],
                "end_frame_exclusive": canonical["shot_end_frame_exclusive"],
                "first_output_frame": canonical["shot_start_frame"],
                "last_output_frame": canonical["shot_end_frame_exclusive"] - 1,
                "mapped_start_time_s": canonical["shot_start_time_s"],
                "mapped_end_time_s": canonical["shot_end_time_s"],
                "duration_s": canonical["shot_duration_s"],
                "target_fps": project.target_fps,
                "master_camera_id": shot.master_camera_id,
                "master_camera_name": canonical["camera_name"],
                "source_recorded_fps": canonical["recorded_source_fps"],
                "source_mapping_fps": canonical["mapping_source_fps"],
                "start_timestamp_s": canonical["start_timestamp_s"],
                "conversion_mode": canonical["conversion"]["conversion_mode"],
                "rate_ratio": canonical["conversion"]["rate_ratio_source_over_target"],
            }
        )
    return table


def build_quality_rows(assets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for asset in assets:
        quality = asset.get("quality")
        classification = asset.get("classification")
        if quality is None or classification is None:
            continue
        motion = asset["motion"]
        row = {
            "asset_index": int(asset["asset_index"]),
            "inserted_id": asset["inserted_id"],
            "shot_id": asset["shot_id"],
            "camera_id": asset["camera_id"],
            "target_frame": asset["target_frame"],
            "target_time_s": asset["target_time_s"],
            "left_source_frame": asset["left_source_frame"],
            "right_source_frame": asset["right_source_frame"],
            "weight": asset["weight"],
            "mse": quality["mse"],
            "mae": quality["mae"],
            "max_abs_diff": quality["max_abs_diff"],
            "psnr_db": quality["psnr_db"],
            "ssim": quality["ssim"],
            "motion_mean_magnitude_px": motion["motion_magnitude_mean_px"],
            "motion_max_magnitude_px": motion["motion_magnitude_max_px"],
            "conflict_block_ratio": motion["conflict_block_ratio"],
            "occlusion_pixel_ratio": motion["occlusion_pixel_ratio"],
            "me_failure_ratio": motion["me_failure_ratio"],
            "mean_consistency_error_px": motion["mean_consistency_error_px"],
            "min_psnr_db": classification["thresholds"]["min_psnr_db"],
            "min_ssim": classification["thresholds"]["min_ssim"],
            "max_occlusion_ratio": classification["thresholds"]["max_occlusion_ratio"],
            "max_me_failure_ratio": classification["thresholds"]["max_me_failure_ratio"],
            "quality_ok": classification["quality_ok"],
            "below_quality_limit": classification["below_quality_limit"],
            "me_failed_flag": classification["me_failed_flag"],
            "occlusion_exceeded_flag": classification["occlusion_exceeded_flag"],
            "cause_codes": ";".join(classification["cause_codes"]),
            "primary_cause": classification["primary_cause"],
        }
        rows.append(row)
    return rows


def build_shot_summaries(
    project: Project,
    track_results: list[dict[str, Any]],
    beat_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    max_interp_ratio = float(project.policies["max_interpolation_ratio"])
    beat_tolerance = float(project.policies["beat_tolerance_s"])
    for shot in project.shots:
        canonical = next(item for item in track_results if item["key"] == f"{shot.shot_id}|{shot.master_camera_id}")
        shot_beats = [beat for beat in beat_results if beat["shot_id"] == shot.shot_id]
        max_beat_deviation = max((float(beat["resampled_beat_deviation_s"]) for beat in shot_beats), default=0.0)
        beat_over = any(not beat["within_tolerance"] for beat in shot_beats)
        interp_over = canonical["interpolation_ratio"] > max_interp_ratio + 1e-12
        outside = [beat["beat_id"] for beat in shot_beats if not beat["inside_shot_interval"] or not beat["mapped_frame_inside_shot_range"]]
        over = interp_over or beat_over or bool(outside)

        reasons: list[str] = []
        if interp_over:
            reasons.append(
                f"canonical interpolation ratio {canonical['interpolation_ratio']:.3f} > {max_interp_ratio:.2f}"
            )
        if beat_over:
            reasons.append(f"beat resampling deviation {max_beat_deviation:.4f}s > tolerance {beat_tolerance:.4f}s")
        if outside:
            reasons.append(f"beats outside shot interval: {','.join(outside)}")

        attribution_counts: dict[str, int] = {}
        for beat in shot_beats:
            for code in beat["attribution_codes"]:
                attribution_counts[code] = attribution_counts.get(code, 0) + 1

        recommendation = "PASS"
        if over:
            if interp_over:
                recommendation = "RESHOOT_OR_MOVE_EDIT_POINT: high synthetic-frame ratio; reshoot at 25 fps or align cut points to source cadence"
            elif beat_over:
                recommendation = "ADJUST_BEAT_EDIT_POINT: move edit anchor or use beat-precision interpolation"
            else:
                recommendation = "CHECK_SHOT_BOUNDARY: correct shot interval or beat assignment"

        all_track_ratios = [
            {
                "camera_id": item["camera_id"],
                "role": item["binding_role"],
                "conversion_mode": item["conversion"]["conversion_mode"],
                "interpolation_ratio": item["interpolation_ratio"],
                "inserted_frame_count": item["inserted_frame_count"],
                "output_frame_count": item["output_frame_count"],
            }
            for item in track_results
            if item["shot_id"] == shot.shot_id
        ]
        summaries.append(
            {
                "shot_id": shot.shot_id,
                "title": shot.title,
                "master_camera_id": shot.master_camera_id,
                "canonical_conversion_mode": canonical["conversion"]["conversion_mode"],
                "canonical_rate_ratio": canonical["conversion"]["rate_ratio_source_over_target"],
                "output_frame_count": canonical["output_frame_count"],
                "inserted_frame_count": canonical["inserted_frame_count"],
                "real_output_frame_count": canonical["real_output_frame_count"],
                "interpolation_ratio": canonical["interpolation_ratio"],
                "max_interpolation_ratio_threshold": max_interp_ratio,
                "interpolation_ratio_over_threshold": interp_over,
                "beat_count": len(shot_beats),
                "max_beat_deviation_s": max_beat_deviation,
                "beat_tolerance_s": beat_tolerance,
                "beat_deviation_over_threshold": beat_over,
                "beats_outside_interval": outside,
                "over_threshold": over,
                "threshold_reasons": reasons,
                "attribution_counts": attribution_counts,
                "camera_track_ratios": all_track_ratios,
                "recommendation": recommendation,
            }
        )
    return summaries


def build_accounting(
    project: Project,
    result: PipelineResult,
    tracks: dict[str, SourceTrack] | None = None,
) -> dict[str, Any]:
    canonical_keys = {f"{shot.shot_id}|{shot.master_camera_id}" for shot in project.shots}
    canonical_tracks = [item for item in result.track_results if item["key"] in canonical_keys]
    canonical_output = sum(item["output_frame_count"] for item in canonical_tracks)
    canonical_inserted = sum(item["inserted_frame_count"] for item in canonical_tracks)
    canonical_real = canonical_output - canonical_inserted

    if tracks:
        first_track = next(iter(tracks.values()))
        frame_pixels = int(first_track.frames.shape[1] * first_track.frames.shape[2])
    else:
        frame_pixels = 96 * 64
    frame_bytes = frame_pixels * 3
    real_rgb_bytes = canonical_real * frame_bytes

    real_compressed_bytes = 0
    if tracks:
        for track_result in canonical_tracks:
            track = tracks.get(track_result["camera_id"])
            if track is None:
                continue
            for record in track_result["frames"]:
                if record["is_inserted"]:
                    continue
                source_index = record.get("output_source_index")
                if source_index is None:
                    source_index = record["nearest_source_frame"]
                frame = np.asarray(track.frames[int(source_index)])
                real_compressed_bytes += len(zlib.compress(frame.tobytes(), level=1))

    all_output = sum(item["output_frame_count"] for item in result.track_results)
    all_inserted = sum(item["inserted_frame_count"] for item in result.track_results)
    source_restored_frames = sum(len(track.frames) for track in (tracks or {}).values())
    raw_field_records = sum(
        len(track.parity) if track.parity is not None else len(track.frames)
        for track in (tracks or {}).values()
    )
    return {
        "target_fps": project.target_fps,
        "program_duration_s": project.program_duration_s,
        "canonical_timebase": {
            "scope": "one declared master camera per shot on the unified 25 fps timeline",
            "output_frame_count": canonical_output,
            "real_frame_count": canonical_real,
            "synthetic_inserted_frame_count_excluded_from_real_stats": canonical_inserted,
            "inserted_ratio": canonical_inserted / canonical_output if canonical_output else 0.0,
            "real_rgb_payload_bytes": real_rgb_bytes,
            "estimated_uncompressed_real_bitrate_bps": (
                real_rgb_bytes * 8.0 / project.program_duration_s if project.program_duration_s else 0.0
            ),
            "real_compressed_payload_bytes_zlib_level1": real_compressed_bytes,
            "estimated_zlib_real_bitrate_bps": (
                real_compressed_bytes * 8.0 / project.program_duration_s if project.program_duration_s else 0.0
            ),
            "note": "Interpolated frames are synthetic products and are excluded from real-frame and downstream bitrate counts.",
        },
        "all_camera_tracks": {
            "track_count": len(result.track_results),
            "output_frame_count": all_output,
            "real_output_frame_count": all_output - all_inserted,
            "synthetic_inserted_frame_count": all_inserted,
        },
        "source_material": {
            "restored_progressive_frame_count": source_restored_frames,
            "raw_records_including_fields": raw_field_records,
            "rule": "Inserted frames are output products, never source frames or real-frame statistics.",
        },
        "quality_inserted_asset_count": len(result.assets),
    }


def run_pipeline(project: Project, tracks: dict[str, SourceTrack], truth_frames: np.ndarray | None = None) -> PipelineResult:
    track_results: list[dict[str, Any]] = []
    assets: list[dict[str, Any]] = []
    for binding in project.bindings:
        if binding.camera_id not in tracks:
            project.issues.append(
                SchemaIssue(
                    code="E_SCHEMA",
                    entity=f"binding:{binding.shot_id}:{binding.camera_id}",
                    field_path="camera_bindings",
                    message="bound camera clip failed to load",
                )
            )
            continue
        shot = project.shot(binding.shot_id)
        track_result, track_assets = compute_track_result(project, tracks[binding.camera_id], shot, binding, truth_frames)
        for asset in track_assets:
            asset["asset_index"] = len(assets)
            assets.append(asset)
        track_results.append(track_result)

    shot_table = build_shot_table(project, track_results)

    beat_results: list[dict[str, Any]] = []
    for beat in sorted(project.beats, key=lambda item: item.seq):
        shot = project.shot(beat.shot_id)
        key = f"{shot.shot_id}|{shot.master_camera_id}"
        canonical_track_result = next(item for item in track_results if item["key"] == key)
        canonical_track = tracks[shot.master_camera_id]
        beat_result = analyze_beat(beat, project, shot, canonical_track, canonical_track_result["frames"])
        beat_results.append(beat_result)

    quality_rows = build_quality_rows(assets)

    # Build shot summaries with quality failure IDs attached.
    summaries = build_shot_summaries(project, track_results, beat_results)
    failures_by_shot: dict[str, list[str]] = {}
    for row in quality_rows:
        if row["below_quality_limit"]:
            failures_by_shot.setdefault(row["shot_id"], []).append(row["inserted_id"])
    for summary in summaries:
        summary["quality_failure_ids"] = failures_by_shot.get(summary["shot_id"], [])
        summary["quality_failure_count"] = len(summary["quality_failure_ids"])

    result = PipelineResult(
        project=project,
        shot_table=shot_table,
        track_results=track_results,
        beat_results=beat_results,
        shot_summaries=summaries,
        quality_rows=quality_rows,
        assets=assets,
        accounting={},
    )
    result.accounting = build_accounting(project, result, tracks)
    return result


def report_payload(result: PipelineResult) -> dict[str, Any]:
    return _jsonable(
        {
            "schema_version": "1.0",
            "project_id": result.project.project_id,
            "seed": result.project.seed,
            "target_fps": result.project.target_fps,
            "policies": result.project.policies,
            "schema_issues": [issue.to_dict() for issue in result.project.issues],
            "shot_table": result.shot_table,
            "track_results": result.track_results,
            "beat_results": result.beat_results,
            "shot_summaries": result.shot_summaries,
            "quality_rows": result.quality_rows,
            "accounting": result.accounting,
        }
    )


def _write_csv(path: Path, rows: list[dict[str, Any]], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(_jsonable(row))


def _finite_csv(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    return value


def write_reports(result: PipelineResult, output_dir: str | Path) -> Path:
    out = Path(output_dir)
    (out / "artifacts").mkdir(parents=True, exist_ok=True)
    (out / "baseline").mkdir(parents=True, exist_ok=True)

    payload = report_payload(result)
    (out / "pipeline_report.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    baseline_path = out / "baseline" / "mapping_baseline.json"
    baseline_path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )
    (out / "schema_issues.json").write_text(
        json.dumps(payload["schema_issues"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    _write_csv(
        out / "shot_timebase.csv",
        result.shot_table,
        [
            "shot_id", "title", "declared_start_time_s", "declared_end_time_s", "start_frame",
            "end_frame_exclusive", "first_output_frame", "last_output_frame", "mapped_start_time_s",
            "mapped_end_time_s", "duration_s", "target_fps", "master_camera_id", "master_camera_name",
            "source_recorded_fps", "source_mapping_fps", "start_timestamp_s", "conversion_mode", "rate_ratio",
        ],
    )

    shot_rows = []
    for track in result.track_results:
        shot_rows.append(
            {
                "shot_id": track["shot_id"],
                "shot_title": track["shot_title"],
                "camera_id": track["camera_id"],
                "camera_name": track["camera_name"],
                "camera_role": track["camera_role"],
                "binding_role": track["binding_role"],
                "master_camera_id": track["master_camera_id"],
                "is_canonical": track["is_canonical"],
                "target_fps": track["target_fps"],
                "source_recorded_fps": track["recorded_source_fps"],
                "source_mapping_fps": track["mapping_source_fps"],
                "start_timestamp_s": track["start_timestamp_s"],
                "interlaced": track["interlaced"],
                "shot_start_frame": track["shot_start_frame"],
                "shot_end_frame_exclusive": track["shot_end_frame_exclusive"],
                "shot_start_time_s": track["shot_start_time_s"],
                "shot_end_time_s": track["shot_end_time_s"],
                "shot_duration_s": track["shot_duration_s"],
                "conversion_mode": track["conversion"]["conversion_mode"],
                "rate_ratio": track["conversion"]["rate_ratio_source_over_target"],
                "ratio_distance_to_integer": track["conversion"]["ratio_distance_to_integer"],
                "integer_ratio_tolerance": track["conversion"]["integer_ratio_tolerance"],
                "selection_basis": track["conversion"]["selection_basis"],
                "output_frame_count": track["output_frame_count"],
                "real_output_frame_count": track["real_output_frame_count"],
                "inserted_frame_count": track["inserted_frame_count"],
                "interpolation_ratio": track["interpolation_ratio"],
                "max_abs_frame_offset_s": track["max_abs_frame_offset_s"],
                "dependency_closure_min": track["dependency_closure"]["closure_min"],
                "dependency_closure_max": track["dependency_closure"]["closure_max"],
            }
        )
    _write_csv(
        out / "shot_frame_table.csv",
        shot_rows,
        [
            "shot_id", "shot_title", "camera_id", "camera_name", "camera_role", "binding_role",
            "master_camera_id", "is_canonical", "target_fps", "source_recorded_fps", "source_mapping_fps",
            "start_timestamp_s", "interlaced", "shot_start_frame", "shot_end_frame_exclusive",
            "shot_start_time_s", "shot_end_time_s", "shot_duration_s", "conversion_mode", "rate_ratio",
            "ratio_distance_to_integer", "integer_ratio_tolerance", "selection_basis", "output_frame_count",
            "real_output_frame_count", "inserted_frame_count", "interpolation_ratio",
            "max_abs_frame_offset_s", "dependency_closure_min", "dependency_closure_max",
        ],
    )

    quality_by_id = {row["inserted_id"]: row for row in result.quality_rows}
    frame_rows = []
    for track in result.track_results:
        for record in track["frames"]:
            quality_row = quality_by_id.get(record.get("inserted_id"), {})
            row = {key: record.get(key) for key in [
                "target_frame", "target_time_s", "source_position", "left_source_frame",
                "right_source_frame", "interpolation_weight", "exact_coincident", "nearest_source_frame",
                "nearest_source_time_s", "frame_offset_s", "method", "conversion_path", "is_inserted",
                "inserted_id", "output_source_index", "output_sha256",
            ]}
            row.update(
                {
                    "shot_id": track["shot_id"],
                    "camera_id": track["camera_id"],
                    "binding_role": track["binding_role"],
                    "motion_mean_magnitude_px": quality_row.get("motion_mean_magnitude_px", record.get("motion_magnitude_mean_px")),
                    "motion_max_magnitude_px": quality_row.get("motion_max_magnitude_px", record.get("motion_magnitude_max_px")),
                    "conflict_block_ratio": quality_row.get("conflict_block_ratio", record.get("conflict_block_ratio")),
                    "occlusion_pixel_ratio": quality_row.get("occlusion_pixel_ratio", record.get("occlusion_pixel_ratio")),
                    "me_failure_ratio": quality_row.get("me_failure_ratio", record.get("me_failure_ratio")),
                    "quality_psnr_db": _finite_csv(quality_row.get("psnr_db", "")),
                    "quality_ssim": quality_row.get("ssim", ""),
                    "quality_cause": quality_row.get("primary_cause", ""),
                }
            )
            frame_rows.append(row)
    _write_csv(
        out / "frame_mapping.csv",
        frame_rows,
        [
            "shot_id", "camera_id", "binding_role", "target_frame", "target_time_s", "source_position",
            "left_source_frame", "right_source_frame", "interpolation_weight", "exact_coincident",
            "nearest_source_frame", "nearest_source_time_s", "frame_offset_s", "method", "conversion_path",
            "is_inserted", "inserted_id", "output_source_index", "output_sha256",
            "motion_mean_magnitude_px", "motion_max_magnitude_px", "conflict_block_ratio",
            "occlusion_pixel_ratio", "me_failure_ratio", "quality_psnr_db", "quality_ssim", "quality_cause",
        ],
    )

    interpolation_rows = []
    for asset in result.assets:
        row = {
            "asset_index": asset["asset_index"],
            "inserted_id": asset["inserted_id"],
            "shot_id": asset["shot_id"],
            "camera_id": asset["camera_id"],
            "target_frame": asset["target_frame"],
            "target_time_s": asset["target_time_s"],
            "left_source_frame": asset["left_source_frame"],
            "right_source_frame": asset["right_source_frame"],
            "weight": asset["weight"],
            "left_source_time_s": asset["left_source_time_s"],
            "right_source_time_s": asset["right_source_time_s"],
        }
        row.update(asset["motion"])
        if asset.get("quality"):
            row["psnr_db"] = _finite_csv(asset["quality"]["psnr_db"])
            row["ssim"] = asset["quality"]["ssim"]
            row["mae"] = asset["quality"]["mae"]
        if asset.get("classification"):
            row["quality_ok"] = asset["classification"]["quality_ok"]
            row["primary_cause"] = asset["classification"]["primary_cause"]
            row["cause_codes"] = ";".join(asset["classification"]["cause_codes"])
        interpolation_rows.append(row)
    _write_csv(
        out / "interpolation_frames.csv",
        interpolation_rows,
        [
            "asset_index", "inserted_id", "shot_id", "camera_id", "target_frame", "target_time_s",
            "left_source_frame", "right_source_frame", "weight", "left_source_time_s", "right_source_time_s",
            "motion_magnitude_mean_px", "motion_magnitude_max_px", "motion_vector_block_count",
            "mean_consistency_error_px", "max_consistency_error_px", "conflict_block_count",
            "conflict_block_ratio", "conflict_pixel_ratio", "me_failed_block_count", "me_failure_ratio",
            "occlusion_pixel_count", "occlusion_pixel_ratio", "mean_best_ssd", "prediction_diff_mean",
            "prediction_diff_max", "psnr_db", "ssim", "mae", "quality_ok", "primary_cause", "cause_codes",
        ],
    )

    beat_rows = []
    for beat in result.beat_results:
        evidence = beat["attribution_evidence"]
        beat_rows.append(
            {
                "beat_seq": beat["seq"],
                "beat_id": beat["beat_id"],
                "beat_type": beat["beat_type"],
                "shot_id": beat["shot_id"],
                "label": beat["label"],
                "beat_time_s": beat["beat_time_s"],
                "target_frame": beat["target_frame"],
                "target_time_s": beat["target_time_s"],
                "target_quantization_s": beat["target_quantization_s"],
                "resampled_beat_deviation_s": beat["resampled_beat_deviation_s"],
                "beat_tolerance_s": beat["beat_tolerance_s"],
                "within_tolerance": beat["within_tolerance"],
                "inside_shot_interval": beat["inside_shot_interval"],
                "mapped_frame_inside_shot_range": beat["mapped_frame_inside_shot_range"],
                "canonical_camera_id": beat["canonical_camera_id"],
                "canonical_method": beat["canonical_method"],
                "exact_source_position": beat["exact_source_mapping"]["source_position"],
                "exact_left_source_frame": beat["exact_source_mapping"]["left_source_frame"],
                "exact_right_source_frame": beat["exact_source_mapping"]["right_source_frame"],
                "exact_weight": beat["exact_source_mapping"]["weight"],
                "attribution_codes": ";".join(beat["attribution_codes"]),
                "primary_attribution": beat["primary_attribution"],
                "attribution_scores_s": json.dumps(beat["attribution_scores_s"], ensure_ascii=False),
                "attribution_evidence_json": json.dumps(_jsonable(evidence), ensure_ascii=False, sort_keys=True),
            }
        )
    _write_csv(
        out / "beat_diagnostics.csv",
        beat_rows,
        [
            "beat_seq", "beat_id", "beat_type", "shot_id", "label", "beat_time_s", "target_frame",
            "target_time_s", "target_quantization_s", "resampled_beat_deviation_s", "beat_tolerance_s",
            "within_tolerance", "inside_shot_interval", "mapped_frame_inside_shot_range",
            "canonical_camera_id", "canonical_method", "exact_source_position", "exact_left_source_frame",
            "exact_right_source_frame", "exact_weight", "attribution_codes", "primary_attribution",
            "attribution_scores_s", "attribution_evidence_json",
        ],
    )

    shot_diag_rows = []
    for summary in result.shot_summaries:
        row = dict(summary)
        row["threshold_reasons"] = " | ".join(summary["threshold_reasons"])
        row["attribution_counts"] = json.dumps(summary["attribution_counts"], ensure_ascii=False)
        row["camera_track_ratios"] = json.dumps(summary["camera_track_ratios"], ensure_ascii=False)
        shot_diag_rows.append(row)
    _write_csv(
        out / "shot_diagnostics.csv",
        shot_diag_rows,
        [
            "shot_id", "title", "master_camera_id", "canonical_conversion_mode", "canonical_rate_ratio",
            "output_frame_count", "inserted_frame_count", "real_output_frame_count", "interpolation_ratio",
            "max_interpolation_ratio_threshold", "interpolation_ratio_over_threshold", "beat_count",
            "max_beat_deviation_s", "beat_tolerance_s", "beat_deviation_over_threshold",
            "beats_outside_interval", "over_threshold", "threshold_reasons", "attribution_counts",
            "camera_track_ratios", "quality_failure_count", "quality_failure_ids", "recommendation",
        ],
    )

    _write_csv(out / "quality_report.csv", result.quality_rows, list(result.quality_rows[0].keys()) if result.quality_rows else [
        "inserted_id", "psnr_db", "ssim", "primary_cause"
    ])
    failures = [row for row in result.quality_rows if row["below_quality_limit"]]
    _write_csv(out / "quality_failures.csv", failures, list(result.quality_rows[0].keys()) if result.quality_rows else [
        "inserted_id", "psnr_db", "ssim", "primary_cause"
    ])
    over_shots = [row for row in result.shot_summaries if row["over_threshold"]]
    over_rows = []
    for summary in over_shots:
        over_rows.append(
            {
                "shot_id": summary["shot_id"],
                "master_camera_id": summary["master_camera_id"],
                "interpolation_ratio": summary["interpolation_ratio"],
                "max_beat_deviation_s": summary["max_beat_deviation_s"],
                "threshold_reasons": " | ".join(summary["threshold_reasons"]),
                "attribution_counts": json.dumps(summary["attribution_counts"], ensure_ascii=False),
                "quality_failure_ids": ";".join(summary["quality_failure_ids"]),
                "recommendation": summary["recommendation"],
            }
        )
    _write_csv(
        out / "over_threshold_shots.csv",
        over_rows,
        [
            "shot_id", "master_camera_id", "interpolation_ratio", "max_beat_deviation_s",
            "threshold_reasons", "attribution_counts", "quality_failure_ids", "recommendation",
        ],
    )

    (out / "frame_accounting.json").write_text(
        json.dumps(_jsonable(result.accounting), ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    if result.assets:
        artifact_path = out / "artifacts" / "interpolated_frames.npz"
        np.savez_compressed(
            artifact_path,
            frames=np.stack([asset["frame"] for asset in result.assets]),
            occlusion_masks=np.stack([asset["occlusion_mask"] for asset in result.assets]),
            conflict_masks=np.stack([asset["conflict_mask"] for asset in result.assets]),
            me_failure_masks=np.stack([asset["me_failure_mask"] for asset in result.assets]),
            motion_vectors_forward=np.stack([asset["motion_vectors_forward"] for asset in result.assets]),
            motion_vectors_backward=np.stack([asset["motion_vectors_backward"] for asset in result.assets]),
            pixel_abs_diffs=np.stack([asset["quality"]["abs_diff_map"] if asset.get("quality") else np.zeros_like(asset["frame"]) for asset in result.assets]),
            inserted_ids=np.array([asset["inserted_id"] for asset in result.assets], dtype=str),
            asset_indices=np.array([asset["asset_index"] for asset in result.assets], dtype=np.int64),
        )
        (out / "baseline" / "artifact_manifest.json").write_text(
            json.dumps(
                {
                    "artifact": "../artifacts/interpolated_frames.npz",
                    "asset_count": len(result.assets),
                    "arrays": {
                        "frames": list(np.stack([asset["frame"] for asset in result.assets]).shape),
                        "occlusion_masks": list(np.stack([asset["occlusion_mask"] for asset in result.assets]).shape),
                    },
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    _write_markdown_view(result, out / "diagnostic_view.md", over_shots, failures)
    return out


def _write_markdown_view(
    result: PipelineResult,
    path: Path,
    over_shots: list[dict[str, Any]],
    failures: list[dict[str, Any]],
) -> None:
    lines = [
        "# 木偶剧场 25fps 对齐与核验视图",
        "",
        f"- 工程：`{result.project.project_id}`；种子：`{result.project.seed}`",
        f"- 目标时间基：`{result.project.target_fps:g} fps`；容差：`{result.project.policies['beat_tolerance_s']:g} s`",
        f"- 镜头数：{len(result.shot_table)}；机位轨迹数：{len(result.track_results)}；插帧资产：{len(result.assets)}",
        "",
        "## 逐镜头时间基（主机位）",
        "",
        "| 镜头 | 主机位 | 目标帧区间 | 时刻区间(s) | 时长(s) | 转换 | 插帧比例 | 最大节拍偏差(s) | 结论 |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for summary in result.shot_summaries:
        table = next(item for item in result.shot_table if item["shot_id"] == summary["shot_id"])
        lines.append(
            f"| {summary['shot_id']} | {summary['master_camera_id']} | "
            f"{table['start_frame']}–{table['end_frame_exclusive']} | "
            f"{table['mapped_start_time_s']:.2f}–{table['mapped_end_time_s']:.2f} | "
            f"{table['duration_s']:.2f} | {summary['canonical_conversion_mode']} | "
            f"{summary['interpolation_ratio']:.1%} | {summary['max_beat_deviation_s']:.4f} | "
            f"{'超阈值' if summary['over_threshold'] else '通过'} |"
        )
    lines.extend(["", "## 超阈值镜头与归因", ""])
    if not over_shots:
        lines.append("无超阈值镜头。")
    for summary in over_shots:
        lines.append(f"### {summary['shot_id']} / {summary['master_camera_id']}")
        for reason in summary["threshold_reasons"]:
            lines.append(f"- {reason}")
        lines.append(f"- 归因计数：`{json.dumps(summary['attribution_counts'], ensure_ascii=False)}`")
        lines.append(f"- 建议：{summary['recommendation']}")
        if summary["quality_failure_ids"]:
            lines.append(f"- 质量不达标插帧：{', '.join(summary['quality_failure_ids'])}")
    lines.extend(["", "## 低于质量下限的插帧", ""])
    if not failures:
        lines.append("无。")
    else:
        lines.append("| 插帧编号 | 镜头/机位 | PSNR(dB) | SSIM | 遮挡比例 | ME失败比例 | 主因 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for row in failures:
            psnr = "inf" if not math.isfinite(row["psnr_db"]) else f"{row['psnr_db']:.2f}"
            lines.append(
                f"| {row['inserted_id']} | {row['shot_id']}/{row['camera_id']} | {psnr} | "
                f"{row['ssim']:.4f} | {row['occlusion_pixel_ratio']:.3f} | "
                f"{row['me_failure_ratio']:.3f} | {row['primary_cause']} |"
            )
    lines.extend(
        [
            "",
            "## 持久化文件",
            "- `shot_timebase.csv`：逐镜头起止帧号、时刻与时长。",
            "- `shot_frame_table.csv`：全部机位轨迹的转换方式、依据、偏移与插帧比例。",
            "- `frame_mapping.csv`：逐目标帧的源帧位置、左右帧、权重与哈希。",
            "- `interpolation_frames.csv` 与 `artifacts/interpolated_frames.npz`：插帧清单、像素、运动统计和掩码。",
            "- `beat_diagnostics.csv`：节拍偏差、归因代码和可追溯中间量。",
            "- `quality_report.csv` / `quality_failures.csv`：逐帧 PSNR/SSIM 与失败原因。",
            "- `over_threshold_shots.csv`：重拍或调整剪辑点候选。",
            "- `baseline/mapping_baseline.json`：历史映射基线，供修订后局部重算读取。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def load_truth_frames(project: Project) -> np.ndarray | None:
    truth_path = project.root / "truth" / "truth_target_frames.npy"
    if truth_path.is_file():
        return np.load(truth_path, allow_pickle=False)
    return None


def process_directory(project_dir: str | Path, output_dir: str | Path) -> PipelineResult:
    project, clips = load_project_bundle(project_dir)
    tracks = {camera_id: prepare_track(clip) for camera_id, clip in clips.items()}
    truth = load_truth_frames(project)
    result = run_pipeline(project, tracks, truth)
    write_reports(result, output_dir)
    return result
