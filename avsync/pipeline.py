from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .audio import AudioDetectionResult, audio_anchor_tables, detect_audio_anchors
from .dataset import Dataset
from .sync import (
    build_audio_consensus,
    build_corrected_timebase,
    build_result_tables,
    corrections_from_measurements,
    measure_all_segments,
    measure_segment_camera,
)
from .timebase import build_timebase_mapping
from .timeline import build_editorial_timeline, mapping_truth_error
from .util import clean_number, read_json, write_json
from .video import VideoDetectionResult, detect_visual_anchors, visual_anchor_tables


@dataclass
class FullAnalysis:
    starts: dict[str, float]
    tolerance_ms: float
    result: dict[str, Any]


def run_full_analysis(
    dataset: Dataset,
    starts: dict[str, float],
    tolerance_ms: float,
) -> FullAnalysis:
    mapping = build_timebase_mapping(dataset, starts)
    audio_results = detect_audio_anchors(dataset, starts)
    video_results = detect_visual_anchors(dataset, starts)
    initial_measurements = measure_all_segments(
        dataset, audio_results, video_results, phase="initial"
    )
    corrections = corrections_from_measurements(initial_measurements)
    measurable_by_key = {
        (row["camera_id"], row["segment_id"]): bool(row["measurable"])
        for row in initial_measurements["measurements"]
    }
    corrected_timebase = build_corrected_timebase(mapping, corrections)

    shifted_video_results = detect_visual_anchors(
        dataset, starts, timeline_shifts=corrections
    )
    recheck_measurements = measure_all_segments(
        dataset, audio_results, shifted_video_results, phase="recheck"
    )
    correction_tables = build_result_tables(
        initial_measurements, recheck_measurements, tolerance_ms
    )
    timeline = build_editorial_timeline(dataset, starts, correction_tables)
    truth_check = mapping_truth_error(mapping)
    result = {
        "timebase_mapping": mapping,
        "timebase_truth_check": truth_check,
        "audio_anchor_tables": audio_anchor_tables(audio_results),
        "visual_anchor_tables": visual_anchor_tables(video_results),
        "visual_anchor_tables_after_correction": visual_anchor_tables(
            shifted_video_results
        ),
        "initial_measurements": initial_measurements,
        "correction": {
            "schema": "segment_correction_offsets",
            "unit": "millisecond",
            "corrections": [
                {
                    "segment_id": segment["id"],
                    "camera_id": camera["id"],
                    "correction_ms": (
                        int(
                            corrections.get(
                                (str(camera["id"]), str(segment["id"])), 0
                            )
                        )
                        if measurable_by_key.get(
                            (str(camera["id"]), str(segment["id"])), False
                        )
                        else None
                    ),
                }
                for segment in dataset.segments
                for camera in dataset.cameras
            ],
        },
        "corrected_timebase": corrected_timebase,
        "recheck_measurements": recheck_measurements,
        "sync_result": correction_tables,
        "timeline_exchange": timeline,
        "summary": {
            "unit": "millisecond",
            "timebase_max_truth_error_ms": truth_check["max_error_ms"],
            "timebase_within_1ms": truth_check["within_1ms"],
            "measurable_count": correction_tables["summary"]["measurable_count"],
            "unmeasurable_count": correction_tables["summary"]["unmeasurable_count"],
            "within_tolerance_count": correction_tables["summary"][
                "within_tolerance_count"
            ],
            "over_tolerance_count": correction_tables["summary"][
                "over_tolerance_count"
            ],
            "tolerance_ms": clean_number(tolerance_ms),
        },
    }
    return FullAnalysis(starts=starts, tolerance_ms=tolerance_ms, result=result)


OUTPUT_FILES = {
    "timebase_mapping": "timebase_mapping.json",
    "timebase_truth_check": "timebase_truth_check.json",
    "audio_anchor_tables": "audio_anchors.json",
    "visual_anchor_tables": "visual_anchors.json",
    "visual_anchor_tables_after_correction": "visual_anchors_after_correction.json",
    "initial_measurements": "initial_measurements.json",
    "correction": "correction_offsets.json",
    "corrected_timebase": "corrected_timebase.json",
    "recheck_measurements": "recheck_measurements.json",
    "sync_result": "sync_result.json",
    "timeline_exchange": "timeline_exchange.json",
}


def write_result_files(result: dict[str, Any], out_dir: str | Path) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    written: dict[str, str] = {}
    for key, filename in OUTPUT_FILES.items():
        write_json(out / filename, result[key])
        written[key] = str(out / filename)
    over_tolerance = result["sync_result"]["over_tolerance"]
    write_json(out / "over_tolerance.json", over_tolerance)
    written["over_tolerance"] = str(out / "over_tolerance.json")
    unmeasurable = result["sync_result"]["unmeasurable"]
    write_json(out / "unmeasurable.json", unmeasurable)
    written["unmeasurable"] = str(out / "unmeasurable.json")
    write_json(out / "run_summary.json", result["summary"])
    written["run_summary"] = str(out / "run_summary.json")
    return written


def _anchor_results_from_tables(
    table: dict[str, Any],
    *,
    video: bool,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for row in table["cameras"] if video else table["tracks"]:
        source_id = str(row["camera_id" if video else "track_id"])
        if video:
            results[source_id] = VideoDetectionResult(
                camera_id=source_id,
                anchors=[dict(anchor) for anchor in row["anchors"]],
                feature_stats=dict(row["feature_config"]),
            )
        else:
            results[source_id] = AudioDetectionResult(
                track_id=source_id,
                anchors=[dict(anchor) for anchor in row["anchors"]],
                features=dict(row["feature_config"]),
                frame_times_ms=np.array([], dtype=np.float64),
                energy=np.array([], dtype=np.float64),
                flux=np.array([], dtype=np.float64),
                combined=np.array([], dtype=np.float64),
            )
    return results


def _merge_video_results(
    baseline: dict[str, VideoDetectionResult],
    replacement: dict[str, VideoDetectionResult],
    affected_pairs: set[tuple[str, str]],
    segments: list[dict[str, Any]],
) -> dict[str, VideoDetectionResult]:
    merged: dict[str, VideoDetectionResult] = {}
    for camera_id, baseline_result in baseline.items():
        anchors = [
            dict(anchor)
            for anchor in baseline_result.anchors
            if (camera_id, str(anchor["segment_id"])) not in affected_pairs
        ]
        if camera_id in replacement:
            anchors.extend(
                dict(anchor) for anchor in replacement[camera_id].anchors
            )
        anchors.sort(key=lambda row: (row["time_exact_ms"], row["event_id"]))
        for index, anchor in enumerate(anchors):
            anchor["event_id"] = f"video_{camera_id}_{index:04d}"
        merged[camera_id] = VideoDetectionResult(
            camera_id=camera_id,
            anchors=anchors,
            feature_stats={
                **baseline_result.feature_stats,
                **replacement.get(camera_id, baseline_result).feature_stats,
            },
        )
    return merged


def _assemble_measurements(
    dataset: Dataset,
    consensus: list[dict[str, Any]],
    measurement_by_key: dict[tuple[str, str], dict[str, Any]],
    *,
    phase: str,
) -> dict[str, Any]:
    measurements: list[dict[str, Any]] = []
    segment_summaries: list[dict[str, Any]] = []
    for segment in dataset.segments:
        segment_id = str(segment["id"])
        camera_rows: list[dict[str, Any]] = []
        for camera in dataset.cameras:
            camera_id = str(camera["id"])
            row = measurement_by_key[(camera_id, segment_id)]
            measurements.append(row)
            camera_rows.append(
                {
                    "camera_id": camera_id,
                    "measurable": row["measurable"],
                    "bias_ms": row["bias_ms"],
                    "correction_ms": row.get("correction_ms"),
                    "direction": row["direction"],
                }
            )
        segment_summaries.append(
            {
                "segment_id": segment_id,
                "start_ms": int(segment["start_ms"]),
                "end_ms": int(segment["end_ms"]),
                "audio_anchor_count": sum(
                    1
                    for anchor in consensus
                    if anchor["segment_id"] == segment_id
                ),
                "cameras": camera_rows,
            }
        )
    return {
        "schema": "sync_measurements",
        "unit": "millisecond",
        "phase": phase,
        "minimum_anchors_required": 2,
        "cross_correlation": {
            "event_train_unit_ms": 1,
            "kernel_sigma_ms": 2.0,
            "max_lag_ms": 160,
            "refinement": "one-to-one nearest-anchor pairing after coarse lag",
        },
        "consensus_audio_anchors": consensus,
        "segments": segment_summaries,
        "measurements": measurements,
    }


def _affected_dependency(
    dataset: Dataset,
    baseline_result: dict[str, Any],
    baseline_starts: dict[str, float],
    new_starts: dict[str, float],
    revisions: dict[str, float],
) -> dict[str, Any]:
    baseline_mapping = build_timebase_mapping(dataset, baseline_starts)
    revised_mapping = build_timebase_mapping(dataset, new_starts)
    affected_segments: set[str] = set()
    affected_pairs: set[tuple[str, str]] = set()
    affected_cameras: set[str] = set()
    affected_audio_tracks: set[str] = set()
    reasons: list[dict[str, Any]] = []

    audio_table = baseline_result["audio_anchor_tables"]["tracks"]
    visual_table = baseline_result["visual_anchor_tables"]["cameras"]
    audio_anchors_by_track: dict[str, set[str]] = {}
    for track in audio_table:
        audio_anchors_by_track[str(track["track_id"])] = {
            str(anchor["segment_id"]) for anchor in track["anchors"]
        }
    visual_anchors_by_camera: dict[str, set[str]] = {}
    for camera in visual_table:
        visual_anchors_by_camera[str(camera["camera_id"])] = {
            str(anchor["segment_id"]) for anchor in camera["anchors"]
        }

    segment_mapping_baseline = {
        str(segment["segment_id"]): segment
        for segment in baseline_mapping["segments"]
    }
    segment_mapping_revised = {
        str(segment["segment_id"]): segment
        for segment in revised_mapping["segments"]
    }
    for source_id, new_start in revisions.items():
        delta = float(new_start) - float(baseline_starts[source_id])
        is_camera = any(camera["id"] == source_id for camera in dataset.cameras)
        if is_camera:
            affected_cameras.add(source_id)
            anchor_segments = visual_anchors_by_camera.get(source_id, set())
            for segment in dataset.segments:
                segment_id = str(segment["id"])
                base_camera_row = next(
                    row
                    for row in segment_mapping_baseline[segment_id]["camera_timebase"]
                    if row["camera_id"] == source_id
                )
                new_camera_row = next(
                    row
                    for row in segment_mapping_revised[segment_id]["camera_timebase"]
                    if row["camera_id"] == source_id
                )
                mapping_changed = any(
                    base_camera_row.get(field) != new_camera_row.get(field)
                    for field in ("frame_start", "frame_end", "mapped_start_ms", "mapped_end_ms")
                )
                anchor_member = segment_id in anchor_segments
                if mapping_changed or anchor_member:
                    affected_segments.add(segment_id)
                    affected_pairs.add((source_id, segment_id))
                    reasons.append(
                        {
                            "source_id": source_id,
                            "segment_id": segment_id,
                            "mapping_changed": mapping_changed,
                            "anchor_belongs_to_segment": anchor_member,
                            "delta_ms": clean_number(delta),
                        }
                    )
        else:
            affected_audio_tracks.add(source_id)
            anchor_segments = audio_anchors_by_track.get(source_id, set())
            for segment in dataset.segments:
                segment_id = str(segment["id"])
                base_audio_row = next(
                    row
                    for row in segment_mapping_baseline[segment_id]["audio_timebase"]
                    if row["track_id"] == source_id
                )
                new_audio_row = next(
                    row
                    for row in segment_mapping_revised[segment_id]["audio_timebase"]
                    if row["track_id"] == source_id
                )
                mapping_changed = any(
                    base_audio_row.get(field) != new_audio_row.get(field)
                    for field in ("sample_start", "sample_end", "mapped_start_ms", "mapped_end_ms")
                )
                anchor_member = segment_id in anchor_segments
                if mapping_changed or anchor_member:
                    affected_segments.add(segment_id)
                    reasons.append(
                        {
                            "source_id": source_id,
                            "segment_id": segment_id,
                            "mapping_changed": mapping_changed,
                            "anchor_belongs_to_segment": anchor_member,
                            "delta_ms": clean_number(delta),
                        }
                    )
                    for camera in dataset.cameras:
                        affected_pairs.add((str(camera["id"]), segment_id))

    return {
        "segments": sorted(affected_segments),
        "camera_segment_pairs": sorted(affected_pairs),
        "cameras": sorted(affected_cameras),
        "audio_tracks": sorted(affected_audio_tracks),
        "reasons": reasons,
        "reuse_segments": sorted(
            str(segment["id"])
            for segment in dataset.segments
            if str(segment["id"]) not in affected_segments
        ),
    }


def run_incremental_recompute(
    dataset: Dataset,
    baseline_snapshot: dict[str, Any],
    revisions: dict[str, float],
    tolerance_ms: float,
) -> dict[str, Any]:
    baseline_result = baseline_snapshot["result"]
    baseline_starts = {
        key: float(value)
        for key, value in baseline_snapshot["effective_start_ms"].items()
    }
    new_starts = dict(baseline_starts)
    new_starts.update({key: float(value) for key, value in revisions.items()})
    affected = _affected_dependency(
        dataset, baseline_result, baseline_starts, new_starts, revisions
    )
    affected_pairs = {
        (str(camera_id), str(segment_id))
        for camera_id, segment_id in affected["camera_segment_pairs"]
    }
    affected_segments = set(affected["segments"])

    audio_results = _anchor_results_from_tables(
        baseline_result["audio_anchor_tables"], video=False
    )
    revised_audio_tracks = affected["audio_tracks"]
    if revised_audio_tracks:
        replacement_audio = detect_audio_anchors(
            dataset,
            new_starts,
            segment_filter=affected_segments,
            track_filter=revised_audio_tracks,
        )
        for track_id, replacement in replacement_audio.items():
            baseline_anchors = [
                anchor
                for anchor in audio_results[track_id].anchors
                if str(anchor["segment_id"]) not in affected_segments
            ]
            merged_anchors = sorted(
                baseline_anchors + [dict(anchor) for anchor in replacement.anchors],
                key=lambda row: (row["time_exact_ms"], row["event_id"]),
            )
            for index, anchor in enumerate(merged_anchors):
                anchor["event_id"] = f"audio_{track_id}_{index:04d}"
            audio_results[track_id].anchors = merged_anchors
    consensus = build_audio_consensus(audio_results)

    video_results = _anchor_results_from_tables(
        baseline_result["visual_anchor_tables"], video=True
    )
    if affected["cameras"]:
        replacement_video = detect_visual_anchors(
            dataset,
            new_starts,
            segment_filter=affected_segments,
            camera_filter=affected["cameras"],
        )
        video_results = _merge_video_results(
            video_results,
            replacement_video,
            affected_pairs,
            dataset.segments,
        )

    baseline_initial_by_key = {
        (str(row["camera_id"]), str(row["segment_id"])): dict(row)
        for row in baseline_result["initial_measurements"]["measurements"]
    }
    initial_by_key = dict(baseline_initial_by_key)
    for camera_id, segment_id in sorted(affected_pairs):
        segment = next(
            segment for segment in dataset.segments if str(segment["id"]) == segment_id
        )
        segment_audio = [
            anchor for anchor in consensus if anchor["segment_id"] == segment_id
        ]
        segment_video = [
            anchor
            for anchor in video_results[camera_id].anchors
            if anchor["segment_id"] == segment_id
        ]
        initial_by_key[(camera_id, segment_id)] = measure_segment_camera(
            segment_audio,
            segment_video,
            segment,
            camera_id,
            phase="initial",
        )
    local_initial = _assemble_measurements(
        dataset, consensus, initial_by_key, phase="initial"
    )
    local_corrections = corrections_from_measurements(local_initial)
    local_measurable_by_key = {
        (row["camera_id"], row["segment_id"]): bool(row["measurable"])
        for row in local_initial["measurements"]
    }

    recheck_video_results = _anchor_results_from_tables(
        baseline_result["visual_anchor_tables_after_correction"], video=True
    )
    if affected_pairs:
        recheck_cameras = sorted({camera_id for camera_id, _ in affected_pairs})
        shifted = detect_visual_anchors(
            dataset,
            new_starts,
            segment_filter=affected_segments,
            camera_filter=recheck_cameras,
            timeline_shifts=local_corrections,
        )
        recheck_video_results = _merge_video_results(
            recheck_video_results,
            shifted,
            affected_pairs,
            dataset.segments,
        )
    baseline_recheck_by_key = {
        (str(row["camera_id"]), str(row["segment_id"])): dict(row)
        for row in baseline_result["recheck_measurements"]["measurements"]
    }
    recheck_by_key = dict(baseline_recheck_by_key)
    for camera_id, segment_id in sorted(affected_pairs):
        segment = next(
            segment for segment in dataset.segments if str(segment["id"]) == segment_id
        )
        segment_audio = [
            anchor for anchor in consensus if anchor["segment_id"] == segment_id
        ]
        segment_video = [
            anchor
            for anchor in recheck_video_results[camera_id].anchors
            if anchor["segment_id"] == segment_id
        ]
        recheck_by_key[(camera_id, segment_id)] = measure_segment_camera(
            segment_audio,
            segment_video,
            segment,
            camera_id,
            phase="recheck",
        )
    local_recheck = _assemble_measurements(
        dataset, consensus, recheck_by_key, phase="recheck"
    )
    local_tables = build_result_tables(local_initial, local_recheck, tolerance_ms)

    mapping = build_timebase_mapping(dataset, new_starts)
    mapping["incremental_recompute"] = {
        "affected_segments": affected["segments"],
        "reused_segments": affected["reuse_segments"],
        "affected_camera_segment_pairs": [
            {"camera_id": camera_id, "segment_id": segment_id}
            for camera_id, segment_id in sorted(affected_pairs)
        ],
    }
    corrected_timebase = build_corrected_timebase(mapping, local_corrections)
    timeline = build_editorial_timeline(dataset, new_starts, local_tables)
    result = {
        "timebase_mapping": mapping,
        "timebase_truth_check": mapping_truth_error(mapping),
        "audio_anchor_tables": audio_anchor_tables(audio_results),
        "visual_anchor_tables": visual_anchor_tables(video_results),
        "visual_anchor_tables_after_correction": visual_anchor_tables(
            recheck_video_results
        ),
        "initial_measurements": local_initial,
        "correction": {
            "schema": "segment_correction_offsets",
            "unit": "millisecond",
            "corrections": [
                {
                    "segment_id": segment["id"],
                    "camera_id": camera["id"],
                    "correction_ms": (
                        int(
                            local_corrections.get(
                                (str(camera["id"]), str(segment["id"])), 0
                            )
                        )
                        if local_measurable_by_key.get(
                            (str(camera["id"]), str(segment["id"])), False
                        )
                        else None
                    ),
                }
                for segment in dataset.segments
                for camera in dataset.cameras
            ],
        },
        "corrected_timebase": corrected_timebase,
        "recheck_measurements": local_recheck,
        "sync_result": local_tables,
        "timeline_exchange": timeline,
        "summary": {
            "unit": "millisecond",
            "incremental": True,
            "affected_segment_count": len(affected["segments"]),
            "reused_segment_count": len(affected["reuse_segments"]),
            "affected_pair_count": len(affected_pairs),
            "timebase_max_truth_error_ms": mapping_truth_error(mapping)["max_error_ms"],
            "timebase_within_1ms": mapping_truth_error(mapping)["within_1ms"],
            "measurable_count": local_tables["summary"]["measurable_count"],
            "unmeasurable_count": local_tables["summary"]["unmeasurable_count"],
            "within_tolerance_count": local_tables["summary"]["within_tolerance_count"],
            "over_tolerance_count": local_tables["summary"]["over_tolerance_count"],
            "tolerance_ms": clean_number(tolerance_ms),
        },
        "incremental": {
            "affected": affected,
            "revisions": {
                source: {
                    "old_start_ms": clean_number(baseline_starts[source]),
                    "new_start_ms": clean_number(value),
                    "delta_ms": clean_number(value - baseline_starts[source]),
                }
                for source, value in revisions.items()
            },
        },
    }
    return {
        "starts": new_starts,
        "tolerance_ms": tolerance_ms,
        "result": result,
        "affected": affected,
    }


def _mapping_segment_values(
    mapping: dict[str, Any], camera_id: str, segment_id: str
) -> dict[str, Any]:
    segment = next(
        row for row in mapping["segments"] if str(row["segment_id"]) == segment_id
    )
    camera = next(
        row
        for row in segment["camera_timebase"]
        if str(row["camera_id"]) == camera_id
    )
    return {
        "mapped_start_ms": camera.get("mapped_start_ms"),
        "mapped_end_ms": camera.get("mapped_end_ms"),
        "frame_start": camera.get("frame_start"),
        "frame_end": camera.get("frame_end"),
    }


def _sync_row(
    result: dict[str, Any], camera_id: str, segment_id: str
) -> dict[str, Any]:
    return next(
        row
        for row in result["sync_result"]["segment_camera_results"]
        if str(row["camera_id"]) == camera_id
        and str(row["segment_id"]) == segment_id
    )


def compare_local_to_full(
    dataset: Dataset,
    local_result: dict[str, Any],
    full_result: dict[str, Any],
    affected_pairs: Iterable[tuple[str, str]],
) -> dict[str, Any]:
    affected = {
        (str(camera_id), str(segment_id))
        for camera_id, segment_id in affected_pairs
    }
    rows: list[dict[str, Any]] = []
    for segment in dataset.segments:
        segment_id = str(segment["id"])
        for camera in dataset.cameras:
            camera_id = str(camera["id"])
            is_affected = (camera_id, segment_id) in affected
            local_mapping = _mapping_segment_values(
                local_result["timebase_mapping"], camera_id, segment_id
            )
            full_mapping = _mapping_segment_values(
                full_result["timebase_mapping"], camera_id, segment_id
            )
            local_sync = _sync_row(local_result, camera_id, segment_id)
            full_sync = _sync_row(full_result, camera_id, segment_id)
            field_pairs = [
                ("mapped_start_ms", local_mapping["mapped_start_ms"], full_mapping["mapped_start_ms"]),
                ("mapped_end_ms", local_mapping["mapped_end_ms"], full_mapping["mapped_end_ms"]),
                ("frame_start", local_mapping["frame_start"], full_mapping["frame_start"]),
                ("frame_end", local_mapping["frame_end"], full_mapping["frame_end"]),
                ("initial_bias_ms", local_sync.get("initial_bias_ms"), full_sync.get("initial_bias_ms")),
                ("correction_ms", local_sync.get("correction_ms"), full_sync.get("correction_ms")),
                ("recheck_error_ms", local_sync.get("recheck_error_ms"), full_sync.get("recheck_error_ms")),
                ("recheck_bias_ms", local_sync.get("recheck_bias_ms"), full_sync.get("recheck_bias_ms")),
                ("recheck_direction", local_sync.get("recheck_direction"), full_sync.get("recheck_direction")),
                (
                    "recheck_anchor_dispersion_ms",
                    local_sync.get("recheck_anchor_dispersion_ms"),
                    full_sync.get("recheck_anchor_dispersion_ms"),
                ),
                ("tolerance_ms", local_sync.get("tolerance_ms"), full_sync.get("tolerance_ms")),
                ("within_tolerance", local_sync.get("within_tolerance"), full_sync.get("within_tolerance")),
                ("over_tolerance", local_sync.get("over_tolerance"), full_sync.get("over_tolerance")),
                ("cause", local_sync.get("cause"), full_sync.get("cause")),
            ]
            fields = [
                {
                    "field": name,
                    "local": local_value,
                    "full": full_value,
                    "equal": _values_equal(local_value, full_value),
                }
                for name, local_value, full_value in field_pairs
            ]
            consistent = all(field["equal"] for field in fields)
            rows.append(
                {
                    "segment_id": segment_id,
                    "camera_id": camera_id,
                    "affected": is_affected,
                    "consistent": consistent,
                    "fields": fields,
                }
            )
    all_consistent = all(row["consistent"] for row in rows)
    field_names = sorted(
        {field["field"] for row in rows for field in row["fields"]}
    )
    field_summary = {
        name: {
            "consistent": all(
                next(field for field in row["fields"] if field["field"] == name)["equal"]
                for row in rows
            )
        }
        for name in field_names
    }
    return {
        "schema": "local_vs_full_comparison",
        "unit": "millisecond",
        "affected_pair_count": len(affected),
        "compared_pair_count": len(rows),
        "all_consistent": all_consistent,
        "field_summary": field_summary,
        "rows": rows,
        "conclusion": (
            "局部重算与全量重算逐片段逐机位逐字段一致"
            if all_consistent
            else "存在字段不一致，需检查快照或输入修订"
        ),
    }


def _values_equal(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left == right
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) <= 1e-9
    return left == right


def write_incremental_files(
    local_output: dict[str, Any],
    comparison: dict[str, Any],
    history_assessment: dict[str, Any],
    out_dir: str | Path,
) -> dict[str, str]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    result = local_output["result"]
    written = write_result_files(result, out)
    incremental = {
        "schema": "incremental_recompute",
        "unit": "millisecond",
        "history": history_assessment,
        "revisions": result["incremental"]["revisions"],
        "affected": result["incremental"]["affected"],
        "local_summary": result["summary"],
    }
    write_json(out / "local_recompute.json", incremental)
    written["local_recompute"] = str(out / "local_recompute.json")
    write_json(out / "local_full_comparison.json", comparison)
    written["local_full_comparison"] = str(
        out / "local_full_comparison.json"
    )
    return written


def load_data_for_output(data_dir: str | Path) -> Dataset:
    from .dataset import load_dataset

    return load_dataset(data_dir)


def result_from_json(path: str | Path) -> dict[str, Any]:
    return read_json(path)

