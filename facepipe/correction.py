"""Constraint-aware local repair for overshoot and self-intersection frames."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .bind import BindConstraints, clamp_all, clamp_frame, check_all_frames
from .collision import Intersection, UniformGridDetector
from .motion import DYNAMIC_AXES, pose_envelope, smooth_envelope
from .rig import Rig, skin_frame, skin_sequence


AXIS_INDEX = {"x": 0, "y": 1, "z": 2}


@dataclass
class CorrectionResult:
    raw_curves: np.ndarray
    corrected_curves: np.ndarray
    deltas: np.ndarray
    raw_violations: list[dict[str, Any]]
    corrected_violations: list[dict[str, Any]]
    raw_intersections: list[list[Intersection]]
    corrected_intersections: list[list[Intersection]]
    raw_envelope: np.ndarray
    corrected_envelope: np.ndarray
    envelope_relative_error: np.ndarray
    tolerance: float
    stubborn_frames: list[int]
    iterations: list[dict[str, Any]]
    envelope_repair_iterations: int
    within_tolerance: bool


def _all_prone_axes(joint_names: list[str]) -> list[tuple[int, int]]:
    index = {name: i for i, name in enumerate(joint_names)}
    axes: list[tuple[int, int]] = []
    for joint_name in ("jaw", "chin", "corner_L", "corner_R"):
        if joint_name not in index:
            continue
        for axis in DYNAMIC_AXES.get(joint_name, ()):
            axes.append((index[joint_name], AXIS_INDEX[axis]))
    return axes


def _collision_frames(items: list[list[Intersection]]) -> set[int]:
    return {frame for frame, frame_items in enumerate(items) if frame_items}


def _detect_selected_frames(
    curves: np.ndarray,
    root_translations: np.ndarray,
    vertices: np.ndarray,
    rig: Rig,
    detector: UniformGridDetector,
    frames: Iterable[int],
) -> dict[int, list[Intersection]]:
    result: dict[int, list[Intersection]] = {}
    for frame in sorted(set(frames)):
        deformed, _ = skin_frame(vertices, rig, curves[frame], root_translations[frame])
        found = detector.detect(frame, deformed, set())
        if found:
            result[frame] = found
    return result


def _apply_local_smoothing(
    curves: np.ndarray,
    frames: set[int],
    joint_names: list[str],
    constraints: BindConstraints,
    *,
    weight: float,
) -> None:
    if not frames or weight <= 0.0:
        return
    index = {name: i for i, name in enumerate(joint_names)}
    dynamic_axes = _all_prone_axes(joint_names)
    previous = curves.copy()
    expanded: set[int] = set()
    for frame in frames:
        expanded.add(max(0, frame - 1))
        expanded.add(frame)
        expanded.add(min(len(curves) - 1, frame + 1))
    for frame in sorted(expanded):
        low = max(0, frame - 1)
        high = min(len(curves) - 1, frame + 1)
        neighbor_mean = 0.5 * (previous[low] + previous[high])
        for joint_id, axis_id in dynamic_axes:
            old = float(previous[frame, joint_id, axis_id])
            blended = old + float(weight) * (
                float(neighbor_mean[joint_id, axis_id]) - old
            )
            curves[frame, joint_id, axis_id] = blended
        clamp_frame(curves, frame, index, constraints)


def _fill_safe_expression(
    candidate: np.ndarray,
    frame: int,
    joint_names: list[str],
    constraints: BindConstraints,
    extra_degrees: float,
) -> None:
    index = {name: i for i, name in enumerate(joint_names)}
    extra = float(extra_degrees)
    if "brow_L" in index:
        candidate[frame, index["brow_L"], 0] = min(
            14.0, candidate[frame, index["brow_L"], 0] + extra
        )
    if "brow_R" in index:
        candidate[frame, index["brow_R"], 0] = min(
            14.0, candidate[frame, index["brow_R"], 0] + 0.94 * extra
        )
    if "head" in index:
        candidate[frame, index["head"], 2] = min(
            6.0, candidate[frame, index["head"], 2] + 0.32 * extra
        )
        candidate[frame, index["head"], 0] = min(
            6.0, candidate[frame, index["head"], 0] + 0.10 * extra
        )
        candidate[frame, index["head"], 1] = min(
            6.0, candidate[frame, index["head"], 1] + 0.12 * extra
        )
    if "chin" in index:
        candidate[frame, index["chin"], 0] = min(
            12.0, candidate[frame, index["chin"], 0] + 0.46 * extra
        )
    clamp_frame(candidate, frame, index, constraints)


def correct_sequence(
    raw_curves: np.ndarray,
    root_translations: np.ndarray,
    vertices: np.ndarray,
    rig: Rig,
    constraints: BindConstraints,
    detector: UniformGridDetector,
    *,
    tolerance: float,
    max_iterations: int = 24,
    envelope_repair_rounds: int = 4,
    raw_intersections: list[list[Intersection]] | None = None,
) -> CorrectionResult:
    raw = np.asarray(raw_curves, dtype=np.float64)
    names = rig.joint_names
    joint_index = {name: i for i, name in enumerate(names)}
    raw_violations = check_all_frames(raw, names, constraints)
    if raw_intersections is None:
        raw_deformed = skin_sequence(vertices, rig, raw, root_translations)
        raw_intersections = detector.detect_sequence(raw_deformed)

    corrected = clamp_all(raw, names, constraints)
    initial_clipped = corrected.copy()
    prone_axes = _all_prone_axes(names)
    iterations: list[dict[str, Any]] = []
    baseline_intersections = detector.detect_sequence(
        skin_sequence(vertices, rig, corrected, root_translations)
    )
    baseline_collision_frames = _collision_frames(baseline_intersections)
    collision_frames = set(baseline_collision_frames)

    for iteration in range(1, max_iterations + 1):
        if not collision_frames:
            iterations.append(
                {
                    "iteration": iteration,
                    "colliding_frames": 0,
                    "max_depth": 0.0,
                    "penalty_factor": 1.0,
                    "smooth_weight": 0.0,
                    "action": "converged",
                }
            )
            break
        selected = _detect_selected_frames(
            corrected,
            root_translations,
            vertices,
            rig,
            detector,
            collision_frames,
        )
        if not selected:
            iterations.append(
                {
                    "iteration": iteration,
                    "colliding_frames": 0,
                    "max_depth": 0.0,
                    "penalty_factor": 1.0,
                    "smooth_weight": 0.12,
                    "action": "converged_after_neighbor_smoothing",
                }
            )
            collision_frames = set()
            break
        collision_frames = set(selected)
        maximum_depth = max(
            item.depth for items in selected.values() for item in items
        )
        penalty_factor = 1.0 - min(0.34, 0.075 + 14.0 * maximum_depth)
        for frame in sorted(collision_frames):
            for joint_id, axis_id in prone_axes:
                corrected[frame, joint_id, axis_id] *= penalty_factor
            clamp_frame(corrected, frame, joint_index, constraints)
        smooth_weight = 0.12
        _apply_local_smoothing(
            corrected,
            collision_frames,
            names,
            constraints,
            weight=smooth_weight,
        )
        iterations.append(
            {
                "iteration": iteration,
                "colliding_frames": len(collision_frames),
                "max_depth": round(float(maximum_depth), 8),
                "penalty_factor": round(float(penalty_factor), 8),
                "smooth_weight": smooth_weight,
                "action": "penetration_penalty_then_neighbor_smoothing",
            }
        )
        neighbors = set()
        for frame in collision_frames:
            neighbors.add(max(0, frame - 1))
            neighbors.add(min(len(corrected) - 1, frame + 1))
        collision_frames = collision_frames.union(neighbors)

    raw_envelope = pose_envelope(raw, names, constraints)
    reference_envelope = smooth_envelope(raw_envelope, radius=1)
    corrected_envelope = pose_envelope(corrected, names, constraints)
    repair_iterations = 0
    safe_frames = [
        frame
        for frame in range(len(corrected))
        if corrected_envelope[frame] < reference_envelope[frame] * (1.0 - tolerance)
    ]
    for repair_round in range(1, envelope_repair_rounds + 1):
        if not safe_frames:
            break
        repair_iterations = repair_round
        working = corrected.copy()
        for frame in safe_frames:
            target = float(reference_envelope[frame])
            # Leave a small numerical margin so the local smoothing pass does
            # not push a repaired frame back over the tolerance boundary.
            minimum = target * (1.0 - 0.90 * tolerance)
            current_value = float(
                pose_envelope(working[frame : frame + 1], names, constraints)[0]
            )
            if current_value >= minimum:
                continue
            low = 0.0
            high = 24.0
            best = 0.0
            for _ in range(14):
                middle = 0.5 * (low + high)
                trial = corrected.copy()
                _fill_safe_expression(
                    trial,
                    frame,
                    names,
                    constraints,
                    middle,
                )
                value = float(
                    pose_envelope(trial[frame : frame + 1], names, constraints)[0]
                )
                if value < minimum:
                    low = middle
                else:
                    high = middle
                    best = middle
            if best > 0.0:
                _fill_safe_expression(
                    working,
                    frame,
                    names,
                    constraints,
                    best,
                )
        # Keep the repaired envelope local rather than introducing frame-to-frame spikes.
        if len(working):
            smooth_frames = set()
            for frame in safe_frames:
                smooth_frames.add(max(0, frame - 1))
                smooth_frames.add(frame)
                smooth_frames.add(min(len(working) - 1, frame + 1))
            if smooth_frames:
                previous = working.copy()
                for frame in smooth_frames:
                    low = max(0, frame - 1)
                    high = min(len(working) - 1, frame + 1)
                    working[frame] = (
                        0.88 * previous[frame] + 0.06 * previous[low] + 0.06 * previous[high]
                    )
                    clamp_frame(working, frame, joint_index, constraints)
        corrected = working
        corrected_envelope = pose_envelope(corrected, names, constraints)
        safe_frames = [
            frame
            for frame in range(len(corrected))
            if corrected_envelope[frame] < reference_envelope[frame] * (1.0 - tolerance)
        ]

    changed_frames = {
        frame
        for frame in range(len(corrected))
        if np.any(np.abs(corrected[frame] - initial_clipped[frame]) > 1e-10)
    }
    final_check_frames = changed_frames.union(baseline_collision_frames)
    corrected_intersections: list[list[Intersection]] = [
        [] for _ in range(len(corrected))
    ]
    previous_pairs: set[tuple[int, int]] = set()
    for frame in range(len(corrected)):
        if frame not in final_check_frames:
            previous_pairs = set()
            continue
        deformed, _ = skin_frame(
            vertices, rig, corrected[frame], root_translations[frame]
        )
        found = detector.detect(frame, deformed, previous_pairs)
        corrected_intersections[frame] = found
        previous_pairs = {item.pair for item in found}
    corrected_violations = check_all_frames(corrected, names, constraints)
    corrected_envelope = pose_envelope(corrected, names, constraints)
    envelope_error = np.abs(corrected_envelope - reference_envelope) / np.maximum(
        reference_envelope, 1e-9
    )
    colliding_frames = _collision_frames(corrected_intersections)
    violating_frames = {int(item["frame"]) for item in corrected_violations}
    envelope_bad_frames = {
        int(frame)
        for frame in range(len(corrected))
        if envelope_error[frame] > tolerance + 1e-9
    }
    stubborn_frames = sorted(
        colliding_frames.union(violating_frames).union(envelope_bad_frames)
    )
    within_tolerance = not envelope_bad_frames
    deltas = corrected - raw
    return CorrectionResult(
        raw_curves=raw,
        corrected_curves=corrected,
        deltas=deltas,
        raw_violations=raw_violations,
        corrected_violations=corrected_violations,
        raw_intersections=raw_intersections,
        corrected_intersections=corrected_intersections,
        raw_envelope=raw_envelope,
        corrected_envelope=corrected_envelope,
        envelope_relative_error=envelope_error,
        tolerance=float(tolerance),
        stubborn_frames=stubborn_frames,
        iterations=iterations,
        envelope_repair_iterations=repair_iterations,
        within_tolerance=within_tolerance,
    )
