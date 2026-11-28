from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .events import GestureState, choose_gesture
from .gaze import pet_owner_distance, select_gaze_target
from .loader import LoadedProject, load_project
from .summary import build_summary
from .trend import classify_trends


TREND_ZH = {
    "decreasing": "下降",
    "increasing": "上升",
    "flat": "平稳",
}


def _rounded_vector(vector: np.ndarray, digits: int = 6) -> list[float]:
    return [round(float(component), digits) for component in vector]


def _rounded(value: float | None, digits: int = 6) -> float | None:
    return None if value is None else round(float(value), digits)


@dataclass(slots=True)
class _Candidate:
    candidate_id: str
    prop_id: str
    initiation_frame: int
    initiation_score: float
    response_frame: int | None = None
    end_frame: int | None = None
    end_detected: bool = False
    response_streak: int = 0
    end_streak: int = 0
    sources: list[str] = field(default_factory=list)

    @property
    def effective_end(self) -> int:
        return int(self.end_frame) if self.end_frame is not None else 10**12


@dataclass(slots=True)
class FrameContext:
    distances: list[float]
    trends: list[str]
    gestures: list[GestureState | None]


def build_frame_context(project: LoadedProject) -> FrameContext:
    distances = [pet_owner_distance(project, frame) for frame in range(project.frame_count)]
    window = int(project.config["turns"]["trend_window"])
    trends = classify_trends(distances, window=window)
    gestures = [choose_gesture(project, frame) for frame in range(project.frame_count)]
    return FrameContext(distances=distances, trends=trends, gestures=gestures)


def compute_gaze_tracks(
    project: LoadedProject,
    context: FrameContext,
    start_frame: int = 0,
    end_frame: int | None = None,
) -> list[dict[str, Any]]:
    final_frame = project.frame_count - 1 if end_frame is None else end_frame
    tracks: list[dict[str, Any]] = []
    for frame in range(start_frame, final_frame + 1):
        selection = select_gaze_target(project, frame)
        gesture = context.gestures[frame]
        tracks.append(
            {
                "frame": frame,
                "timecode_ms": round(project.timecodes_ms[frame], 6),
                "gaze_target": selection["target_id"],
                "angle_deg": _rounded(selection["angle_deg"]),
                "score": _rounded(selection["score"], 9),
                "ray_distance_m": _rounded(selection["ray_distance_m"]),
                "hit_prop_ids": selection["hit_prop_ids"],
                "ray_direction": _rounded_vector(selection["ray_direction"]),
                "gesture": (
                    None
                    if gesture is None
                    else {
                        "event_id": gesture.event_id,
                        "prop_id": gesture.prop_id,
                        "intensity": gesture.intensity,
                        "direction": _rounded_vector(gesture.direction),
                    }
                ),
                "distance_to_owner_m": _rounded(context.distances[frame]),
                "distance_trend": context.trends[frame],
            }
        )
    return tracks


def _init_ready(track: dict[str, Any], trend: str) -> bool:
    gesture = track["gesture"]
    return bool(
        gesture is not None
        and track["gaze_target"] == gesture["prop_id"]
        and trend == "decreasing"
    )


def _detect_candidates(
    project: LoadedProject,
    gaze_tracks: list[dict[str, Any]],
    context: FrameContext,
    min_start_frame: int,
) -> list[_Candidate]:
    turn_config = project.config["turns"]
    response_deadline = int(turn_config["response_deadline_frames"])
    response_confirm = max(1, int(turn_config["response_confirm_frames"]))
    end_confirm = max(1, int(turn_config["end_confirm_frames"]))
    ready_flags = [
        _init_ready(gaze_tracks[frame], context.trends[frame]) for frame in range(project.frame_count)
    ]

    candidates: list[_Candidate] = []
    active: list[_Candidate] = []
    previous_ready: dict[str, bool] = {}

    for frame in range(project.frame_count):
        track = gaze_tracks[frame]
        target = track["gaze_target"]
        trend = context.trends[frame]

        still_active: list[_Candidate] = []
        for candidate in active:
            if target == candidate.prop_id:
                candidate.response_streak += 1
                if (
                    candidate.response_frame is None
                    and candidate.response_streak >= response_confirm
                    and frame - candidate.initiation_frame <= response_deadline
                ):
                    candidate.response_frame = frame
                candidate.end_streak = 0
            else:
                candidate.response_streak = 0
                if trend == "increasing":
                    candidate.end_streak += 1
                else:
                    candidate.end_streak = 0
                if candidate.end_streak >= end_confirm:
                    candidate.end_frame = frame
                    candidate.end_detected = True
                    continue
            still_active.append(candidate)
        active = still_active

        current_prop: str | None = None
        if ready_flags[frame]:
            gesture = track["gesture"]
            current_prop = str(gesture["prop_id"])
            if frame >= min_start_frame and not previous_ready.get(current_prop, False):
                candidate = _Candidate(
                    candidate_id=f"cand_{len(candidates) + 1:04d}",
                    prop_id=current_prop,
                    initiation_frame=frame,
                    initiation_score=float(track["score"]),
                    response_streak=1,
                )
                if response_confirm <= 1:
                    candidate.response_frame = frame
                candidate.sources.append(candidate.candidate_id)
                candidates.append(candidate)
                active.append(candidate)

        previous_ready = {current_prop: True} if current_prop is not None else {}

    return candidates


def _candidate_effective_end(candidate: _Candidate, frame_count: int) -> int:
    return int(candidate.end_frame) if candidate.end_frame is not None else frame_count - 1


def _merge_candidates(
    candidates: list[_Candidate],
    frame_count: int,
    turn_id_offset: int = 0,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ordered = sorted(
        candidates,
        key=lambda candidate: (
            candidate.initiation_frame,
            -candidate.initiation_score,
            candidate.prop_id,
            candidate.candidate_id,
        ),
    )
    kept: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []

    for candidate in ordered:
        cur_start = candidate.initiation_frame
        cur_end = _candidate_effective_end(candidate, frame_count)
        overlapping = [
            item
            for item in kept
            if cur_start <= item["_effective_end"] and cur_end >= item["initiation_frame"]
        ]
        base_record = {
            "candidate_id": candidate.candidate_id,
            "prop_id": candidate.prop_id,
            "initiation_frame": candidate.initiation_frame,
            "initiation_score": round(candidate.initiation_score, 9),
            "response_frame": candidate.response_frame,
            "end_frame": candidate.end_frame,
            "end_detected": candidate.end_detected,
            "decision": "kept",
            "reason": "无时间重叠候选，保留为独立回合",
            "merged_into_turn_id": None,
            "suppressed_by_turn_id": None,
        }

        if not overlapping:
            kept_record = {
                "candidate_id": candidate.candidate_id,
                "prop_id": candidate.prop_id,
                "initiation_frame": candidate.initiation_frame,
                "initiation_score": candidate.initiation_score,
                "response_frame": candidate.response_frame,
                "end_frame": candidate.end_frame,
                "end_detected": candidate.end_detected,
                "_effective_end": cur_end,
                "source_candidate_ids": list(candidate.sources),
            }
            kept.append(kept_record)
            decisions.append(base_record)
            continue

        winner = min(overlapping, key=lambda item: (item["initiation_frame"], -item["initiation_score"]))
        if winner["prop_id"] == candidate.prop_id:
            base_record["decision"] = "merged"
            base_record["reason"] = (
                "与保留候选时间重叠且指向同一道具；按发起帧更早优先，合并为同一回合链"
                if cur_start > winner["initiation_frame"]
                else "与保留候选时间重叠且指向同一道具；发起帧相同，按评分较高候选保留并合并"
            )
            if candidate.response_frame is not None:
                if winner["response_frame"] is None:
                    winner["response_frame"] = candidate.response_frame
                else:
                    winner["response_frame"] = min(winner["response_frame"], candidate.response_frame)
            if cur_end > winner["_effective_end"]:
                winner["_effective_end"] = cur_end
                winner["end_frame"] = candidate.end_frame
                winner["end_detected"] = candidate.end_detected
            elif cur_end == winner["_effective_end"] and not candidate.end_detected:
                winner["end_detected"] = False
                winner["end_frame"] = None
            if candidate.candidate_id not in winner["source_candidate_ids"]:
                winner["source_candidate_ids"].append(candidate.candidate_id)
            decisions.append(base_record)
        else:
            base_record["decision"] = "suppressed"
            if cur_start == winner["initiation_frame"]:
                base_record["reason"] = (
                    f"与候选 {winner['candidate_id']} 起始帧相同但发起评分较低；"
                    "按评分较高优先，抑制本候选"
                )
            else:
                base_record["reason"] = (
                    f"与候选 {winner['candidate_id']} 时间重叠且发起帧更晚；"
                    "按发起帧更早优先，抑制本候选"
                )
            decisions.append(base_record)

    kept.sort(key=lambda item: item["initiation_frame"])
    candidate_to_turn: dict[str, str] = {}
    for index, record in enumerate(kept, start=turn_id_offset + 1):
        record["turn_id"] = f"turn_{index:04d}"
        for source_id in record["source_candidate_ids"]:
            candidate_to_turn[source_id] = record["turn_id"]

    for decision in decisions:
        source_id = decision["candidate_id"]
        if decision["decision"] == "kept":
            decision["merged_into_turn_id"] = candidate_to_turn[source_id]
        elif decision["decision"] == "merged":
            decision["merged_into_turn_id"] = candidate_to_turn[source_id]
        else:
            winner = next(
                (
                    kept_record
                    for kept_record in kept
                    if kept_record["initiation_frame"] <= decision["initiation_frame"]
                    and decision["initiation_frame"] <= kept_record["_effective_end"]
                ),
                None,
            )
            decision["suppressed_by_turn_id"] = winner["turn_id"] if winner else None

    decisions.sort(key=lambda item: item["candidate_id"])
    return kept, decisions


def _trend_turns(trends: list[str], start_frame: int, end_frame: int, window: int) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    previous = trends[start_frame - 1] if start_frame > 0 else "flat"
    for frame in range(start_frame, end_frame + 1):
        current = trends[frame]
        if current != previous and (
            current in {"decreasing", "increasing"} or previous in {"decreasing", "increasing"}
        ):
            result.append({"frame": frame, "from": previous, "to": current, "window": window})
        previous = current
    return result


def _build_turn(
    project: LoadedProject,
    gaze_tracks: list[dict[str, Any]],
    context: FrameContext,
    kept: dict[str, Any],
) -> dict[str, Any]:
    start = int(kept["initiation_frame"])
    end = int(kept["_effective_end"])
    prop_id = kept["prop_id"]
    response_frame = kept["response_frame"]
    end_detected = bool(kept["end_detected"])
    trend_window = int(project.config["turns"]["trend_window"])

    trajectory: list[dict[str, Any]] = []
    for frame in range(start, end + 1):
        if end_detected and frame == end:
            state = "ended"
        elif response_frame is not None and frame >= response_frame:
            state = "engaged"
        else:
            state = "initiated"
        trajectory.append({"frame": frame, "state": state})

    gaze_switches: list[dict[str, Any]] = []
    gesture_changes: list[dict[str, Any]] = []
    for frame in range(start, end + 1):
        current = gaze_tracks[frame]
        previous = gaze_tracks[frame - 1] if frame > 0 else None
        previous_target = previous["gaze_target"] if previous is not None else None
        if current["gaze_target"] != previous_target:
            gaze_switches.append(
                {
                    "frame": frame,
                    "from": previous_target,
                    "to": current["gaze_target"],
                }
            )
        previous_gesture = previous["gesture"] if previous is not None else None
        previous_prop = previous_gesture["prop_id"] if previous_gesture is not None else None
        current_gesture = current["gesture"]
        current_prop = current_gesture["prop_id"] if current_gesture is not None else None
        if current_prop != previous_prop:
            gesture_changes.append(
                {
                    "frame": frame,
                    "from": previous_prop,
                    "to": current_prop,
                }
            )

    trend_turns = _trend_turns(context.trends, start, end, trend_window)
    initiation_track = gaze_tracks[start]
    initiation_gesture = initiation_track["gesture"]["prop_id"] if initiation_track["gesture"] else None
    response_track = gaze_tracks[response_frame] if response_frame is not None else None
    end_track = gaze_tracks[end] if end_detected else None

    sequence: list[dict[str, Any]] = [
        {
            "frame": start,
            "kind": "initiation",
            "detail": (
                f"手势指向 {initiation_gesture}，宠物注视 {initiation_track['gaze_target']}，"
                f"趋势{TREND_ZH[context.trends[start]]}"
            ),
        }
    ]
    if response_frame is not None:
        sequence.append(
            {
                "frame": response_frame,
                "kind": "response",
                "detail": (
                    f"连续 {project.config['turns']['response_confirm_frames']} 帧注视目标保持为 {prop_id}，"
                    f"趋势{TREND_ZH[context.trends[response_frame]]}"
                ),
            }
        )
    if end_detected:
        sequence.append(
            {
                "frame": end,
                "kind": "end",
                "detail": (
                    f"注视目标离开 {prop_id}（当前 {end_track['gaze_target']}），"
                    f"距离趋势{TREND_ZH[context.trends[end]]}"
                ),
            }
        )
    sequence.sort(key=lambda item: (item["frame"], item["kind"]))

    evidence: list[str] = [
        (
            f"发起帧 {start}：手势道具 {initiation_gesture}，注视目标 {initiation_track['gaze_target']}，"
            f"距离趋势 {TREND_ZH[context.trends[start]]}，加权评分 {kept['initiation_score']:.6f}。"
        )
    ]
    if response_frame is not None:
        evidence.append(
            (
                f"回应帧 {response_frame}：注视目标仍为 {prop_id}，趋势 "
                f"{TREND_ZH[context.trends[response_frame]]}，"
                f"延迟 {response_frame - start} 帧。"
            )
        )
    else:
        evidence.append("回应缺失：回应时限内未形成满足条件的连续注视确认。")
    if end_detected:
        evidence.append(
            (
                f"结束帧 {end}：注视目标切换为 {end_track['gaze_target']}，"
                f"距离趋势 {TREND_ZH[context.trends[end]]}。"
            )
        )
    else:
        evidence.append("结束缺失：视频结束前未同时出现注视离开与距离回升。")
    for switch in gaze_switches:
        evidence.append(
            f"注视切换帧 {switch['frame']}：{switch['from']} -> {switch['to']}。"
        )
    for change in gesture_changes:
        evidence.append(
            f"手势指向变化帧 {change['frame']}：{change['from']} -> {change['to']}。"
        )

    gaze_hold_frames = sum(
        1 for frame in range(start, end + 1) if gaze_tracks[frame]["gaze_target"] == prop_id
    )
    complete = response_frame is not None and end_detected
    return {
        "turn_id": kept["turn_id"],
        "prop_id": prop_id,
        "frame_span": {"start": start, "end": end},
        "initiation_frame": start,
        "response_frame": response_frame,
        "end_frame": end if end_detected else None,
        "end_detected": end_detected,
        "initiation_score": round(float(kept["initiation_score"]), 9),
        "response_delay_frames": None if response_frame is None else response_frame - start,
        "gaze_hold_frames": gaze_hold_frames,
        "complete": complete,
        "status_trajectory": trajectory,
        "key_frames": {
            "initiation": start,
            "response": response_frame,
            "end": end if end_detected else None,
            "gaze_target_switches": gaze_switches,
            "gesture_target_changes": gesture_changes,
            "trend_turns": trend_turns,
            "sequence": sequence,
        },
        "evidence": evidence,
        "merged_candidate_ids": list(kept["source_candidate_ids"]),
    }


def assemble_analysis(
    project: LoadedProject,
    gaze_tracks: list[dict[str, Any]],
    context: FrameContext,
    *,
    min_start_frame: int = 0,
    prefix_turns: list[dict[str, Any]] | None = None,
    prefix_candidates: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    prefix_turns = prefix_turns or []
    candidates = _detect_candidates(project, gaze_tracks, context, min_start_frame)
    kept, decisions = _merge_candidates(candidates, project.frame_count, turn_id_offset=len(prefix_turns))
    new_turns = [_build_turn(project, gaze_tracks, context, kept_item) for kept_item in kept]
    turns = prefix_turns + new_turns
    all_decisions = (prefix_candidates or []) + decisions
    summary = build_summary(turns, project.fps, project.config)
    return {
        "project_id": project.project_id,
        "seed": project.seed,
        "video": {
            "fps": project.fps,
            "frame_count": project.frame_count,
            "frame_duration_ms": round(project.frame_duration_ms, 6),
        },
        "method": {
            "gaze_head_weight": float(project.config["gaze"]["head_weight"]),
            "gaze_body_weight": float(project.config["gaze"]["body_weight"]),
            "gaze_ranking": "score descending, angle ascending, prop_id lexical",
            "trend_window": int(project.config["turns"]["trend_window"]),
            "response_deadline_frames": int(project.config["turns"]["response_deadline_frames"]),
            "response_confirm_frames": int(project.config["turns"]["response_confirm_frames"]),
            "end_confirm_frames": int(project.config["turns"]["end_confirm_frames"]),
        },
        "gaze_tracks": gaze_tracks,
        "candidates": all_decisions,
        "turns": turns,
        "summary": summary,
    }


def analyze_loaded(project: LoadedProject) -> dict[str, Any]:
    context = build_frame_context(project)
    gaze_tracks = compute_gaze_tracks(project, context)
    return assemble_analysis(project, gaze_tracks, context)


def analyze_project(path: str | Path) -> dict[str, Any]:
    return analyze_loaded(load_project(path))

