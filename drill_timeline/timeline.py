"""Coverage analysis, composite selection, and phase boundary helpers."""

from __future__ import annotations

import hashlib
import math
from typing import Any

import numpy as np

from .io import CameraRecord, Project
from .sync import map_common_to_local


def common_frame_times(camera: CameraRecord, fit: dict[str, Any]) -> np.ndarray:
    return (
        float(fit["intercept_s"])
        + float(fit["rate_ratio"]) * camera.frame_times_local
    )


def _clamp_window(
    start: float, end: float, window: tuple[float, float]
) -> tuple[float, float] | None:
    clipped_start = max(start, window[0])
    clipped_end = min(end, window[1])
    if clipped_end - clipped_start <= 1e-9:
        return None
    return clipped_start, clipped_end


def analyze_coverage(
    camera: CameraRecord,
    fit: dict[str, Any],
    window: tuple[float, float],
) -> dict[str, Any]:
    times = common_frame_times(camera, fit)
    differences = np.diff(times)
    normal = differences[differences <= 3.5 / camera.fps] if differences.size else differences
    frame_period = float(np.median(normal)) if normal.size else 1.0 / camera.fps
    gap_threshold = max(0.30, 2.55 * frame_period)

    intervals: list[dict[str, Any]] = []
    if times.size:
        interval_start_index = 0
        previous = float(times[0])
        for index in range(1, times.size):
            current = float(times[index])
            if current - previous > gap_threshold:
                clipped = _clamp_window(
                    float(times[interval_start_index]),
                    previous + frame_period,
                    window,
                )
                if clipped:
                    intervals.append(
                        {
                            "start_s": clipped[0],
                            "end_s": clipped[1],
                            "first_frame_index": interval_start_index,
                            "last_frame_index": index - 1,
                        }
                    )
                interval_start_index = index
            previous = current
        clipped = _clamp_window(
            float(times[interval_start_index]),
            previous + frame_period,
            window,
        )
        if clipped:
            intervals.append(
                {
                    "start_s": clipped[0],
                    "end_s": clipped[1],
                    "first_frame_index": interval_start_index,
                    "last_frame_index": times.size - 1,
                }
            )

    gaps: list[dict[str, Any]] = []
    if not intervals:
        gaps.append(
            {
                "start_s": window[0],
                "end_s": window[1],
                "duration_s": window[1] - window[0],
                "kind": "no_coverage",
                "supplement_suggestion": "该机位无有效画面，需补拍或仅使用同阶段相邻机位。",
            }
        )
    else:
        if intervals[0]["start_s"] - window[0] > max(0.08, frame_period):
            gaps.append(
                {
                    "start_s": window[0],
                    "end_s": intervals[0]["start_s"],
                    "duration_s": intervals[0]["start_s"] - window[0],
                    "kind": "start_delay",
                    "supplement_suggestion": "演练开始前至少 30 秒启动该机位，并补录集结点/楼梯口预置画面。",
                }
            )
        for left, right in zip(intervals, intervals[1:]):
            if right["start_s"] - left["end_s"] > max(0.08, frame_period):
                duration = right["start_s"] - left["end_s"]
                gaps.append(
                    {
                        "start_s": left["end_s"],
                        "end_s": right["start_s"],
                        "duration_s": duration,
                        "kind": "dropped_frames" if duration >= 2.2 * frame_period else "frame_drop",
                        "supplement_suggestion": "检查存储写入与供电；评讲时从同阶段备用机位补切该缺口。",
                    }
                )
        if window[1] - intervals[-1]["end_s"] > max(0.08, frame_period):
            gaps.append(
                {
                    "start_s": intervals[-1]["end_s"],
                    "end_s": window[1],
                    "duration_s": window[1] - intervals[-1]["end_s"],
                    "kind": "end_shortfall",
                    "supplement_suggestion": "延时停机并确认集结点清点完成后统一停止录制。",
                }
            )

    effective = sum(item["end_s"] - item["start_s"] for item in intervals)
    total = max(window[1] - window[0], 1e-9)
    internal_gap_count = sum(
        1 for item in gaps if item["kind"] in {"dropped_frames", "frame_drop"}
    )
    return {
        "camera_id": camera.camera_id,
        "role": camera.config.get("role", "unknown"),
        "zone": camera.config.get("zone", "unknown"),
        "clock_status": fit.get("status", "unknown"),
        "clock_low_confidence": bool(fit.get("low_confidence", False)),
        "window_s": {"start_s": round(window[0], 6), "end_s": round(window[1], 6)},
        "nominal_frame_period_s": round(frame_period, 6),
        "effective_duration_s": round(effective, 6),
        "effective_ratio": round(float(effective / total), 6),
        "coverage_intervals_s": [
            {
                "start_s": round(item["start_s"], 9),
                "end_s": round(item["end_s"], 9),
                "first_frame_index": int(item["first_frame_index"]),
                "last_frame_index": int(item["last_frame_index"]),
            }
            for item in intervals
        ],
        "gaps": [
            {
                **item,
                "start_s": round(float(item["start_s"]), 9),
                "end_s": round(float(item["end_s"]), 9),
                "duration_s": round(float(item["duration_s"]), 6),
            }
            for item in gaps
        ],
        "gap_count": len(gaps),
        "internal_gap_count": internal_gap_count,
        "notes": (
            "存在覆盖缺口；缺口已保留在完整度报告中，合成时间线不会用无源区间静默填充。"
            if gaps
            else "机位在分析窗口内连续覆盖。"
        ),
    }


def _phase_id_at(phases: list[dict[str, Any]], time_s: float) -> str:
    for phase in phases:
        if phase["start_s"] <= time_s < phase["end_s"]:
            return str(phase["id"])
    return str(phases[-1]["id"]) if phases else "unknown"


def _camera_score(
    project: Project,
    camera: CameraRecord,
    fit: dict[str, Any],
    phase_id: str,
    preferred_camera: str | None,
) -> float:
    installation = project.installations.get(camera.camera_id, {})
    priority_map = installation.get("phase_priority", {})
    priority = float(priority_map.get(phase_id, 50.0))
    role_bonus = 14.0 if camera.config.get("role") == "fixed" else 8.0
    fps_bonus = min(camera.fps, 20.0) * 0.4
    width = float(camera.config.get("width", camera.frames.shape[2]))
    height = float(camera.config.get("height", camera.frames.shape[1]))
    resolution_bonus = min(math.sqrt(width * height), 150.0) * 0.05
    confidence_bonus = 8.0 if not fit.get("low_confidence", False) else -15.0
    preferred_bonus = 28.0 if camera.camera_id == preferred_camera else 0.0
    return priority + role_bonus + fps_bonus + resolution_bonus + confidence_bonus + preferred_bonus


def _stable_segment_id(
    camera_id: str | None, start_s: float, end_s: float, phase_id: str
) -> str:
    source = camera_id or "gap"
    key = f"{source}|{phase_id}|{start_s:.4f}|{end_s:.4f}".encode("utf-8")
    return "seg-" + hashlib.sha1(key).hexdigest()[:10]


def _merge_runs(
    pieces: list[tuple[float, float, str, str | None]]
) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for start, end, phase_id, camera_id in pieces:
        if (
            merged
            and merged[-1]["camera_id"] == camera_id
            and merged[-1]["phase_ids"] == [phase_id]
            and abs(merged[-1]["end_s"] - start) <= 1e-8
        ):
            merged[-1]["end_s"] = end
            continue
        merged.append(
            {
                "start_s": start,
                "end_s": end,
                "phase_ids": [phase_id],
                "camera_id": camera_id,
            }
        )
    return merged


def select_composite(
    project: Project,
    phases: list[dict[str, Any]],
    camera_reports: dict[str, dict[str, Any]],
    fits: dict[str, dict[str, Any]],
    window: tuple[float, float],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Dynamic-programming coverage selection over continuous camera intervals."""

    cameras = {camera.camera_id: camera for camera in project.cameras}
    usable = {
        camera_id: report
        for camera_id, report in camera_reports.items()
        if fits.get(camera_id, {}).get("usable_for_timeline", False)
    }
    breakpoints = {round(window[0], 9), round(window[1], 9)}
    for phase in phases:
        if window[0] < phase["start_s"] < window[1]:
            breakpoints.add(round(float(phase["start_s"]), 9))
        if window[0] < phase["end_s"] < window[1]:
            breakpoints.add(round(float(phase["end_s"]), 9))
    for report in usable.values():
        for interval in report["coverage_intervals_s"]:
            if window[0] < interval["start_s"] < window[1]:
                breakpoints.add(round(float(interval["start_s"]), 9))
            if window[0] < interval["end_s"] < window[1]:
                breakpoints.add(round(float(interval["end_s"]), 9))
    ordered = sorted(breakpoints)

    pieces: list[dict[str, Any]] = []
    for start, end in zip(ordered, ordered[1:]):
        if end - start <= 1e-9:
            continue
        midpoint = (start + end) / 2.0
        phase_id = _phase_id_at(phases, midpoint)
        active: list[tuple[str, float]] = []
        for camera_id, report in usable.items():
            for interval in report["coverage_intervals_s"]:
                if interval["start_s"] <= midpoint < interval["end_s"]:
                    preferred = next(
                        (
                            phase.get("preferred_camera")
                            for phase in phases
                            if phase["id"] == phase_id
                        ),
                        None,
                    )
                    score = _camera_score(
                        project,
                        cameras[camera_id],
                        fits[camera_id],
                        phase_id,
                        preferred,
                    )
                    active.append((camera_id, score))
                    break
        pieces.append(
            {
                "start_s": start,
                "end_s": end,
                "midpoint_s": midpoint,
                "phase_id": phase_id,
                "active": active,
            }
        )

    if not pieces:
        return [], {
            "window_s": {"start_s": window[0], "end_s": window[1]},
            "full_coverage": False,
            "coverage_ratio": 0.0,
            "switch_count": 0,
            "uncovered_segments": [],
        }

    switch_penalty = 22.0
    gap_penalty_per_s = 5000.0
    previous_cost: dict[str, float] = {"__gap__": 0.0}
    backpointers: list[dict[str, str]] = []
    for piece in pieces:
        duration = piece["end_s"] - piece["start_s"]
        states: dict[str, float] = {}
        pointer: dict[str, str] = {}
        state_scores = {camera_id: score for camera_id, score in piece["active"]}
        state_scores["__gap__"] = -gap_penalty_per_s
        for state, score in state_scores.items():
            best_previous = "__gap__"
            best_cost = float("inf")
            for previous, previous_value in previous_cost.items():
                transition = 0.0
                if previous != state and previous != "__gap__":
                    transition = switch_penalty
                if state == "__gap__" and previous != "__gap__":
                    transition += switch_penalty
                cost = previous_value + duration * (-score) + transition
                if cost < best_cost - 1e-9 or (
                    abs(cost - best_cost) <= 1e-9 and previous < best_previous
                ):
                    best_cost = cost
                    best_previous = previous
            states[state] = best_cost
            pointer[state] = best_previous
        backpointers.append(pointer)
        previous_cost = states

    final_state = min(
        previous_cost,
        key=lambda state: (previous_cost[state], state),
    )
    selected_states: list[str] = []
    state = final_state
    for pointer in reversed(backpointers):
        selected_states.append(state)
        state = pointer[state]
    selected_states.reverse()

    raw_pieces: list[tuple[float, float, str, str | None]] = []
    for piece, state in zip(pieces, selected_states):
        camera_id = None if state == "__gap__" else state
        raw_pieces.append(
            (piece["start_s"], piece["end_s"], piece["phase_id"], camera_id)
        )
    merged = _merge_runs(raw_pieces)

    segments: list[dict[str, Any]] = []
    for index, item in enumerate(merged):
        camera_id = item["camera_id"]
        phase_id = item["phase_ids"][0]
        phase = next((phase for phase in phases if phase["id"] == phase_id), None)
        start = float(item["start_s"])
        end = float(item["end_s"])
        segment: dict[str, Any] = {
            "order": index,
            "id": _stable_segment_id(camera_id, start, end, phase_id),
            "start_s": round(start, 6),
            "end_s": round(end, 6),
            "duration_s": round(end - start, 6),
            "phase_ids": [phase_id],
            "phase_name": phase.get("name") if phase else phase_id,
            "source_camera": camera_id,
            "uncovered": camera_id is None,
            "reused": False,
        }
        if camera_id is None:
            segment.update(
                {
                    "source_local_interval_s": None,
                    "source_frame_start_index": None,
                    "source_frame_end_index_exclusive": None,
                    "selected_frame_count": 0,
                    "coverage_evidence": {
                        "reason": "分析窗口内没有可用机位覆盖该区间",
                        "supplement_suggestion": "补拍该区间或调整机位安装位置后重新计算。",
                    },
                }
            )
        else:
            camera = cameras[camera_id]
            fit = fits[camera_id]
            local_start = map_common_to_local(start, fit)
            local_end = map_common_to_local(end, fit)
            first = int(
                np.searchsorted(camera.frame_times_local, local_start - 1e-7, side="left")
            )
            last_exclusive = int(
                np.searchsorted(camera.frame_times_local, local_end + 1e-7, side="right")
            )
            first = min(max(first, 0), camera.frame_times_local.size)
            last_exclusive = min(
                max(last_exclusive, first), camera.frame_times_local.size
            )
            selected_count = last_exclusive - first
            expected_count = max(1, int(round((local_end - local_start) * camera.fps)))
            evidence_ratio = (
                float(selected_count / expected_count) if expected_count else 0.0
            )
            segment.update(
                {
                    "source_role": camera.config.get("role", "unknown"),
                    "source_zone": camera.config.get("zone", "unknown"),
                    "source_local_interval_s": {
                        "start_s": round(local_start, 6),
                        "end_s": round(local_end, 6),
                    },
                    "source_frame_start_index": first,
                    "source_frame_end_index_exclusive": last_exclusive,
                    "selected_frame_count": selected_count,
                    "coverage_evidence": {
                        "expected_frame_count": expected_count,
                        "selected_frame_count": selected_count,
                        "frame_ratio": round(evidence_ratio, 6),
                        "first_frame_common_s": (
                            round(float(common_frame_times(camera, fit)[first]), 6)
                            if selected_count
                            else None
                        ),
                        "last_frame_common_s": (
                            round(
                                float(common_frame_times(camera, fit)[last_exclusive - 1]),
                                6,
                            )
                            if selected_count
                            else None
                        ),
                        "clock_status": fit.get("status", "unknown"),
                    },
                }
            )
        segments.append(segment)

    covered = sum(seg["duration_s"] for seg in segments if not seg["uncovered"])
    total = window[1] - window[0]
    uncovered = [
        {
            "segment_id": seg["id"],
            "start_s": seg["start_s"],
            "end_s": seg["end_s"],
            "duration_s": seg["duration_s"],
        }
        for seg in segments
        if seg["uncovered"]
    ]
    switch_count = sum(
        1
        for left, right in zip(segments, segments[1:])
        if left["source_camera"] != right["source_camera"]
        and left["source_camera"] is not None
        and right["source_camera"] is not None
    )
    summary = {
        "window_s": {"start_s": round(window[0], 6), "end_s": round(window[1], 6)},
        "segment_count": len(segments),
        "full_coverage": not uncovered,
        "coverage_ratio": round(float(covered / total), 6) if total else 0.0,
        "covered_duration_s": round(float(covered), 6),
        "uncovered_duration_s": round(float(total - covered), 6),
        "switch_count": switch_count,
        "uncovered_segments": uncovered,
        "boundary_monotonic": all(
            left["end_s"] <= right["start_s"] + 1e-9
            for left, right in zip(segments, segments[1:])
        ),
        "boundary_contiguous": all(
            abs(left["end_s"] - right["start_s"]) <= 1e-6
            for left, right in zip(segments, segments[1:])
        ),
    }
    return segments, summary


def segment_at(
    segments: list[dict[str, Any]], time_s: float
) -> dict[str, Any] | None:
    for segment in segments:
        if segment["start_s"] <= time_s < segment["end_s"]:
            return segment
    if segments and abs(time_s - segments[-1]["end_s"]) <= 1e-7:
        return segments[-1]
    return None


def nearest_frame(
    camera: CameraRecord,
    fit: dict[str, Any],
    common_time_s: float,
) -> dict[str, Any] | None:
    times = common_frame_times(camera, fit)
    if times.size == 0:
        return None
    index = int(np.argmin(np.abs(times - common_time_s)))
    return {
        "camera_id": camera.camera_id,
        "frame_index": index,
        "frame_local_time_s": round(float(camera.frame_times_local[index]), 6),
        "frame_common_time_s": round(float(times[index]), 6),
        "distance_s": round(float(abs(times[index] - common_time_s)), 6),
    }


def detect_visual_action(
    camera: CameraRecord,
    fit: dict[str, Any],
    cue_time_s: float,
    search_end_s: float,
) -> dict[str, Any] | None:
    """Locate the largest picture-state change after a cue."""

    times = common_frame_times(camera, fit)
    if times.size < 3:
        return None
    indices = np.flatnonzero((times >= cue_time_s - 0.06) & (times <= search_end_s))
    if indices.size == 0:
        return None
    means = camera.frame_mean_rgb
    scored: list[tuple[float, int, float]] = []
    for index in indices:
        previous_index = int(index) - 1
        if previous_index < 0:
            continue
        change = float(np.linalg.norm(means[int(index)] - means[previous_index]))
        persistence_mask = (times > times[index]) & (
            times <= times[index] + max(0.35, 2.0 / camera.fps)
        )
        persistence = (
            float(
                np.linalg.norm(
                    means[int(index)] - means[persistence_mask].mean(axis=0)
                )
            )
            if np.any(persistence_mask)
            else 0.0
        )
        score = change - 0.25 * persistence
        scored.append((score, int(index), float(times[index])))
    if not scored:
        return None
    score, index, common_time = max(
        scored,
        key=lambda item: (item[0], -abs(item[2] - cue_time_s)),
    )
    return {
        "camera_id": camera.camera_id,
        "frame_index": index,
        "frame_local_time_s": round(float(camera.frame_times_local[index]), 6),
        "frame_common_time_s": round(common_time, 6),
        "visual_change_score": round(score, 6),
        "offset_from_cue_s": round(common_time - cue_time_s, 6),
    }

