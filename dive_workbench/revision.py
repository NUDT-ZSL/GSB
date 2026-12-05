"""Single-camera revision with affected-only incremental recomputation."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import numpy as np

from .analysis import analyze_sources
from .constants import CAMERAS, DURATION_S
from .pipeline import (
    _segment_pair_estimates,
    _materialize_segment,
    _render_and_record,
    _write_aligned_audio,
    build_project,
    load_project,
    save_project,
)
from .timebase import build_unified_frame_plans
from .utils import read_json, write_json


def _normalize_request(project: dict[str, Any], request: dict[str, Any]) -> dict[str, Any]:
    camera = request.get("camera")
    if camera not in CAMERAS:
        raise ValueError(f"Unknown camera {camera!r}")
    old = project["estimates"]["cameras"][camera]
    old_offset = float(old["offset_s"])
    old_rate = float(old["rate"])

    if "offset_s" in request:
        new_offset = float(request["offset_s"])
    elif "start_offset_s" in request:
        new_offset = float(request["start_offset_s"])
    elif "offset_delta_ms" in request:
        new_offset = old_offset + float(request["offset_delta_ms"]) / 1e3
    else:
        new_offset = old_offset + float(request.get("offset_delta_s", 0.0))

    if "rate" in request:
        new_rate = float(request["rate"])
    elif "clock_rate" in request:
        new_rate = float(request["clock_rate"])
    elif "drift_ppm" in request:
        new_rate = 1.0 + float(request["drift_ppm"]) * 1e-6
    else:
        new_rate = old_rate + float(request.get("drift_ppm_delta", 0.0)) * 1e-6

    if not np.isfinite(new_offset) or not np.isfinite(new_rate):
        raise ValueError("Revision produced a non-finite clock model")
    return {
        "camera": camera,
        "old_model": {
            "offset_s": old_offset,
            "rate": old_rate,
            "drift_ppm": (old_rate - 1.0) * 1e6,
        },
        "new_model": {
            "offset_s": new_offset,
            "rate": new_rate,
            "drift_ppm": (new_rate - 1.0) * 1e6,
        },
        "requested_delta": {
            "offset_ms": (new_offset - old_offset) * 1e3,
            "drift_ppm": (new_rate - old_rate) * 1e6,
        },
    }


def _affected_scope(
    project: dict[str, Any], camera: str
) -> tuple[list[str], dict[str, list[str]]]:
    reference = project["estimates"].get("reference_camera", "poolside")
    affected_pairs = [
        pair["pair_id"]
        for pair in project["estimates"]["pairs"]
        if camera in pair["cameras"]
    ]
    if camera == reference:
        affected_pairs = [pair["pair_id"] for pair in project["estimates"]["pairs"]]
    segment_reasons: dict[str, list[str]] = {}
    camera_pulses_global = []
    camera_document = project["estimates"]["cameras"][camera]
    for local_time in camera_document.get("detected_pulse_local_s", []):
        camera_pulses_global.append(
            camera_document["offset_s"] + camera_document["rate"] * local_time
        )
    for segment in project["segments"]:
        reasons = []
        used = set(segment["revision"]["uses_cameras"])
        if camera in used:
            if segment["source_camera"] == camera:
                reasons.append("annotation_boundary_source_uses_camera")
            if segment["main_camera"] == camera:
                reasons.append("main_view_uses_camera")
            if segment["pip_camera"] == camera:
                reasons.append("pip_view_uses_camera")
        boundary_hits = []
        for pulse_time in camera_pulses_global:
            if (
                abs(pulse_time - segment["unified"]["start_s"]) <= 0.15
                or abs(pulse_time - segment["unified"]["end_s"]) <= 0.15
            ):
                boundary_hits.append(pulse_time)
        if boundary_hits:
            reasons.append("clap_anchor_near_segment_boundary")
        if camera == reference:
            reasons.append("unified_timeline_reference_revised")
        if reasons:
            segment_reasons[segment["id"]] = reasons
    return affected_pairs, segment_reasons


def _deep_diff(
    left: Any,
    right: Any,
    *,
    path: str = "",
) -> tuple[list[dict[str, Any]], int]:
    mismatches: list[dict[str, Any]] = []
    checks = 0
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(set(left) | set(right)):
            child_path = f"{path}.{key}" if path else key
            if key not in left or key not in right:
                mismatches.append(
                    {
                        "field": child_path,
                        "left": left.get(key),
                        "right": right.get(key),
                        "kind": "missing_key",
                    }
                )
                checks += 1
                continue
            child_mismatches, child_checks = _deep_diff(
                left[key], right[key], path=child_path
            )
            mismatches.extend(child_mismatches)
            checks += child_checks
        return mismatches, checks
    if isinstance(left, list) and isinstance(right, list):
        if len(left) != len(right):
            return [
                {
                    "field": path,
                    "left_length": len(left),
                    "right_length": len(right),
                    "kind": "list_length",
                }
            ], 1
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            child_mismatches, child_checks = _deep_diff(
                left_item, right_item, path=f"{path}[{index}]"
            )
            mismatches.extend(child_mismatches)
            checks += child_checks
        return mismatches, checks
    checks = 1
    if left != right:
        mismatches.append(
            {
                "field": path,
                "left": left,
                "right": right,
                "kind": "value",
            }
        )
    return mismatches, checks


def revise_camera(
    project_path: Path,
    request: dict[str, Any],
    *,
    data_root: Path | None = None,
    verify_full_recompute: bool = True,
) -> dict[str, Any]:
    """Revise one camera clock and incrementally update affected segments."""

    project_path = Path(project_path).resolve()
    project = load_project(project_path)
    project_root = Path(project["_project_root"])
    if data_root is None:
        data_root = project_root.parent.parent / "data"
    data_root = Path(data_root).resolve()

    revision = _normalize_request(project, request)
    camera = revision["camera"]
    affected_pairs, segment_reasons = _affected_scope(project, camera)
    affected_segments = sorted(segment_reasons)
    reused_segments = sorted(
        segment["id"]
        for segment in project["segments"]
        if segment["id"] not in set(affected_segments)
    )

    existing_overrides = dict(project["estimates"].get("camera_overrides", {}))
    normalized_overrides = {
        name: {"offset_s": value["offset_s"], "rate": value["rate"]}
        for name, value in existing_overrides.items()
    }
    normalized_overrides[camera] = {
        "offset_s": revision["new_model"]["offset_s"],
        "rate": revision["new_model"]["rate"],
    }
    layout_overrides = {
        segment["id"]: segment["revision"]["layout_overrides"]
        for segment in project["segments"]
        if segment.get("revision", {}).get("layout_overrides")
    }
    sync_threshold_s = float(project["sync_threshold_ms"]) / 1e3

    temporary_full = project_root / ".full_recompute_reference"
    if temporary_full.exists():
        shutil.rmtree(temporary_full)
    comparison_mismatches: list[dict[str, Any]] = []
    field_checks = 0
    consistent = True
    try:
        full_project = build_project(
            seed=project["seed"],
            data_root=data_root,
            project_dir=temporary_full,
            camera_overrides=normalized_overrides,
            layout_overrides_by_segment=layout_overrides,
            render=False,
            sync_threshold_s=sync_threshold_s,
        )
        if verify_full_recompute:
            for segment in full_project["segments"]:
                if segment["id"] in set(affected_segments):
                    segment["render"] = _render_and_record(
                        temporary_full, full_project, segment
                    )

        manifest = read_json(data_root / "manifest.json")
        annotations = read_json(data_root / manifest["annotations_path"])
        analysis = analyze_sources(
            manifest, data_root, camera_overrides=normalized_overrides
        )
        frame_plans = build_unified_frame_plans(
            analysis.timecodes, analysis.document["cameras"], DURATION_S
        )
        aligned_audio, aligned_audio_document = _write_aligned_audio(
            project_root, analysis, DURATION_S
        )

        rebuilt_segments: dict[str, dict[str, Any]] = {}
        old_by_id = {segment["id"]: segment for segment in project["segments"]}
        updated_by_id = dict(old_by_id)
        previous_end_global: float | None = None
        for annotation in annotations["segments"]:
            segment_id = annotation["id"]
            if segment_id in set(affected_segments):
                segment_dir = project_root / "segments" / segment_id
                render_dir = project_root / "renders" / segment_id
                if segment_dir.exists():
                    shutil.rmtree(segment_dir)
                if render_dir.exists():
                    shutil.rmtree(render_dir)
                segment = _materialize_segment(
                    project_root=project_root,
                    data_root=data_root,
                    manifest=manifest,
                    analysis=analysis,
                    segment_annotation=annotation,
                    frame_plans=frame_plans["frames"],
                    aligned_audio=aligned_audio,
                    layout_overrides=layout_overrides.get(segment_id),
                    sync_threshold_s=sync_threshold_s,
                    snap_start_global_s=previous_end_global,
                )
                segment["render"] = _render_and_record(
                    project_root, project, segment
                )
                rebuilt_segments[segment_id] = segment
                updated_by_id[segment_id] = segment
            previous_end_global = updated_by_id[segment_id]["unified"]["end_s"]

        project["segments"] = [
            updated_by_id[segment["id"]] for segment in project["segments"]
        ]
        project["pair_segment_table"] = {
            segment["id"]: _segment_pair_estimates(
                analysis,
                segment["unified"]["start_s"],
                segment["unified"]["end_s"],
                set(CAMERAS),
            )
            for segment in project["segments"]
        }
        project["estimates"] = analysis.document
        project["aligned_audio"] = aligned_audio_document
        project["annotations"] = annotations
        project["source_manifest_sha256"] = full_project["source_manifest_sha256"]

        frame_plans_document = {
            "fps": frame_plans["fps"],
            "sample_rate": frame_plans["sample_rate"],
            "tick_duration_s": frame_plans["tick_duration_s"],
            "target_frame_count": frame_plans["target_frame_count"],
            "tolerance_s": frame_plans["tolerance_s"],
            "frames": frame_plans["frames"],
            "ordered_by_camera": frame_plans["ordered_by_camera"],
        }
        write_json(project_root / "timebase.json", frame_plans_document)

        full_by_id = {segment["id"]: segment for segment in full_project["segments"]}
        for segment_id in affected_segments:
            mismatches, checks = _deep_diff(
                rebuilt_segments[segment_id], full_by_id[segment_id]
            )
            field_checks += checks
            for mismatch in mismatches:
                comparison_mismatches.append(
                    {"segment_id": segment_id, **mismatch}
                )
        consistent = len(comparison_mismatches) == 0

        project["nonconforming"] = [
            {
                "segment_id": segment["id"],
                "reasons": segment["assessment"]["reasons"],
                "sync_error_ms": segment["sync"]["error_ms"],
                "subtitle_coverage_ratio_max": segment["assessment"][
                    "subtitle_coverage_ratio_max"
                ],
            }
            for segment in project["segments"]
            if not segment["assessment"]["passes"]
        ]
        revision_report = {
            "camera": camera,
            "old_model": revision["old_model"],
            "new_model": revision["new_model"],
            "requested_delta": revision["requested_delta"],
            "affected_pairs": affected_pairs,
            "affected_segments": affected_segments,
            "affected_segment_reasons": segment_reasons,
            "recomputed_segments": sorted(rebuilt_segments),
            "reused_segments": reused_segments,
            "full_reference_recomputed_segments": len(full_project["segments"]),
            "consistency": {
                "consistent": consistent,
                "field_checks": field_checks,
                "mismatch_count": len(comparison_mismatches),
                "mismatches": comparison_mismatches,
                "scope": "affected segments compared field-by-field with full recompute",
            },
            "algorithm": (
                "affected pairs contain the revised camera; affected segments use "
                "the camera for source boundaries, main/PiP views, or have a clap anchor "
                "within 150 ms of a segment boundary; reference revisions affect all"
            ),
        }
        project.setdefault("revision_history", []).append(revision_report)
        project["incremental_revision"] = revision_report
        save_project(project, project_path)
        return revision_report
    finally:
        if temporary_full.exists():
            shutil.rmtree(temporary_full)
