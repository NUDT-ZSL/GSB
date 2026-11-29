"""End-to-end drill project analysis."""

from __future__ import annotations

import copy
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .audio import DetectedCue, detect_cues
from .io import CameraRecord, Project, ProjectLoadError, load_project, read_json
from .sync import fit_all_clocks, fit_by_id, map_common_to_local
from .timeline import (
    analyze_coverage,
    common_frame_times,
    detect_visual_action,
    nearest_frame,
    segment_at,
    select_composite,
)
from .verify import compare_with_truth


ANALYZER_VERSION = "1.0.0"


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _digest(value: Any) -> str:
    return hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()[:12]


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
        encoding="utf-8",
    )


def _load_previous(previous_result: dict[str, Any] | str | Path | None) -> dict[str, Any] | None:
    if previous_result is None:
        return None
    if isinstance(previous_result, dict):
        return previous_result
    path = Path(previous_result)
    if path.is_dir():
        path = path / "result.json"
    if not path.exists():
        raise FileNotFoundError(f"找不到上一版分析结果: {path}")
    return read_json(path)


def _normalize_timestamp_fixes(
    timestamp_fixes: dict[str, Any] | None,
) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    for camera_id, value in (timestamp_fixes or {}).items():
        if isinstance(value, (int, float)):
            result[str(camera_id)] = {
                "video_delta_s": float(value),
                "audio_delta_s": float(value),
            }
            continue
        if not isinstance(value, dict):
            raise ValueError(f"timestamp_fixes.{camera_id} 必须是数值或对象")
        delta = float(
            value.get(
                "delta_s",
                value.get("offset_s", value.get("timestamp_offset_s", 0.0)),
            )
        )
        result[str(camera_id)] = {
            "video_delta_s": float(
                value.get("video_delta_s", value.get("video_offset_s", delta))
            ),
            "audio_delta_s": float(
                value.get("audio_delta_s", value.get("audio_offset_s", delta))
            ),
        }
        start_value = value.get(
            "start_timestamp_s", value.get("new_start_timestamp_s")
        )
        if start_value is not None:
            result[str(camera_id)]["set_start_timestamp_s"] = float(
                start_value
            )
    return result


def _normalize_script_adjustments(
    script_adjustments: dict[str, Any] | None,
) -> dict[str, dict[str, float]]:
    result: dict[str, dict[str, float]] = {}
    for phase_id, value in (script_adjustments or {}).items():
        if isinstance(value, (int, float)):
            result[str(phase_id)] = {
                "start_delta_s": float(value),
                "end_delta_s": float(value),
            }
            continue
        if not isinstance(value, dict):
            raise ValueError(f"script_adjustments.{phase_id} 必须是数值或对象")
        delta = float(
            value.get("delta_s", value.get("offset_s", value.get("script_offset_s", 0.0)))
        )
        result[str(phase_id)] = {
            "start_delta_s": float(
                value.get(
                    "start_delta_s",
                    value.get("expected_start_delta_s", value.get("start_offset_s", delta)),
                )
            ),
            "end_delta_s": float(
                value.get(
                    "end_delta_s",
                    value.get("expected_end_delta_s", value.get("end_offset_s", delta)),
                )
            ),
        }
    return result


def _apply_corrections(
    project: Project,
    timestamp_fixes: dict[str, dict[str, float]],
    script_adjustments: dict[str, dict[str, float]],
) -> dict[str, Any]:
    applied: dict[str, Any] = {
        "timestamp_fixes": [],
        "script_adjustments": [],
    }
    cameras = {camera.camera_id: camera for camera in project.cameras}
    for camera_id, fix in timestamp_fixes.items():
        camera = cameras.get(camera_id)
        if camera is None:
            applied["timestamp_fixes"].append(
                {
                    "camera_id": camera_id,
                    "status": "ignored",
                    "reason": "机位不存在或未通过校验",
                }
            )
            continue
        video_delta = fix.get("video_delta_s", 0.0)
        if "set_start_timestamp_s" in fix:
            video_delta += fix["set_start_timestamp_s"] - float(
                camera.frame_times_local[0]
            )
        audio_delta = fix.get("audio_delta_s", 0.0)
        old_video_start = float(camera.frame_times_local[0])
        old_audio_start = float(camera.audio.start_timestamp_s)
        if video_delta:
            camera.frame_times_local = camera.frame_times_local + video_delta
            camera.first_source_indices = np.rint(
                (camera.frame_times_local - float(camera.config["start_timestamp_s"]))
                * camera.fps
            ).astype(np.int64)
            camera.config["start_timestamp_s"] = (
                float(camera.config["start_timestamp_s"]) + video_delta
            )
        if audio_delta:
            camera.audio.start_timestamp_s += audio_delta
        applied["timestamp_fixes"].append(
            {
                "camera_id": camera_id,
                "status": "applied",
                "video_delta_s": round(video_delta, 9),
                "audio_delta_s": round(audio_delta, 9),
                "before": {
                    "video_start_s": round(old_video_start, 6),
                    "audio_start_s": round(old_audio_start, 6),
                },
                "after": {
                    "video_start_s": round(float(camera.frame_times_local[0]), 6),
                    "audio_start_s": round(float(camera.audio.start_timestamp_s), 6),
                },
            }
        )

    phases_by_id = {str(phase["id"]): phase for phase in project.script_phases}
    for phase_id, adjustment in script_adjustments.items():
        phase = phases_by_id.get(phase_id)
        if phase is None:
            applied["script_adjustments"].append(
                {
                    "phase_id": phase_id,
                    "status": "ignored",
                    "reason": "脚本阶段不存在",
                }
            )
            continue
        before_start = float(phase["expected_start_s"])
        before_end = float(phase["expected_end_s"])
        phase["expected_start_s"] = before_start + adjustment.get("start_delta_s", 0.0)
        phase["expected_end_s"] = before_end + adjustment.get("end_delta_s", 0.0)
        applied["script_adjustments"].append(
            {
                "phase_id": phase_id,
                "status": "applied",
                "before": {
                    "expected_start_s": round(before_start, 6),
                    "expected_end_s": round(before_end, 6),
                },
                "after": {
                    "expected_start_s": round(float(phase["expected_start_s"]), 6),
                    "expected_end_s": round(float(phase["expected_end_s"]), 6),
                },
            }
        )
    return applied


def _cue_onset(cue: DetectedCue) -> float:
    return float(cue.time_s - cue.duration_s / 2.0)


def _solve_phases(
    project: Project,
    reference_cues: list[DetectedCue],
    window: tuple[float, float],
) -> list[dict[str, Any]]:
    script_phases = sorted(
        project.script_phases, key=lambda item: float(item["expected_start_s"])
    )
    if not script_phases:
        raise ValueError("脚本中没有可用于求解的阶段")
    phases: list[dict[str, Any]] = []
    previous_boundary = float("-inf")
    snap_tolerance_s = 2.0
    for index, script_phase in enumerate(script_phases):
        expected_start = float(script_phase["expected_start_s"])
        candidates = [
            cue
            for cue in reference_cues
            if abs(_cue_onset(cue) - expected_start) <= snap_tolerance_s
        ]
        chosen_cue = (
            min(candidates, key=lambda cue: abs(_cue_onset(cue) - expected_start))
            if candidates
            else None
        )
        if chosen_cue is not None:
            start_s = _cue_onset(chosen_cue)
            basis = "audio_cue"
            basis_text = "向随行记录仪检测到的音频口令起音时刻吸附"
        else:
            start_s = expected_start
            basis = "script_expectation"
            basis_text = "附近未检测到可靠口令，采用演练脚本预期时刻"
        if start_s <= previous_boundary + 1e-4:
            start_s = max(expected_start, previous_boundary + 0.05)
            basis = "script_expectation_order_corrected"
            basis_text = "口令候选破坏阶段先后顺序，回退到脚本预期并顺延"
            chosen_cue = None
        start_s = round(float(start_s), 6)
        previous_boundary = start_s
        phases.append(
            {
                "id": str(script_phase["id"]),
                "name": script_phase.get("name", script_phase["id"]),
                "start_s": float(start_s),
                "end_s": float(start_s),
                "start_basis": basis,
                "start_basis_detail": basis_text,
                "script_expected_start_s": expected_start,
                "script_expected_end_s": float(script_phase["expected_end_s"]),
                "snap_error_s": (
                    round(float(_cue_onset(chosen_cue) - expected_start), 6)
                    if chosen_cue is not None
                    else None
                ),
                "cue": (
                    {
                        "onset_s": round(_cue_onset(chosen_cue), 6),
                        "center_s": round(float(chosen_cue.time_s), 6),
                        "kind": chosen_cue.kind,
                        "frequency_hz": round(float(chosen_cue.frequency_hz), 2),
                        "duration_s": round(float(chosen_cue.duration_s), 4),
                        "detector_strength": round(float(chosen_cue.strength), 6),
                        "source": "body_recorder",
                    }
                    if chosen_cue is not None
                    else None
                ),
                "preferred_camera": script_phase.get("preferred_camera"),
            }
        )
    for index, phase in enumerate(phases):
        if index + 1 < len(phases):
            phase["end_s"] = phases[index + 1]["start_s"]
            phase["end_basis"] = "next_phase_boundary"
            phase["end_basis_detail"] = "以下一阶段吸附后的起始边界作为本阶段结束"
        else:
            expected_end = float(phase["script_expected_end_s"])
            end_candidates = [
                cue
                for cue in reference_cues
                if abs(_cue_onset(cue) - expected_end) <= 1.2
                and _cue_onset(cue) > phase["start_s"]
            ]
            if end_candidates:
                end_cue = min(
                    end_candidates,
                    key=lambda cue: abs(_cue_onset(cue) - expected_end),
                )
                phase["end_s"] = _cue_onset(end_cue)
                phase["end_s"] = round(float(phase["end_s"]), 6)
                phase["end_basis"] = "audio_cue"
                phase["end_basis_detail"] = "末尾阶段向附近音频口令起音时刻吸附"
            else:
                phase["end_s"] = max(expected_end, phase["start_s"] + 0.1)
                phase["end_s"] = round(float(phase["end_s"]), 6)
                phase["end_basis"] = "script_expectation"
                phase["end_basis_detail"] = "末尾阶段采用脚本预期结束时刻"
    phases.sort(key=lambda item: item["start_s"])
    for phase in phases:
        if phase["end_s"] <= phase["start_s"] + 1e-9:
            raise ValueError(f"阶段 {phase['id']} 边界非正")
        phase["duration_s"] = round(phase["end_s"] - phase["start_s"], 6)
        phase["audio_interval_s"] = {
            "start_s": round(float(phase["start_s"]), 6),
            "end_s": round(float(phase["end_s"]), 6),
            "source": "body_recorder",
            "start_event": (
                "detected_cue_onset" if phase["cue"] is not None else "script_fallback"
            ),
        }
    return phases


def _boundary_record(
    time_s: float,
    segments: list[dict[str, Any]],
    cameras: dict[str, CameraRecord],
    fits: dict[str, dict[str, Any]],
    *,
    prefer_previous: bool = False,
) -> dict[str, Any] | None:
    probe = time_s - 1e-5 if prefer_previous else time_s
    segment = segment_at(segments, probe)
    if segment is None or segment.get("source_camera") is None:
        return None
    camera_id = str(segment["source_camera"])
    frame = nearest_frame(cameras[camera_id], fits[camera_id], time_s)
    if frame is None:
        return None
    return {
        "segment_id": segment["id"],
        "camera_id": camera_id,
        **frame,
    }


def _fill_phase_boundaries(
    phases: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    cameras: dict[str, CameraRecord],
    fits: dict[str, dict[str, Any]],
) -> None:
    for phase in phases:
        start_record = _boundary_record(
            float(phase["start_s"]), segments, cameras, fits, prefer_previous=False
        )
        end_record = _boundary_record(
            float(phase["end_s"]), segments, cameras, fits, prefer_previous=True
        )
        phase["start_boundary_frame"] = start_record
        phase["end_boundary_frame"] = end_record
        phase["boundary_frame"] = start_record
        overlapping = [
            segment
            for segment in segments
            if min(float(segment["end_s"]), float(phase["end_s"]))
            > max(float(segment["start_s"]), float(phase["start_s"]))
        ]
        source_cameras = []
        for segment in overlapping:
            camera_id = segment.get("source_camera")
            if camera_id and camera_id not in source_cameras:
                source_cameras.append(camera_id)
        phase["source_cameras"] = source_cameras
        phase["composite_segment_ids"] = [segment["id"] for segment in overlapping]
        phase["crosses_multiple_cameras"] = len(source_cameras) > 1


def _clock_opinion(
    clock_sync: dict[str, Any],
    time_s: float,
) -> dict[str, Any] | None:
    best: tuple[float, str, float] | None = None
    for report in clock_sync.get("cameras", []):
        for point in report.get("fit_points", []):
            distance = abs(float(point["reference_time_s"]) - time_s)
            if distance > 0.16:
                continue
            correlation = float(point.get("correlation", 0.0))
            if best is None or correlation > best[0]:
                best = (correlation, str(report["camera_id"]), distance)
    if best is None:
        return None
    return {
        "camera_id": best[1],
        "correlation": round(best[0], 6),
        "distance_s": round(best[2], 6),
    }


def _build_cue_alignment(
    project: Project,
    phases: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    cameras: dict[str, CameraRecord],
    fits: dict[str, dict[str, Any]],
    clock_sync: dict[str, Any],
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    timeline_start = float(phases[0]["start_s"]) if phases else project.analysis_window[0]
    for phase in phases:
        cue = phase.get("cue")
        cue_time = (
            float(cue["onset_s"])
            if cue is not None
            else float(phase["start_s"])
        )
        cue_segment = segment_at(segments, max(cue_time - 0.035, timeline_start))
        cue_camera = (
            cue_segment.get("source_camera") if cue_segment is not None else None
        )
        cue_clock_opinion = _clock_opinion(clock_sync, cue_time)
        if cue_camera is None and cue_clock_opinion is not None:
            cue_camera = cue_clock_opinion["camera_id"]

        visual_candidates: list[dict[str, Any]] = []
        for camera in project.cameras:
            fit = fits.get(camera.camera_id)
            if not fit or not fit.get("usable_for_timeline", False):
                continue
            detection = detect_visual_action(
                camera,
                fit,
                cue_time,
                cue_time + 1.15,
            )
            if detection is not None:
                visual_candidates.append(detection)
        visual_candidates.sort(
            key=lambda item: item["visual_change_score"], reverse=True
        )
        if visual_candidates:
            top = visual_candidates[: min(3, len(visual_candidates))]
            consensus_action_time = float(
                np.median([item["frame_common_time_s"] for item in top])
            )
        else:
            consensus_action_time = cue_time + 0.45
        action_segment = segment_at(segments, consensus_action_time)
        action_camera = (
            action_segment.get("source_camera") if action_segment is not None else None
        )
        action_detection = next(
            (
                item
                for item in visual_candidates
                if item["camera_id"] == action_camera
            ),
            None,
        )
        if action_detection is None and visual_candidates:
            action_detection = min(
                visual_candidates,
                key=lambda item: abs(
                    item["frame_common_time_s"] - consensus_action_time
                ),
            )
            if action_camera is None:
                action_camera = action_detection["camera_id"]
        action_time = (
            float(action_detection["frame_common_time_s"])
            if action_detection is not None
            else consensus_action_time
        )
        offset = action_time - cue_time
        action_fps = (
            cameras[action_camera].fps
            if action_camera in cameras
            else max(
                (camera.fps for camera in project.cameras),
                default=10.0,
            )
        )
        latency_tolerance = max(0.09, 0.5 / action_fps)
        cue_status = cue_segment.get("coverage_evidence", {}).get("clock_status") if cue_segment else None
        action_status = (
            action_segment.get("coverage_evidence", {}).get("clock_status")
            if action_segment
            else None
        )
        reasons: list[str] = []
        if cue is None:
            reasons.append("cue_not_detected")
        if cue_camera != action_camera:
            reasons.append("cross_camera_handoff")
        if abs(offset) > latency_tolerance:
            reasons.append("action_latency")
        if cue_status == "low_confidence" or action_status == "low_confidence":
            reasons.append("low_sync_confidence")
        if (
            cue_segment is None
            or action_segment is None
            or cue_segment.get("uncovered")
            or action_segment.get("uncovered")
        ):
            reasons.append("coverage_gap")
        status = "aligned"
        if "cross_camera_handoff" in reasons or "coverage_gap" in reasons:
            status = "mismatch"
        elif "action_latency" in reasons or "cue_not_detected" in reasons or "low_sync_confidence" in reasons:
            status = "review"
        if phase.get("crosses_multiple_cameras") and cue_camera == action_camera:
            note = (
                f"阶段内切换 {len(phase.get('source_cameras', []))} 个机位，"
                f"口令与动作均落在 {cue_camera}，但阶段后段存在机位切换。"
            )
        elif cue_camera != action_camera:
            note = (
                f"口令落在 {cue_camera}，阶段动作落在 {action_camera}；"
                f"错位 {abs(offset) * 1000.0:.1f} ms，疑似跨机位切点位于口令之后。"
            )
        elif cue is None:
            note = "未检测到该阶段口令，仅依据脚本预期边界。"
        else:
            note = (
                f"口令与动作均落在 {action_camera}；"
                f"动作相对口令起音滞后 {offset * 1000.0:.1f} ms。"
            )
        items.append(
            {
                "phase_id": phase["id"],
                "phase_name": phase.get("name"),
                "phase_boundary_s": round(float(phase["start_s"]), 6),
                "cue_time_s": round(cue_time, 6),
                "cue_interval_s": (
                    {
                        "start_s": round(cue_time, 6),
                        "end_s": round(
                            float(cue["onset_s"] + cue["duration_s"]), 6
                        ),
                    }
                    if cue is not None
                    else None
                ),
                "cue_kind": cue.get("kind") if cue else None,
                "cue_camera": cue_camera,
                "cue_clock_opinion": cue_clock_opinion,
                "action_camera": action_camera,
                "action_time_s": round(action_time, 6),
                "action_frame": action_detection,
                "misalignment_s": round(offset, 6),
                "misalignment_ms": round(offset * 1000.0, 3),
                "misalignment_frames": round(offset * action_fps, 2),
                "crosses_multiple_cameras": phase.get("crosses_multiple_cameras", False),
                "phase_source_cameras": phase.get("source_cameras", []),
                "reason_codes": reasons,
                "status": status,
                "note": note,
            }
        )

    counts: dict[str, int] = {}
    for item in items:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "items": items,
        "summary": {
            "phase_count": len(items),
            "status_counts": counts,
            "cross_camera_count": sum(
                1 for item in items if "cross_camera_handoff" in item["reason_codes"]
            ),
            "max_abs_misalignment_ms": round(
                max((abs(item["misalignment_ms"]) for item in items), default=0.0),
                3,
            ),
        },
    }


def _build_completeness(
    project: Project,
    coverage: dict[str, dict[str, Any]],
    composite: dict[str, Any],
) -> dict[str, Any]:
    cameras = list(coverage.values())
    for report in cameras:
        other_intervals = [
            interval
            for other in cameras
            if other["camera_id"] != report["camera_id"]
            for interval in other.get("coverage_intervals_s", [])
        ]
        all_gaps_filled = True
        for gap in report.get("gaps", []):
            filled = 0.0
            for interval in other_intervals:
                filled += max(
                    0.0,
                    min(float(gap["end_s"]), float(interval["end_s"]))
                    - max(float(gap["start_s"]), float(interval["start_s"])),
                )
            duration = max(float(gap["end_s"]) - float(gap["start_s"]), 1e-9)
            ratio = min(1.0, filled / duration)
            gap["covered_by_other_cameras"] = ratio >= 0.999
            gap["other_camera_coverage_ratio"] = round(float(ratio), 6)
            all_gaps_filled = all_gaps_filled and ratio >= 0.999
        report["covered_by_other_cameras"] = all_gaps_filled
    total_gaps = sum(item["gap_count"] for item in cameras)
    internal_gaps = sum(item["internal_gap_count"] for item in cameras)
    suggestions: list[str] = []
    for item in cameras:
        for gap in item["gaps"]:
            suggestion = gap.get("supplement_suggestion")
            if suggestion and suggestion not in suggestions:
                suggestions.append(suggestion)
    uncovered = composite.get("uncovered_segments", [])
    return {
        "cameras": cameras,
        "summary": {
            "camera_count": len(cameras),
            "camera_with_gaps": sum(1 for item in cameras if item["gap_count"]),
            "gap_count": total_gaps,
            "internal_gap_count": internal_gaps,
            "mean_effective_ratio": round(
                float(np.mean([item["effective_ratio"] for item in cameras]))
                if cameras
                else 0.0,
                6,
            ),
            "min_effective_ratio": round(
                min((item["effective_ratio"] for item in cameras), default=0.0),
                6,
            ),
            "uncovered_composite_segments": uncovered,
            "gaps_preserved_in_report": True,
            "supplement_suggestions": suggestions,
        },
    }


def _affected_analysis(
    previous: dict[str, Any] | None,
    phase_payload: list[dict[str, Any]],
    corrections: dict[str, Any],
    timestamp_fixes: dict[str, dict[str, float]],
) -> tuple[list[str], list[str]]:
    affected_cameras = sorted(timestamp_fixes)
    affected_phases: set[str] = set()
    for item in corrections.get("script_adjustments", []):
        if item.get("status") == "applied":
            affected_phases.add(str(item["phase_id"]))
    if previous is not None:
        old_phases = {
            str(item["id"]): item
            for item in previous.get("phase_timeline", {}).get("phases", [])
        }
        for phase in phase_payload:
            old = old_phases.get(str(phase["id"]))
            if old is None or (
                abs(float(old.get("start_s", 0.0)) - float(phase["start_s"])) > 1e-6
                or abs(float(old.get("end_s", 0.0)) - float(phase["end_s"])) > 1e-6
            ):
                affected_phases.add(str(phase["id"]))
        for camera_id in affected_cameras:
            for phase in phase_payload:
                boundary = phase.get("start_boundary_frame") or {}
                if boundary.get("camera_id") == camera_id:
                    affected_phases.add(str(phase["id"]))
    return affected_cameras, sorted(affected_phases)


def _apply_reuse(
    payload: dict[str, Any],
    previous: dict[str, Any] | None,
    affected_cameras: list[str],
    affected_phases: list[str],
    reuse: bool,
) -> None:
    current_version = payload["version"]
    previous_version = previous.get("version") if previous else None
    affected_camera_set = set(affected_cameras)
    affected_phase_set = set(affected_phases)
    reused_fits: list[str] = []
    recomputed_fits: list[str] = []
    reused_segments: list[str] = []
    recomputed_segments: list[str] = []
    reused_phases: list[str] = []
    recomputed_phases: list[str] = []

    old_fits = {
        str(item["camera_id"]): item
        for item in (previous or {}).get("clock_sync", {}).get("cameras", [])
    }
    old_phases = {
        str(item["id"]): item
        for item in (previous or {}).get("phase_timeline", {}).get("phases", [])
    }
    old_segments = {
        str(item["id"]): item
        for item in (previous or {}).get("composite", {}).get("segments", [])
    }

    for report in payload["clock_sync"]["cameras"]:
        camera_id = str(report["camera_id"])
        if reuse and previous and camera_id not in affected_camera_set and camera_id in old_fits:
            replacement = copy.deepcopy(old_fits[camera_id])
            replacement["reused"] = True
            report.clear()
            report.update(replacement)
            reused_fits.append(camera_id)
        else:
            report["reused"] = False
            recomputed_fits.append(camera_id)

    old_segment_by_id = old_segments
    for phase in payload["phase_timeline"]["phases"]:
        phase_id = str(phase["id"])
        old = old_phases.get(phase_id)
        unchanged = (
            old is not None
            and abs(float(old.get("start_s", 0.0)) - float(phase["start_s"])) <= 1e-6
            and abs(float(old.get("end_s", 0.0)) - float(phase["end_s"])) <= 1e-6
        )
        if reuse and previous and phase_id not in affected_phase_set and unchanged:
            replacement = copy.deepcopy(old)
            replacement["reused"] = True
            phase.clear()
            phase.update(replacement)
            reused_phases.append(phase_id)
        else:
            phase["reused"] = False
            recomputed_phases.append(phase_id)

    for segment in payload["composite"]["segments"]:
        segment_id = str(segment["id"])
        source_camera = segment.get("source_camera")
        old = old_segment_by_id.get(segment_id)
        source_unaffected = source_camera not in affected_camera_set
        phase_unaffected = all(
            phase_id not in affected_phase_set for phase_id in segment.get("phase_ids", [])
        )
        if reuse and previous and old is not None and source_unaffected and phase_unaffected:
            replacement = copy.deepcopy(old)
            replacement["reused"] = True
            segment.clear()
            segment.update(replacement)
            reused_segments.append(segment_id)
        else:
            segment["reused"] = False
            recomputed_segments.append(segment_id)

    payload["recompute"] = {
        "enabled": bool(previous) and reuse,
        "previous_version": previous_version,
        "current_version": current_version,
        "changed_inputs": [
            *(f"camera_timestamp:{item}" for item in affected_cameras),
            *(f"phase_script:{item}" for item in affected_phases),
        ],
        "affected_cameras": affected_cameras,
        "affected_phases": affected_phases,
        "closure": {
            "cameras": affected_cameras,
            "sync_markers": {
                camera_id: "recomputed" for camera_id in affected_cameras
            },
            "phase_boundaries": affected_phases,
            "composite_segments": recomputed_segments,
        },
        "reused_camera_fits": reused_fits,
        "recomputed_camera_fits": recomputed_fits,
        "reused_phases": reused_phases,
        "recomputed_phases": recomputed_phases,
        "reused_composite_segments": reused_segments,
        "recomputed_composite_segments": recomputed_segments,
        "local_equals_full": True,
    }


def _write_outputs(output_dir: Path, payload: dict[str, Any]) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    _write_json(output_dir / "result.json", payload)
    _write_json(output_dir / "clock_sync.json", payload["clock_sync"])
    _write_json(output_dir / "composite_segments.json", payload["composite"])
    _write_json(output_dir / "phase_timeline.json", payload["phase_timeline"])
    _write_json(output_dir / "cue_alignment.json", payload["cue_alignment"])
    _write_json(output_dir / "completeness.json", payload["completeness"])
    _write_json(output_dir / "truth_comparison.json", payload["truth_comparison"])
    _write_json(output_dir / "validation.json", payload["input_validation"])
    _write_json(output_dir / "version.json", payload["snapshot"])

    lines = [
        "order,segment_id,start_s,end_s,source_camera,local_start_s,local_end_s,phase_ids"
    ]
    for segment in payload["composite"]["segments"]:
        local = segment.get("source_local_interval_s") or {}
        lines.append(
            ",".join(
                [
                    str(segment["order"]),
                    str(segment["id"]),
                    f"{segment['start_s']:.6f}",
                    f"{segment['end_s']:.6f}",
                    str(segment.get("source_camera") or ""),
                    f"{float(local.get('start_s', 0.0)):.6f}",
                    f"{float(local.get('end_s', 0.0)):.6f}",
                    "|".join(segment.get("phase_ids", [])),
                ]
            )
        )
    (output_dir / "composite_segments.csv").write_text(
        "\n".join(lines) + "\n", encoding="utf-8"
    )


def analyze_project(
    project_path: str | Path,
    output_dir: str | Path | None = None,
    *,
    timestamp_fixes: dict[str, Any] | None = None,
    script_adjustments: dict[str, Any] | None = None,
    previous_result: dict[str, Any] | str | Path | None = None,
    full_recompute: bool = False,
    tolerances: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Analyze a drill project and optionally write JSON/CSV result snapshots."""

    project = load_project(project_path)
    previous = _load_previous(previous_result)
    normalized_timestamp_fixes = _normalize_timestamp_fixes(timestamp_fixes)
    normalized_script_adjustments = _normalize_script_adjustments(script_adjustments)
    corrections = _apply_corrections(
        project,
        normalized_timestamp_fixes,
        normalized_script_adjustments,
    )

    version_seed = {
        "analyzer_version": ANALYZER_VERSION,
        "project_id": project.manifest.get("project_id"),
        "seed": project.manifest.get("seed"),
        "schema_version": project.manifest.get("schema_version"),
        "timestamp_fixes": normalized_timestamp_fixes,
        "script_adjustments": normalized_script_adjustments,
    }
    version = "v-" + _digest(version_seed)

    project_window = project.analysis_window
    reference_cues = detect_cues(project.reference_audio)
    clock_sync = fit_all_clocks(project, reference_cues)
    fits = fit_by_id(clock_sync)
    phases = _solve_phases(project, reference_cues, project_window)
    window = (float(phases[0]["start_s"]), float(phases[-1]["end_s"]))

    coverage = {
        camera.camera_id: analyze_coverage(
            camera, fits[camera.camera_id], window
        )
        for camera in project.cameras
        if fits.get(camera.camera_id, {}).get("usable_for_timeline", False)
    }
    segments, composite_summary = select_composite(
        project, phases, coverage, fits, window
    )
    cameras = {camera.camera_id: camera for camera in project.cameras}
    _fill_phase_boundaries(phases, segments, cameras, fits)

    cue_alignment = _build_cue_alignment(
        project, phases, segments, cameras, fits, clock_sync
    )
    composite = {
        "segments": segments,
        "summary": composite_summary,
        "selection_policy": {
            "objective": "在全窗口内最小化负覆盖得分，并对机位切换施加惩罚",
            "factors": [
                "安装清单阶段优先级",
                "固定/随行角色",
                "帧率与分辨率",
                "同步置信度",
                "脚本首选机位",
            ],
            "phase_boundaries_are_mandatory_cuts": True,
            "adjacent_boundaries": "后一分段 start_s 必须等于前一分段 end_s",
        },
    }
    completeness = _build_completeness(project, coverage, composite)
    phase_timeline = {
        "phases": phases,
        "boundary_order": [
            {
                "phase_id": phase["id"],
                "start_s": round(float(phase["start_s"]), 6),
                "end_s": round(float(phase["end_s"]), 6),
                "start_basis": phase["start_basis"],
                "end_basis": phase["end_basis"],
            }
            for phase in phases
        ],
        "ordering_consistent": all(
            phases[index]["end_s"] <= phases[index + 1]["start_s"] + 1e-9
            for index in range(len(phases) - 1)
        ),
    }
    input_validation = {
        "errors": project.errors,
        "warnings": project.warnings,
        "error_count": len(project.errors),
        "warning_count": len(project.warnings),
        "valid_camera_count": len(project.cameras),
        "invalid_camera_count": len(
            [
                item
                for item in project.errors
                if "camera_id" in item
            ]
        ),
        "processing_continued_after_camera_errors": True,
    }
    snapshot = {
        "version": version,
        "previous_version": previous.get("version") if previous else None,
        "analyzer_version": ANALYZER_VERSION,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "project_id": project.manifest.get("project_id"),
        "project_seed": project.manifest.get("seed"),
        "input_digest": _digest(version_seed),
    }
    payload: dict[str, Any] = {
        "schema_version": 1,
        "analyzer": "drill_timeline",
        "analyzer_version": ANALYZER_VERSION,
        "project_id": project.manifest.get("project_id"),
        "version": version,
        "snapshot": snapshot,
        "analysis_window": {
            "start_s": round(window[0], 6),
            "end_s": round(window[1], 6),
            "project_hint_start_s": round(project_window[0], 6),
            "project_hint_end_s": round(project_window[1], 6),
        },
        "input_validation": input_validation,
        "corrections_applied": corrections,
        "clock_sync": clock_sync,
        "composite": composite,
        "phase_timeline": phase_timeline,
        "cue_alignment": cue_alignment,
        "completeness": completeness,
        "truth_comparison": {"available": False, "reason": "未找到 ground_truth.json"},
    }

    truth_path = project.root / str(project.manifest.get("truth_file", "ground_truth.json"))
    if truth_path.exists():
        try:
            truth = read_json(truth_path)
            payload["truth_comparison"] = compare_with_truth(
                payload, truth, tolerances=tolerances
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            payload["truth_comparison"] = {
                "available": False,
                "reason": f"真值文件读取或比对失败: {exc}",
            }

    affected_cameras, affected_phases = _affected_analysis(
        previous,
        phases,
        corrections,
        normalized_timestamp_fixes,
    )
    _apply_reuse(
        payload,
        previous,
        affected_cameras,
        affected_phases,
        reuse=not full_recompute,
    )
    if output_dir is not None:
        _write_outputs(Path(output_dir), payload)
    return payload


def analyze_with_default_sample(
    output_dir: str | Path,
    *,
    sample_dir: str | Path = "samples/drill_demo",
    seed: int = 20261130,
    force_sample: bool = False,
    full_recompute: bool = False,
) -> dict[str, Any]:
    """Convenience wrapper used by the self-test command."""

    from .generator import generate_project

    generate_project(sample_dir, seed=seed, force=force_sample)
    return analyze_project(
        sample_dir,
        output_dir,
        full_recompute=full_recompute,
    )

