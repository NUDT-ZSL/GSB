from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import PlannerConfig
from .geometry import (
    MultiPartMesh,
    Pose,
    camera_inside_apparatus_bbox,
    normalize,
    pose_has_collision,
    project_points,
    projected_bbox_fraction,
    quaternion_angle_deg,
    quaternion_to_rotation,
    slerp_quaternion,
    visible_surface_ratio,
)
from .scene import AssemblySteps, DemoScene


@dataclass
class LookTarget:
    step_index: int
    step_id: int
    part_id: int
    part_name: str
    point: np.ndarray
    ratio_min: float
    ratio_max: float
    operation_normal: np.ndarray
    correction_mode: str
    longest_axis: int


@dataclass
class KeyframeResult:
    step_index: int
    step_id: int
    part_id: int
    part_name: str
    target: np.ndarray
    pose: Pose
    ratio: float
    ratio_min: float
    ratio_max: float
    visible_ratio: float
    visibility_threshold: float
    candidate_anchor: np.ndarray
    candidate_id: int
    distance_adjustment: float
    framing_direction: str
    occlusion_refine_steps: int
    occlusion_refine_position: float
    occlusion_refine_angle_deg: float
    collision_free: bool
    ratio_ok: bool
    occlusion_ok: bool
    resolved: bool
    notes: list[str] = field(default_factory=list)


@dataclass
class Trajectory:
    positions: np.ndarray
    quaternions: np.ndarray
    forwards: np.ndarray
    ups: np.ndarray
    frame_indices: np.ndarray
    times_s: np.ndarray
    segment_indices: np.ndarray
    is_keyframe: np.ndarray
    keyframe_step_indices: np.ndarray
    frames_per_segment: int
    collision_free: np.ndarray
    repaired_frames: list[int] = field(default_factory=list)
    repair_records: list[dict[str, Any]] = field(default_factory=list)
    retuned_segments: list[int] = field(default_factory=list)
    metrics_before: dict[str, Any] = field(default_factory=dict)
    metrics_after: dict[str, Any] = field(default_factory=dict)

    @property
    def frame_count(self) -> int:
        return int(self.positions.shape[0])

    def copy(self) -> "Trajectory":
        return Trajectory(
            positions=self.positions.copy(),
            quaternions=self.quaternions.copy(),
            forwards=self.forwards.copy(),
            ups=self.ups.copy(),
            frame_indices=self.frame_indices.copy(),
            times_s=self.times_s.copy(),
            segment_indices=self.segment_indices.copy(),
            is_keyframe=self.is_keyframe.copy(),
            keyframe_step_indices=self.keyframe_step_indices.copy(),
            frames_per_segment=self.frames_per_segment,
            collision_free=self.collision_free.copy(),
            repaired_frames=list(self.repaired_frames),
            repair_records=[dict(item) for item in self.repair_records],
            retuned_segments=list(self.retuned_segments),
            metrics_before=dict(self.metrics_before),
            metrics_after=dict(self.metrics_after),
        )

    def pose_at(self, frame: int) -> Pose:
        quat = self.quaternions[frame]
        rotation = quaternion_to_rotation(quat)
        return Pose(
            position=self.positions[frame].copy(),
            forward=self.forwards[frame].copy(),
            up=self.ups[frame].copy(),
            right=rotation[:, 0].copy(),
            quaternion=quat.copy(),
        )


@dataclass
class Solution:
    scene: DemoScene
    config: PlannerConfig
    targets: list[LookTarget]
    keyframes: list[KeyframeResult]
    trajectory: Trajectory
    samples: dict[int, tuple[np.ndarray, np.ndarray]]
    candidates: np.ndarray

    @property
    def keyframe_indices(self) -> list[int]:
        return [index * self.trajectory.frames_per_segment for index in range(len(self.keyframes))]


def derive_look_targets(mesh: MultiPartMesh, steps: AssemblySteps) -> list[LookTarget]:
    targets: list[LookTarget] = []
    for step_index in range(len(steps)):
        part_id = int(steps.focus_part_ids[step_index])
        center = mesh.part_center(part_id)
        extents = mesh.part_extents(part_id)
        half = extents * 0.5
        normal = normalize(steps.operation_normals[step_index])
        min_extent = float(extents.min())
        elongation = float(extents.max() / max(min_extent, 1e-9))
        degenerate = min_extent <= 0.035 or elongation >= 4.0
        if degenerate:
            long_axis = int(np.argmax(extents))
            short_axis = int(np.argmin(extents))
            direction = np.zeros(3)
            direction[long_axis] = 1.0
            short_direction = np.zeros(3)
            short_direction[short_axis] = 1.0 if normal[short_axis] >= 0.0 else -1.0
            point = (
                center
                + direction * (half[long_axis] * 0.55)
                + short_direction * (half[short_axis] + 0.002)
            )
            mode = "longest_axis_surface_correction"
        else:
            axis = int(np.argmax(np.abs(normal)))
            point = center + normal * (half[axis] + 0.002)
            mode = "operation_face_surface"
        low = mesh.part_bbox_min[part_id] - 1e-8
        high = mesh.part_bbox_max[part_id] + 1e-8
        strictly_inside = bool(
            np.all(point > low + 1e-4) and np.all(point < high - 1e-4)
        )
        if strictly_inside:
            raise RuntimeError(
                f"Look target for part {part_id} resolved inside the part volume"
            )
        targets.append(
            LookTarget(
                step_index=step_index,
                step_id=int(steps.step_ids[step_index]),
                part_id=part_id,
                part_name=str(mesh.part_names[part_id]),
                point=point,
                ratio_min=float(steps.ratio_min[step_index]),
                ratio_max=float(steps.ratio_max[step_index]),
                operation_normal=normal,
                correction_mode=mode,
                longest_axis=int(np.argmax(extents)),
            )
        )
    return targets


def _round_key(position: np.ndarray) -> tuple[float, float, float]:
    return tuple(np.round(position, 6).tolist())


def generate_candidate_positions(mesh: MultiPartMesh, config: PlannerConfig) -> np.ndarray:
    center = mesh.center
    extents = mesh.extents
    radius = float(np.max(extents) * 0.5 + config.orbit_offset)
    positions: list[np.ndarray] = []

    for elevation_deg in config.candidate_elevations_deg:
        elevation = np.deg2rad(elevation_deg)
        horizontal = radius * np.cos(elevation)
        for azimuth_index in range(config.candidate_azimuths):
            azimuth = 2.0 * np.pi * azimuth_index / config.candidate_azimuths
            positions.append(
                np.array(
                    [
                        center[0] + horizontal * np.cos(azimuth),
                        center[1] + horizontal * np.sin(azimuth) * 0.72,
                        center[2] + radius * np.sin(elevation),
                    ]
                )
            )

    min_corner = mesh.bbox_min
    max_corner = mesh.bbox_max
    for y_offset in (0.20, 0.36, 0.55):
        for x in np.linspace(-0.60, 0.60, 7):
            for z in (0.02, 0.18, 0.36, 0.56):
                positions.append(
                    np.array([x, min_corner[1] - config.orbit_offset - y_offset, z])
                )
    for depth_offset in (0.20, 0.42, 0.70):
        for x in np.linspace(-0.55, 0.55, 6):
            for y in (-0.28, -0.05, 0.18, 0.34):
                positions.append(
                    np.array([x, y, max_corner[2] + config.orbit_offset + depth_offset])
                )

    unique: dict[tuple[float, float, float], np.ndarray] = {}
    for position in positions:
        unique[_round_key(position)] = np.asarray(position, dtype=np.float64)
    return np.asarray(list(unique.values()), dtype=np.float64)


def _sample_cache(
    mesh: MultiPartMesh,
    steps: AssemblySteps,
    resolution: int,
) -> dict[int, tuple[np.ndarray, np.ndarray]]:
    cache: dict[int, tuple[np.ndarray, np.ndarray]] = {}
    for part_id in np.unique(steps.focus_part_ids):
        cache[int(part_id)] = mesh.sample_surface(int(part_id), resolution)
    return cache


def _distance_search_pose(
    candidate: np.ndarray,
    target: np.ndarray,
    mesh: MultiPartMesh,
    samples: tuple[np.ndarray, np.ndarray],
    part_id: int,
    ratio_min: float,
    ratio_max: float,
    config: PlannerConfig,
) -> tuple[Pose, float, float, float] | None:
    direction = candidate - target
    initial_distance = float(np.linalg.norm(direction))
    if initial_distance < 1e-8:
        return None
    direction = direction / initial_distance
    initial_pose = Pose.look_at(candidate, target)
    initial_ratio = projected_bbox_fraction(samples[0], initial_pose, config.fov_deg, config.aspect)
    if initial_ratio <= 1e-12:
        return None
    target_ratio = 0.5 * (ratio_min + ratio_max)
    desired_distance = initial_distance * np.sqrt(initial_ratio / max(target_ratio, 1e-12))
    desired_distance = float(np.clip(desired_distance, 0.12, config.max_camera_distance))

    distance = desired_distance
    for _ in range(24):
        position = target + direction * distance
        pose = Pose.look_at(position, target)
        ratio = projected_bbox_fraction(samples[0], pose, config.fov_deg, config.aspect)
        collision = pose_has_collision(mesh, pose, config)
        if not collision and ratio_min <= ratio <= ratio_max:
            return pose, ratio, distance, initial_ratio
        if not collision and ratio > ratio_max:
            distance *= 1.05
        elif collision and ratio >= ratio_min:
            distance *= 1.06
        else:
            distance *= 1.08
        if distance > config.max_camera_distance:
            break
    return None


def _candidate_score(
    pose: Pose,
    ratio: float,
    visible: float,
    ratio_min: float,
    ratio_max: float,
    threshold: float,
    previous: Pose | None,
) -> float:
    if ratio_min <= ratio <= ratio_max:
        ratio_penalty = 0.0
    else:
        span = max(ratio_max - ratio_min, 1e-6)
        distance = ratio_min - ratio if ratio < ratio_min else ratio - ratio_max
        ratio_penalty = (distance / span) ** 2
    visibility_penalty = max(0.0, threshold - visible) ** 2
    # Keyframes are selected independently so a local edit cannot cascade into
    # otherwise unrelated steps during a full recomputation.
    del pose, previous
    return 24.0 * visibility_penalty + 35.0 * ratio_penalty


def _jitter_directions(position: np.ndarray, target: np.ndarray) -> list[tuple[np.ndarray, float]]:
    direction = normalize(position - target)
    helper = np.array([0.0, 0.0, 1.0])
    if abs(float(np.dot(direction, helper))) > 0.95:
        helper = np.array([0.0, 1.0, 0.0])
    tangent_a = normalize(np.cross(direction, helper))
    tangent_b = normalize(np.cross(direction, tangent_a))
    offsets = (
        (-0.045, 0.0),
        (0.045, 0.0),
        (0.0, -0.045),
        (0.0, 0.045),
        (-0.045, -0.045),
        (-0.045, 0.045),
        (0.045, -0.045),
        (0.045, 0.045),
    )
    result = []
    for da, db in offsets:
        perturbed = normalize(direction + tangent_a * da + tangent_b * db)
        result.append((perturbed, float(np.linalg.norm(np.array([da, db])))))
    return result


def solve_keyframe(
    mesh: MultiPartMesh,
    target: LookTarget,
    samples: tuple[np.ndarray, np.ndarray],
    candidates: np.ndarray,
    previous: Pose | None,
    config: PlannerConfig,
) -> KeyframeResult:
    best: tuple[float, Pose, float, float, np.ndarray, int, float, float, float] | None = None
    for candidate_id, candidate in enumerate(candidates):
        fitted = _distance_search_pose(
            candidate,
            target.point,
            mesh,
            samples,
            target.part_id,
            target.ratio_min,
            target.ratio_max,
            config,
        )
        if fitted is None:
            continue
        pose, ratio, distance, initial_ratio = fitted
        visible, _, _ = visible_surface_ratio(mesh, target.part_id, samples[0], samples[1], pose)
        score = _candidate_score(
            pose,
            ratio,
            visible,
            target.ratio_min,
            target.ratio_max,
            config.visibility_threshold,
            previous,
        )
        initial_distance = float(np.linalg.norm(candidate - target.point))
        record = (
            score,
            pose,
            ratio,
            visible,
            candidate.copy(),
            candidate_id,
            distance - initial_distance,
            initial_ratio,
            distance,
        )
        if best is None or record[0] < best[0]:
            best = record

    if best is None:
        fallback_position = candidates[0] if candidates.size else target.point + np.array([0.0, -1.0, 0.0])
        pose = Pose.look_at(fallback_position, target.point)
        visible, _, _ = visible_surface_ratio(mesh, target.part_id, samples[0], samples[1], pose)
        ratio = projected_bbox_fraction(samples[0], pose, config.fov_deg, config.aspect)
        return KeyframeResult(
            step_index=target.step_index,
            step_id=target.step_id,
            part_id=target.part_id,
            part_name=target.part_name,
            target=target.point.copy(),
            pose=pose,
            ratio=ratio,
            ratio_min=target.ratio_min,
            ratio_max=target.ratio_max,
            visible_ratio=visible,
            visibility_threshold=config.visibility_threshold,
            candidate_anchor=fallback_position.copy(),
            candidate_id=-1,
            distance_adjustment=0.0,
            framing_direction="unavailable",
            occlusion_refine_steps=0,
            occlusion_refine_position=0.0,
            occlusion_refine_angle_deg=0.0,
            collision_free=not pose_has_collision(mesh, pose, config),
            ratio_ok=target.ratio_min <= ratio <= target.ratio_max,
            occlusion_ok=visible >= config.visibility_threshold,
            resolved=False,
            notes=["no framing-feasible candidate pose"],
        )

    (
        _score,
        pose,
        ratio,
        visible,
        anchor,
        candidate_id,
        distance_adjustment,
        initial_ratio,
        _distance,
    ) = best
    refine_steps = 0
    refine_position = 0.0
    refine_angle = 0.0
    notes: list[str] = []

    if visible < config.visibility_threshold:
        base_direction = normalize(anchor - target.point)
        refined_best = (visible, pose, ratio, anchor, 0.0, 0.0)
        for direction, _direction_delta in _jitter_directions(anchor, target.point):
            jitter_anchor = target.point + direction * float(np.linalg.norm(anchor - target.point))
            fitted = _distance_search_pose(
                jitter_anchor,
                target.point,
                mesh,
                samples,
                target.part_id,
                target.ratio_min,
                target.ratio_max,
                config,
            )
            if fitted is None:
                continue
            jitter_pose, jitter_ratio, _jitter_distance, _ = fitted
            jitter_visible, _, _ = visible_surface_ratio(
                mesh, target.part_id, samples[0], samples[1], jitter_pose
            )
            position_delta = float(np.linalg.norm(jitter_pose.position - pose.position))
            angle_delta = quaternion_angle_deg(jitter_pose.quaternion, pose.quaternion)
            refine_steps += 1
            if jitter_visible > refined_best[0] + 1e-12:
                refined_best = (jitter_visible, jitter_pose, jitter_ratio, jitter_anchor, position_delta, angle_delta)
        if refined_best[0] > visible:
            visible, pose, ratio, anchor, refine_position, refine_angle = refined_best
            notes.append("camera direction micro-adjusted for occlusion")

    if initial_ratio < target.ratio_min:
        framing_direction = "closer"
    elif initial_ratio > target.ratio_max:
        framing_direction = "farther"
    else:
        framing_direction = "unchanged"

    collision_free = not pose_has_collision(mesh, pose, config)
    ratio_ok = target.ratio_min <= ratio <= target.ratio_max
    occlusion_ok = visible >= config.visibility_threshold
    resolved = bool(collision_free and ratio_ok and occlusion_ok)
    if not collision_free:
        notes.append("candidate pose still collides with apparatus")
    if not ratio_ok:
        notes.append("projected bbox fraction remains outside requested interval")
    if not occlusion_ok:
        notes.append("visible surface ratio remains below threshold")
    return KeyframeResult(
        step_index=target.step_index,
        step_id=target.step_id,
        part_id=target.part_id,
        part_name=target.part_name,
        target=target.point.copy(),
        pose=pose,
        ratio=ratio,
        ratio_min=target.ratio_min,
        ratio_max=target.ratio_max,
        visible_ratio=visible,
        visibility_threshold=config.visibility_threshold,
        candidate_anchor=anchor.copy(),
        candidate_id=candidate_id,
        distance_adjustment=float(distance_adjustment),
        framing_direction=framing_direction,
        occlusion_refine_steps=refine_steps,
        occlusion_refine_position=float(refine_position),
        occlusion_refine_angle_deg=float(refine_angle),
        collision_free=collision_free,
        ratio_ok=ratio_ok,
        occlusion_ok=occlusion_ok,
        resolved=resolved,
        notes=notes,
    )


def _wrap_angle(angle: float) -> float:
    return float((angle + np.pi) % (2.0 * np.pi) - np.pi)


def _orbit_position(
    start: np.ndarray,
    end: np.ndarray,
    fraction: float,
    mesh: MultiPartMesh,
    config: PlannerConfig,
) -> np.ndarray:
    axis = mesh.center
    r0 = float(np.hypot(start[0] - axis[0], start[1] - axis[1]))
    r1 = float(np.hypot(end[0] - axis[0], end[1] - axis[1]))
    if r0 < 0.04 or r1 < 0.04:
        return (1.0 - fraction) * start + fraction * end
    theta0 = float(np.arctan2(start[1] - axis[1], start[0] - axis[0]))
    theta1 = float(np.arctan2(end[1] - axis[1], end[0] - axis[0]))
    theta = theta0 + _wrap_angle(theta1 - theta0) * fraction
    radius = (1.0 - fraction) * r0 + fraction * r1
    z = (1.0 - fraction) * start[2] + fraction * end[2]
    x = axis[0] + radius * np.cos(theta)
    y = axis[1] + radius * np.sin(theta)

    shell_clearance = max(0.80, config.collision_depth * 4.6)
    half_x = float(mesh.extents[0] * 0.5 + shell_clearance)
    half_y = float(mesh.extents[1] * 0.5 + shell_clearance)
    interior = 1e-6 < fraction < 1.0 - 1e-6
    vertical_fade = 0.55
    vertical_weight = np.clip(
        (mesh.bbox_max[2] + 0.85 - z) / vertical_fade,
        0.0,
        1.0,
    ) * np.clip(
        (z - (mesh.bbox_min[2] - 0.55)) / vertical_fade,
        0.0,
        1.0,
    )
    if interior and vertical_weight > 0.0:
        ellipse = np.hypot((x - axis[0]) / half_x, (y - axis[1]) / half_y)
        if ellipse < 1.0:
            bulge = np.sin(np.pi * fraction) ** 2 * vertical_weight
            scale = 1.0 + (1.0 / max(ellipse, 1e-6) - 1.0) * bulge
            x = axis[0] + (x - axis[0]) * scale
            y = axis[1] + (y - axis[1]) * scale
    return np.array([x, y, z], dtype=np.float64)


def _pose_from_quaternion(position: np.ndarray, quaternion: np.ndarray) -> Pose:
    rotation = quaternion_to_rotation(quaternion)
    return Pose(
        position=np.asarray(position, dtype=np.float64),
        right=rotation[:, 0].copy(),
        up=rotation[:, 1].copy(),
        forward=-rotation[:, 2].copy(),
        quaternion=np.asarray(quaternion, dtype=np.float64),
    )


def _segment_frames(
    start: KeyframeResult,
    end: KeyframeResult,
    count: int,
    mesh: MultiPartMesh,
    config: PlannerConfig,
    easing: str,
) -> tuple[np.ndarray, np.ndarray]:
    positions = np.empty((count, 3), dtype=np.float64)
    quaternions = np.empty((count, 4), dtype=np.float64)
    for index in range(count):
        u = index / count
        if easing == "smoothstep":
            u = u * u * (3.0 - 2.0 * u)
        positions[index] = _orbit_position(start.pose.position, end.pose.position, u, mesh, config)
        quaternions[index] = slerp_quaternion(start.pose.quaternion, end.pose.quaternion, u)
    return positions, quaternions


def _trajectory_metrics(trajectory: Trajectory, config: PlannerConfig) -> dict[str, Any]:
    if trajectory.frame_count < 2:
        return {
            "max_translation_speed_m_s": 0.0,
            "max_angular_speed_deg_s": 0.0,
            "translation_threshold": config.max_translation_speed,
            "angular_threshold": config.max_angular_speed_deg,
            "segment_translation": [],
            "segment_angular": [],
        }
    deltas = np.linalg.norm(np.diff(trajectory.positions, axis=0), axis=1) * config.fps
    angular = np.asarray(
        [
            quaternion_angle_deg(trajectory.quaternions[i], trajectory.quaternions[i + 1]) * config.fps
            for i in range(trajectory.frame_count - 1)
        ]
    )
    segment_count = len(np.unique(trajectory.segment_indices))
    segment_translation = []
    segment_angular = []
    for segment in range(segment_count):
        mask = trajectory.segment_indices[:-1] == segment
        if not np.any(mask):
            continue
        segment_translation.append(float(deltas[mask].max()))
        segment_angular.append(float(angular[mask].max()))
    return {
        "max_translation_speed_m_s": float(deltas.max()),
        "max_angular_speed_deg_s": float(angular.max()),
        "translation_threshold": config.max_translation_speed,
        "angular_threshold": config.max_angular_speed_deg,
        "segment_translation": segment_translation,
        "segment_angular": segment_angular,
    }


def _build_trajectory(
    keyframes: list[KeyframeResult],
    count: int,
    mesh: MultiPartMesh,
    config: PlannerConfig,
    easing: str,
) -> Trajectory:
    total = (len(keyframes) - 1) * count + 1
    positions = np.empty((total, 3), dtype=np.float64)
    quaternions = np.empty((total, 4), dtype=np.float64)
    segment_indices = np.empty(total, dtype=np.int32)
    is_keyframe = np.zeros(total, dtype=bool)
    keyframe_step_indices = np.full(total, -1, dtype=np.int32)
    for segment in range(len(keyframes) - 1):
        segment_positions, segment_quaternions = _segment_frames(
            keyframes[segment],
            keyframes[segment + 1],
            count,
            mesh,
            config,
            easing,
        )
        start = segment * count
        positions[start : start + count] = segment_positions
        quaternions[start : start + count] = segment_quaternions
        segment_indices[start : start + count] = segment
        is_keyframe[start] = True
        keyframe_step_indices[start] = keyframes[segment].step_index
    final = total - 1
    positions[final] = keyframes[-1].pose.position
    quaternions[final] = keyframes[-1].pose.quaternion
    segment_indices[final] = len(keyframes) - 2
    is_keyframe[final] = True
    keyframe_step_indices[final] = keyframes[-1].step_index
    rotation = np.asarray([quaternion_to_rotation(q) for q in quaternions])
    forwards = -rotation[:, :, 2]
    ups = rotation[:, :, 1]
    frame_indices = np.arange(total, dtype=np.int32)
    trajectory = Trajectory(
        positions=positions,
        quaternions=quaternions,
        forwards=forwards,
        ups=ups,
        frame_indices=frame_indices,
        times_s=frame_indices.astype(np.float64) / float(config.fps),
        segment_indices=segment_indices,
        is_keyframe=is_keyframe,
        keyframe_step_indices=keyframe_step_indices,
        frames_per_segment=count,
        collision_free=np.ones(total, dtype=bool),
    )
    trajectory.metrics_after = _trajectory_metrics(trajectory, config)
    return trajectory


def _repair_frame(
    mesh: MultiPartMesh,
    config: PlannerConfig,
    position: np.ndarray,
    quaternion: np.ndarray,
) -> tuple[Pose | None, float]:
    axis = mesh.center
    direction_xy = position[:2] - axis[:2]
    norm = float(np.linalg.norm(direction_xy))
    if norm < 1e-6:
        direction_xy = np.array([0.0, -1.0])
        norm = 1.0
    direction_xy = direction_xy / norm
    best: tuple[Pose, float] | None = None
    for step in range(1, 31):
        for lift in (0.0, 0.05, 0.10, 0.18):
            displaced = position.copy()
            displaced[:2] += direction_xy * (0.025 * step)
            displaced[2] += lift
            pose = _pose_from_quaternion(displaced, quaternion)
            if not pose_has_collision(mesh, pose, config):
                displacement = float(np.linalg.norm(displaced - position))
                if best is None or displacement < best[1]:
                    best = (pose, displacement)
        if best is not None:
            return best
    return None, 0.0


def _validate_and_repair(
    trajectory: Trajectory,
    mesh: MultiPartMesh,
    config: PlannerConfig,
) -> None:
    trajectory.collision_free = np.ones(trajectory.frame_count, dtype=bool)
    repaired: list[int] = []
    repair_records: list[dict[str, Any]] = []
    for frame in range(trajectory.frame_count):
        pose = trajectory.pose_at(frame)
        if pose_has_collision(mesh, pose, config):
            before = trajectory.positions[frame].copy()
            repaired_pose, _ = _repair_frame(
                mesh,
                config,
                trajectory.positions[frame],
                trajectory.quaternions[frame],
            )
            if repaired_pose is not None:
                trajectory.positions[frame] = repaired_pose.position
                repaired.append(frame)
                pose = repaired_pose
            trajectory.collision_free[frame] = not pose_has_collision(mesh, pose, config)
            repair_records.append(
                {
                    "frame": frame,
                    "before": before,
                    "after": trajectory.positions[frame].copy(),
                    "displacement_m": float(
                        np.linalg.norm(trajectory.positions[frame] - before)
                    ),
                    "resolved": bool(trajectory.collision_free[frame]),
                }
            )
    trajectory.repaired_frames = repaired
    trajectory.repair_records = repair_records
    rotation = np.asarray([quaternion_to_rotation(q) for q in trajectory.quaternions])
    trajectory.forwards = -rotation[:, :, 2]
    trajectory.ups = rotation[:, :, 1]
    trajectory.metrics_after = _trajectory_metrics(trajectory, config)


def _choose_final_trajectory(
    keyframes: list[KeyframeResult],
    mesh: MultiPartMesh,
    config: PlannerConfig,
    retuned_segments: list[int],
    raw_metrics: dict[str, Any],
) -> Trajectory:
    chosen = None
    for count in (config.frames_per_segment, 32, 48, 64, 96, 128):
        trajectory = _build_trajectory(keyframes, count, mesh, config, "smoothstep")
        trajectory.retuned_segments = list(retuned_segments)
        trajectory.metrics_before = raw_metrics
        _validate_and_repair(trajectory, mesh, config)
        chosen = trajectory
        metrics = trajectory.metrics_after
        if (
            metrics["max_translation_speed_m_s"] <= config.max_translation_speed
            and metrics["max_angular_speed_deg_s"] <= config.max_angular_speed_deg
        ):
            break
    assert chosen is not None
    return chosen


def _revalidate_keyframes(
    keyframes: list[KeyframeResult],
    trajectory: Trajectory,
    mesh: MultiPartMesh,
    samples: dict[int, tuple[np.ndarray, np.ndarray]],
    config: PlannerConfig,
) -> None:
    count = trajectory.frames_per_segment
    for index, keyframe in enumerate(keyframes):
        frame = index * count
        pose = trajectory.pose_at(frame)
        sample_points, sample_normals = samples[keyframe.part_id]
        keyframe.pose = pose
        keyframe.collision_free = bool(trajectory.collision_free[frame])
        keyframe.ratio = projected_bbox_fraction(
            sample_points, pose, config.fov_deg, config.aspect
        )
        keyframe.visible_ratio, _, _ = visible_surface_ratio(
            mesh,
            keyframe.part_id,
            sample_points,
            sample_normals,
            pose,
        )
        keyframe.ratio_ok = keyframe.ratio_min <= keyframe.ratio <= keyframe.ratio_max
        keyframe.occlusion_ok = keyframe.visible_ratio >= config.visibility_threshold
        keyframe.resolved = bool(
            keyframe.collision_free and keyframe.ratio_ok and keyframe.occlusion_ok
        )


def solve_scene(scene: DemoScene, config: PlannerConfig) -> Solution:
    targets = derive_look_targets(scene.mesh, scene.steps)
    samples = _sample_cache(
        scene.mesh,
        scene.steps,
        config.surface_samples_per_triangle,
    )
    candidates = generate_candidate_positions(scene.mesh, config)
    keyframes: list[KeyframeResult] = []
    previous: Pose | None = None
    for target in targets:
        keyframe = solve_keyframe(
            scene.mesh,
            target,
            samples[target.part_id],
            candidates,
            previous,
            config,
        )
        keyframes.append(keyframe)
        previous = keyframe.pose

    raw = _build_trajectory(
        keyframes,
        config.raw_frames_per_segment,
        scene.mesh,
        config,
        "linear",
    )
    raw_metrics = _trajectory_metrics(raw, config)
    retuned_segments = []
    for segment in range(len(keyframes) - 1):
        translation = raw_metrics["segment_translation"][segment]
        angular = raw_metrics["segment_angular"][segment]
        if (
            translation > config.max_translation_speed
            or angular > config.max_angular_speed_deg
        ):
            retuned_segments.append(segment)

    trajectory = _choose_final_trajectory(
        keyframes,
        scene.mesh,
        config,
        retuned_segments,
        raw_metrics,
    )
    _revalidate_keyframes(keyframes, trajectory, scene.mesh, samples, config)
    return Solution(
        scene=scene,
        config=config,
        targets=targets,
        keyframes=keyframes,
        trajectory=trajectory,
        samples=samples,
        candidates=candidates,
    )


def _fill_segment(
    trajectory: Trajectory,
    segment: int,
    keyframes: list[KeyframeResult],
    mesh: MultiPartMesh,
    config: PlannerConfig,
) -> None:
    count = trajectory.frames_per_segment
    positions, quaternions = _segment_frames(
        keyframes[segment],
        keyframes[segment + 1],
        count,
        mesh,
        config,
        "smoothstep",
    )
    start = segment * count
    trajectory.positions[start : start + count] = positions
    trajectory.quaternions[start : start + count] = quaternions
    rotation = np.asarray([quaternion_to_rotation(q) for q in quaternions])
    trajectory.forwards[start : start + count] = -rotation[:, :, 2]
    trajectory.ups[start : start + count] = rotation[:, :, 1]


def incremental_replan(
    base: Solution,
    changed_steps: AssemblySteps,
    changed_step_index: int,
) -> tuple[Solution, list[int]]:
    scene = DemoScene(base.scene.mesh, changed_steps, base.scene.seed)
    targets = derive_look_targets(scene.mesh, changed_steps)
    samples = dict(base.samples)
    changed_target = targets[changed_step_index]
    samples[changed_target.part_id] = base.scene.mesh.sample_surface(
        changed_target.part_id,
        base.config.surface_samples_per_triangle,
    )
    keyframes = list(base.keyframes)
    previous = keyframes[changed_step_index - 1].pose if changed_step_index > 0 else None
    keyframes[changed_step_index] = solve_keyframe(
        scene.mesh,
        changed_target,
        samples[changed_target.part_id],
        base.candidates,
        previous,
        base.config,
    )
    trajectory = base.trajectory.copy()
    count = trajectory.frames_per_segment
    segments = []
    if changed_step_index > 0:
        segments.append(changed_step_index - 1)
    if changed_step_index < len(keyframes) - 1:
        segments.append(changed_step_index)
    for segment in segments:
        _fill_segment(trajectory, segment, keyframes, scene.mesh, base.config)
    if changed_step_index == len(keyframes) - 1:
        last = trajectory.frame_count - 1
        trajectory.positions[last] = keyframes[-1].pose.position
        trajectory.quaternions[last] = keyframes[-1].pose.quaternion
        rotation = quaternion_to_rotation(keyframes[-1].pose.quaternion)
        trajectory.forwards[last] = -rotation[:, 2]
        trajectory.ups[last] = rotation[:, 1]
    _validate_and_repair(trajectory, scene.mesh, base.config)
    _revalidate_keyframes(keyframes, trajectory, scene.mesh, samples, base.config)
    solution = Solution(
        scene=scene,
        config=base.config,
        targets=targets,
        keyframes=keyframes,
        trajectory=trajectory,
        samples=samples,
        candidates=base.candidates,
    )
    first = max(0, (changed_step_index - 1) * count)
    last = min((changed_step_index + 1) * count, trajectory.frame_count - 1)
    return solution, [first, last]


def compare_solutions(
    base: Solution,
    local: Solution,
    full: Solution,
    changed_step_index: int,
    affected_range: list[int],
) -> dict[str, Any]:
    if local.trajectory.frame_count != full.trajectory.frame_count:
        raise RuntimeError("Local and full trajectories have different frame counts")
    positions_local = local.trajectory.positions
    positions_full = full.trajectory.positions
    base_positions = base.trajectory.positions
    translation_local_full = np.linalg.norm(positions_local - positions_full, axis=1)
    base_translation = np.linalg.norm(positions_local - base_positions, axis=1)
    angular_local_full = np.asarray(
        [
            quaternion_angle_deg(local.trajectory.quaternions[i], full.trajectory.quaternions[i])
            for i in range(local.trajectory.frame_count)
        ]
    )
    angular_base = np.asarray(
        [
            quaternion_angle_deg(local.trajectory.quaternions[i], base.trajectory.quaternions[i])
            for i in range(local.trajectory.frame_count)
        ]
    )
    affected = np.zeros(local.trajectory.frame_count, dtype=bool)
    affected[affected_range[0] : affected_range[1] + 1] = True
    per_frame = []
    for frame in range(local.trajectory.frame_count):
        per_frame.append(
            {
                "frame": frame,
                "segment": int(local.trajectory.segment_indices[frame]),
                "affected": bool(affected[frame]),
                "local_vs_full_translation": float(translation_local_full[frame]),
                "local_vs_full_angular_deg": float(angular_local_full[frame]),
                "local_vs_base_translation": float(base_translation[frame]),
                "local_vs_base_angular_deg": float(angular_base[frame]),
            }
        )
    reused_keyframes = [
        int(index)
        for index in range(len(base.keyframes))
        if index != changed_step_index
    ]
    return {
        "changed_step_index": int(changed_step_index),
        "changed_step_id": int(local.scene.steps.step_ids[changed_step_index]),
        "affected_frame_range": [int(affected_range[0]), int(affected_range[1])],
        "reused_keyframe_indices": reused_keyframes,
        "recomputed_segment_indices": [
            segment
            for segment in range(len(base.keyframes) - 1)
            if segment in (changed_step_index - 1, changed_step_index)
        ],
        "local_vs_full": {
            "max_unaffected_translation_diff": float(
                translation_local_full[~affected].max() if np.any(~affected) else 0.0
            ),
            "max_unaffected_angular_diff_deg": float(
                angular_local_full[~affected].max() if np.any(~affected) else 0.0
            ),
            "max_affected_translation_diff": float(translation_local_full[affected].max()),
            "max_affected_angular_diff_deg": float(angular_local_full[affected].max()),
            "unaffected_frames_identical": bool(
                np.all(translation_local_full[~affected] < 1e-10)
                and np.all(angular_local_full[~affected] < 1e-4)
            ),
        },
        "local_vs_base": {
            "max_unaffected_translation_diff": float(
                base_translation[~affected].max() if np.any(~affected) else 0.0
            ),
            "max_unaffected_angular_diff_deg": float(
                angular_base[~affected].max() if np.any(~affected) else 0.0
            ),
        },
        "per_frame": per_frame,
    }
