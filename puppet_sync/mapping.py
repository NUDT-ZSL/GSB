"""Time-base mapping, deinterlacing, beat diagnosis, and dependency closure."""

from __future__ import annotations
import hashlib
import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .schema import BeatSpec, CameraClip, Project, ShotSpec


EPS = 1e-9


def round_half_up(value: float) -> int:
    return int(math.floor(float(value) + 0.5))


def target_frame_for_time(time_s: float, target_fps: float) -> int:
    return round_half_up(time_s * target_fps)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass
class SourceTrack:
    camera_id: str
    recorded_fps: float
    mapping_fps: float
    start_timestamp_s: float
    frames: np.ndarray
    timestamps_s: np.ndarray
    interlaced: bool
    parity: np.ndarray | None
    pair_first_indices: np.ndarray | None = None
    pair_second_indices: np.ndarray | None = None
    field_span_s: float = 0.0
    pair_midpoint_offset_s: float = 0.0
    trailing_field_count: int = 0


def prepare_track(clip: CameraClip) -> SourceTrack:
    """Restore 50-field material to progressive rows and build the source track."""

    spec = clip.spec
    if not spec.interlaced:
        return SourceTrack(
            camera_id=spec.camera_id,
            recorded_fps=spec.fps,
            mapping_fps=spec.fps,
            start_timestamp_s=spec.start_timestamp_s,
            frames=clip.frames,
            timestamps_s=clip.timestamps_s,
            interlaced=False,
            parity=clip.parity,
        )

    assert clip.parity is not None
    field_count = clip.frames.shape[0]
    pair_count = field_count // 2
    height = spec.height
    width = spec.width
    progressive = np.empty((pair_count, height, width, 3), dtype=np.uint8)
    frame_times = np.empty(pair_count, dtype=np.float64)
    first_indices = np.empty(pair_count, dtype=np.int64)
    second_indices = np.empty(pair_count, dtype=np.int64)

    for pair in range(pair_count):
        first = pair * 2
        second = first + 1
        first_parity = int(clip.parity[first])
        if first_parity == spec.field_parity_top_value:
            top_field = clip.frames[first]
            bottom_field = clip.frames[second]
            top_index, bottom_index = first, second
        else:
            top_field = clip.frames[second]
            bottom_field = clip.frames[first]
            top_index, bottom_index = second, first

        progressive[pair, 0::2, :, :] = top_field
        progressive[pair, 1::2, :, :] = bottom_field
        frame_times[pair] = float(clip.timestamps_s[top_index])
        first_indices[pair] = top_index
        second_indices[pair] = bottom_index

    field_dt = float(np.median(np.diff(clip.timestamps_s))) if field_count > 1 else 1.0 / spec.fps
    return SourceTrack(
        camera_id=spec.camera_id,
        recorded_fps=spec.fps,
        mapping_fps=spec.fps / 2.0,
        start_timestamp_s=spec.start_timestamp_s,
        frames=progressive,
        timestamps_s=frame_times,
        interlaced=True,
        parity=clip.parity,
        pair_first_indices=first_indices,
        pair_second_indices=second_indices,
        field_span_s=field_dt,
        pair_midpoint_offset_s=field_dt / 2.0,
        trailing_field_count=field_count - pair_count * 2,
    )


def shot_frame_range(shot: ShotSpec, target_fps: float) -> tuple[int, int]:
    start_frame = target_frame_for_time(shot.start_time_s, target_fps)
    end_frame = target_frame_for_time(shot.end_time_s, target_fps)
    return start_frame, end_frame


def conversion_decision(track: SourceTrack, target_fps: float, tolerance: float) -> dict[str, Any]:
    ratio = track.mapping_fps / target_fps
    nearest_integer = float(round(ratio))
    distance = abs(ratio - nearest_integer)
    use_nearest = distance <= tolerance + EPS
    if track.interlaced:
        basis = (
            f"50 fields/s paired by parity into {track.mapping_fps:g} progressive frames/s; "
            f"restored source/target ratio={ratio:.6f}, distance to integer {nearest_integer:g} "
            f"is {distance:.6f} <= tolerance {tolerance:g}; use nearest restored frame."
            if use_nearest
            else f"50-field deinterlacing yields {track.mapping_fps:g} frames/s; ratio={ratio:.6f} "
            f"is not within {tolerance:g} of integer {nearest_integer:g}; use motion-compensated interpolation."
        )
    else:
        basis = (
            f"source/target rate ratio={ratio:.6f}; distance to nearest integer {nearest_integer:g} "
            f"is {distance:.6f} <= integer-ratio tolerance {tolerance:g}; use nearest frame and record offset."
            if use_nearest
            else f"source/target rate ratio={ratio:.6f} is non-integer "
            f"(distance {distance:.6f} > tolerance {tolerance:g}); use bidirectional MC interpolation."
        )
    return {
        "rate_ratio_source_over_target": float(ratio),
        "nearest_integer_ratio": nearest_integer,
        "ratio_distance_to_integer": float(distance),
        "integer_ratio_tolerance": float(tolerance),
        "conversion_mode": "nearest" if use_nearest else "interpolate",
        "selection_basis": basis,
    }


def map_target_frame(
    target_frame: int,
    track: SourceTrack,
    target_fps: float,
    decision: dict[str, Any],
) -> dict[str, Any]:
    target_time = target_frame / target_fps
    source_position = (target_time - track.start_timestamp_s) * track.mapping_fps
    left_index = int(math.floor(source_position + EPS))
    fraction = float(source_position - math.floor(source_position))
    if fraction < EPS:
        left_index = int(round(source_position))
        right_index = left_index
        weight = 0.0
        exact_coincident = True
    else:
        left_index = max(0, left_index)
        right_index = min(left_index + 1, track.frames.shape[0] - 1)
        weight = fraction
        exact_coincident = False

    nearest_index = int(math.floor(source_position + 0.5))
    nearest_index = max(0, min(nearest_index, track.frames.shape[0] - 1))
    nearest_time = track.start_timestamp_s + nearest_index / track.mapping_fps
    frame_offset_s = nearest_time - target_time

    mode = decision["conversion_mode"]
    if mode == "nearest":
        method = "nearest_source"
        output_source_index = nearest_index
        is_inserted = False
        inserted_id = None
    elif exact_coincident:
        method = "source_exact"
        output_source_index = left_index
        is_inserted = False
        inserted_id = None
    else:
        method = "mc_interpolated"
        output_source_index = None
        is_inserted = True
        inserted_id = None  # assigned by caller with shot/camera context

    return {
        "target_frame": int(target_frame),
        "target_time_s": float(target_time),
        "source_position": float(source_position),
        "left_source_frame": int(left_index),
        "right_source_frame": int(right_index),
        "interpolation_weight": float(weight),
        "exact_coincident": bool(exact_coincident),
        "nearest_source_frame": int(nearest_index),
        "nearest_source_time_s": float(nearest_time),
        "frame_offset_s": float(frame_offset_s),
        "method": method,
        "conversion_path": mode,
        "is_inserted": bool(is_inserted),
        "output_source_index": output_source_index,
        "inserted_id": inserted_id,
    }


def source_dependency_closure(frame_records: list[dict[str, Any]], track: SourceTrack) -> dict[str, Any]:
    """Return exact left/right source indices plus a one-frame safety closure."""

    used: set[int] = set()
    pairs: list[dict[str, int]] = []
    for record in frame_records:
        if record["method"] == "nearest_source":
            indices = [record["nearest_source_frame"]]
        else:
            indices = [record["left_source_frame"], record["right_source_frame"]]
        for index in indices:
            used.add(int(index))
        if record["is_inserted"]:
            pairs.append(
                {
                    "target_frame": record["target_frame"],
                    "left_source_frame": record["left_source_frame"],
                    "right_source_frame": record["right_source_frame"],
                    "weight": record["interpolation_weight"],
                }
            )

    if not used:
        return {"source_frame_min": 0, "source_frame_max": 0, "used_source_frames": [], "pairs": pairs}
    minimum = min(used)
    maximum = max(used)
    closure_min = max(0, minimum - 1)
    closure_max = min(track.frames.shape[0] - 1, maximum + 1)
    closure = list(range(closure_min, closure_max + 1))
    return {
        "used_source_frames": sorted(used),
        "closure_source_frames": closure,
        "source_frame_min": int(minimum),
        "source_frame_max": int(maximum),
        "closure_min": int(closure_min),
        "closure_max": int(closure_max),
        "adjacent_padding_frames": [closure_min, closure_max],
        "interpolation_pairs": pairs,
    }


def analyze_beat(
    beat: BeatSpec,
    project: Project,
    shot: ShotSpec,
    canonical_track: SourceTrack,
    canonical_frame_records: list[dict[str, Any]],
) -> dict[str, Any]:
    target_fps = project.target_fps
    tolerance = float(project.policies["beat_tolerance_s"])
    target_frame = target_frame_for_time(beat.time_s, target_fps)
    target_time = target_frame / target_fps
    target_quantization = target_time - beat.time_s
    deviation = abs(target_quantization)

    record = next((item for item in canonical_frame_records if item["target_frame"] == target_frame), None)
    if record is None:
        raise ValueError(
            f"beat {beat.beat_id} maps to target frame {target_frame} outside shot "
            f"{shot.shot_id} range"
        )

    exact_position = (beat.time_s - canonical_track.start_timestamp_s) * canonical_track.mapping_fps
    exact_left = int(math.floor(exact_position + EPS))
    exact_fraction = exact_position - math.floor(exact_position)
    exact_right = min(exact_left + 1, canonical_track.frames.shape[0] - 1)

    boundary_distance = min(beat.time_s - shot.start_time_s, shot.end_time_s - beat.time_s)
    boundary_window = float(project.policies["boundary_window_s"])
    codes: list[str] = []
    evidence: dict[str, Any] = {
        "beat_time_s": beat.time_s,
        "target_fps": target_fps,
        "target_frame": target_frame,
        "target_frame_time_s": target_time,
        "target_quantization_s": float(target_quantization),
        "canonical_camera_id": shot.master_camera_id,
        "recorded_source_fps": canonical_track.recorded_fps,
        "mapping_source_fps": canonical_track.mapping_fps,
        "start_timestamp_s": canonical_track.start_timestamp_s,
        "source_frame_dt_s": 1.0 / canonical_track.mapping_fps,
        "start_phase_in_source_grid_s": float(
            canonical_track.start_timestamp_s % (1.0 / canonical_track.mapping_fps)
        ),
        "beat_time_cycles_at_source_rate": float(beat.time_s * canonical_track.mapping_fps),
        "start_cycles_at_source_rate": float(
            canonical_track.start_timestamp_s * canonical_track.mapping_fps
        ),
        "exact_beat_source_position": float(exact_position),
        "exact_beat_left_source_frame": exact_left,
        "exact_beat_right_source_frame": exact_right,
        "exact_beat_weight": float(exact_fraction),
        "shot_start_time_s": shot.start_time_s,
        "shot_end_time_s": shot.end_time_s,
        "distance_to_shot_boundary_s": float(boundary_distance),
        "boundary_window_s": boundary_window,
        "mapped_frame_distance_from_shot_start_frames": int(
            target_frame - target_frame_for_time(shot.start_time_s, target_fps)
        ),
        "mapped_frame_distance_to_shot_end_frames": int(
            target_frame_for_time(shot.end_time_s, target_fps) - target_frame
        ),
    }

    ratio = canonical_track.mapping_fps / target_fps
    ratio_distance = abs(ratio - round(ratio))
    if ratio_distance > float(project.policies["integer_ratio_tolerance"]) + EPS:
        codes.append("frame_rate_ratio_non_integer")
        evidence["ratio_distance_to_integer"] = float(ratio_distance)
        evidence["nearest_frame_quantization_potential_s"] = float(0.5 / canonical_track.mapping_fps)

    start_phase = evidence["start_phase_in_source_grid_s"]
    if abs(canonical_track.start_timestamp_s) > EPS or start_phase > EPS * 10:
        codes.append("record_start_timestamp_offset")
        evidence["start_offset_phase_s_contribution"] = float(start_phase)

    if boundary_distance <= boundary_window + EPS:
        codes.append("beat_near_shot_boundary")

    if canonical_track.interlaced:
        codes.append("interlace_field_offset")
        evidence["field_span_s"] = canonical_track.field_span_s
        evidence["pair_midpoint_offset_s"] = canonical_track.pair_midpoint_offset_s
        evidence["pair_first_field_indices"] = [
            int(canonical_track.pair_first_indices[max(0, min(record["left_source_frame"], len(canonical_track.pair_first_indices) - 1))])
            if canonical_track.pair_first_indices is not None
            else None
        ]

    if abs(target_quantization) > EPS:
        codes.append("target_25fps_grid_quantization")

    scores: dict[str, float] = {}
    if "frame_rate_ratio_non_integer" in codes:
        scores["frame_rate_ratio_non_integer"] = float(0.5 / canonical_track.mapping_fps)
    if "record_start_timestamp_offset" in codes:
        scores["record_start_timestamp_offset"] = float(start_phase)
    if "beat_near_shot_boundary" in codes:
        scores["beat_near_shot_boundary"] = float(max(abs(target_quantization), boundary_distance))
    if "interlace_field_offset" in codes:
        scores["interlace_field_offset"] = float(canonical_track.pair_midpoint_offset_s)
    if "target_25fps_grid_quantization" in codes:
        scores["target_25fps_grid_quantization"] = float(deviation)
    primary = max(scores, key=scores.get) if scores else "none"

    inside_interval = shot.start_time_s - EPS <= beat.time_s <= shot.end_time_s + EPS
    mapped_frame_inside = (
        target_frame_for_time(shot.start_time_s, target_fps) - EPS
        <= target_frame
        <= target_frame_for_time(shot.end_time_s, target_fps) + EPS
    )

    return {
        "beat_id": beat.beat_id,
        "seq": beat.seq,
        "beat_type": beat.beat_type,
        "shot_id": beat.shot_id,
        "label": beat.label,
        "beat_time_s": float(beat.time_s),
        "target_frame": target_frame,
        "target_time_s": target_time,
        "target_quantization_s": float(target_quantization),
        "resampled_beat_deviation_s": float(deviation),
        "beat_tolerance_s": tolerance,
        "within_tolerance": bool(deviation <= tolerance + EPS),
        "inside_shot_interval": bool(inside_interval),
        "mapped_frame_inside_shot_range": bool(mapped_frame_inside),
        "canonical_camera_id": shot.master_camera_id,
        "canonical_method": record["method"],
        "canonical_target_record": record,
        "exact_source_mapping": {
            "source_position": exact_position,
            "left_source_frame": exact_left,
            "right_source_frame": exact_right,
            "weight": exact_fraction,
        },
        "attribution_codes": codes,
        "primary_attribution": primary,
        "attribution_scores_s": scores,
        "attribution_evidence": evidence,
        "schema_code": None if inside_interval and mapped_frame_inside else "E_BEAT_OUTSIDE_SHOT",
    }


def determine_affected_shot_ids(
    revision: dict[str, Any],
    project: Project,
) -> tuple[set[str], list[dict[str, Any]]]:
    """Derive the minimal shot closure from a revision change.

    Beat revisions affect the beat's shot. Camera timing revisions affect only
    bindings that use that camera. No camera-wide or project-wide recompute is
    implied.
    """

    changes = revision.get("changes", [revision]) if isinstance(revision, dict) else []
    affected: set[str] = set()
    closure_events: list[dict[str, Any]] = []
    for change in changes:
        change_type = change.get("type")
        if change_type == "beat_time":
            beat_id = change.get("beat_id") or change.get("entity_id")
            beat = next((item for item in project.beats if item.beat_id == beat_id), None)
            shot_id = change.get("affected_shot_id") or (beat.shot_id if beat else None)
            if shot_id:
                affected.add(shot_id)
            closure_events.append({"change": change, "affected_shot_ids": [shot_id] if shot_id else []})
        elif change_type in {"camera_fps", "camera_start_timestamp"}:
            camera_id = change.get("camera_id") or change.get("entity_id")
            shot_ids = [binding.shot_id for binding in project.bindings if binding.camera_id == camera_id]
            affected.update(shot_ids)
            closure_events.append({"change": change, "affected_shot_ids": shot_ids})
        elif change_type == "shot_interval":
            shot_id = change.get("shot_id") or change.get("entity_id")
            if shot_id:
                affected.add(shot_id)
            closure_events.append({"change": change, "affected_shot_ids": [shot_id] if shot_id else []})
    return affected, closure_events
