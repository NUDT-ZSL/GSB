from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .kinematics import clamp_angle, distance, forward_kinematics, wrap_angle
from .schema import Scene, Target


@dataclass(frozen=True)
class ClampEvent:
    iteration: int
    joint: str
    attempted_angle: float
    applied_angle: float
    excess: float
    bound: str


@dataclass(frozen=True)
class BoundaryEntry:
    joint: str
    bound_type: str
    boundary_angle: float
    final_angle: float
    total_attempted_excess: float
    max_attempted_excess: float
    clamp_count: int


@dataclass
class TargetSolution:
    target_id: str
    target_position: np.ndarray
    end_effector_bone: str
    active_joints: tuple[str, ...]
    reused_joints: tuple[str, ...]
    initial_angles: dict[str, float]
    initial_end_effector: np.ndarray
    initial_error: float
    final_angles: dict[str, float]
    final_end_effector: np.ndarray
    position_error: float
    tolerance: float
    converged: bool
    status: str
    iterations: int
    clamp_events: list[ClampEvent] = field(default_factory=list)
    out_of_bounds: list[BoundaryEntry] = field(default_factory=list)
    failure: dict[str, Any] | None = None
    max_reach: dict[str, Any] | None = None

    def as_dict(self) -> dict[str, Any]:
        target = self.target_position
        end = self.final_end_effector
        boundary_entries = [
            {
                "joint": entry.joint,
                "bound_type": entry.bound_type,
                "boundary_angle_rad": entry.boundary_angle,
                "final_angle_rad": entry.final_angle,
                "total_attempted_excess_rad": entry.total_attempted_excess,
                "max_attempted_excess_rad": entry.max_attempted_excess,
                "clamp_count": entry.clamp_count,
            }
            for entry in self.out_of_bounds
        ]
        if self.max_reach is not None and self.max_reach.get("beyond_max_reach"):
            boundary_entries.append(
                {
                    "joint": "<reachable_boundary>",
                    "bound_type": "max_reach",
                    "max_reachable_position": self.max_reach["boundary_position"],
                    "boundary_angles_rad": self.max_reach["boundary_angles_rad"],
                    "recomputed_position": self.max_reach["recomputed_end_effector"],
                    "recompute_error": self.max_reach["recompute_error"],
                    "within_tolerance": self.max_reach["recompute_error"]
                    <= max(self.tolerance, 1e-9),
                    "target_distance": self.max_reach["target_distance"],
                    "max_reach_length": self.max_reach["max_reach_length"],
                }
            )
        return {
            "target_id": self.target_id,
            "target_position": _vec(target),
            "end_effector_bone": self.end_effector_bone,
            "active_joints": list(self.active_joints),
            "reused_joints": list(self.reused_joints),
            "initial": {
                "angles_rad": _angles(self.initial_angles),
                "angles_deg": _angles_deg(self.initial_angles),
                "end_effector": _vec(self.initial_end_effector),
                "position_error": self.initial_error,
            },
            "final_angles_rad": _angles(self.final_angles),
            "final_angles_deg": _angles_deg(self.final_angles),
            "end_effector_recomputed": _vec(end),
            "position_error": self.position_error,
            "tolerance": self.tolerance,
            "converged": self.converged,
            "status": self.status,
            "iterations": self.iterations,
            "clamp_events": [
                {
                    "iteration": event.iteration,
                    "joint": event.joint,
                    "attempted_angle_rad": event.attempted_angle,
                    "applied_angle_rad": event.applied_angle,
                    "excess_rad": event.excess,
                    "bound": event.bound,
                }
                for event in self.clamp_events
            ],
            "out_of_bounds": boundary_entries,
            "failure": self.failure,
            "reachability": self.max_reach,
        }


@dataclass
class SceneSolveResult:
    solutions: list[TargetSolution]
    code: str | None

    @property
    def ok(self) -> bool:
        return self.code is None


def _vec(value: np.ndarray) -> list[float]:
    return [float(item) for item in value]


def _angles(values: dict[str, float]) -> dict[str, float]:
    return {name: float(value) for name, value in values.items()}


def _angles_deg(values: dict[str, float]) -> dict[str, float]:
    return {name: float(np.degrees(value)) for name, value in values.items()}


def _target_xy(target: np.ndarray) -> np.ndarray:
    return np.asarray(target, dtype=float)[:2]


def _xy(point: np.ndarray) -> np.ndarray:
    return np.asarray(point, dtype=float)[:2]


def _out_of_bounds(
    scene: Scene,
    angles: dict[str, float],
    active_joints: tuple[str, ...],
    events: list[ClampEvent],
) -> list[BoundaryEntry]:
    entries: list[BoundaryEntry] = []
    for joint in active_joints:
        bone = scene.bones[joint]
        angle = float(angles[joint])
        selected_events = [event for event in events if event.joint == joint]
        lower_events = [event for event in selected_events if event.bound == "lower"]
        upper_events = [event for event in selected_events if event.bound == "upper"]
        if math.isclose(angle, bone.angle_min, abs_tol=1e-12):
            entries.append(
                BoundaryEntry(
                    joint=joint,
                    bound_type="lower",
                    boundary_angle=bone.angle_min,
                    final_angle=angle,
                    total_attempted_excess=float(sum(event.excess for event in lower_events)),
                    max_attempted_excess=float(max((event.excess for event in lower_events), default=0.0)),
                    clamp_count=len(lower_events),
                )
            )
        elif math.isclose(angle, bone.angle_max, abs_tol=1e-12):
            entries.append(
                BoundaryEntry(
                    joint=joint,
                    bound_type="upper",
                    boundary_angle=bone.angle_max,
                    final_angle=angle,
                    total_attempted_excess=float(sum(event.excess for event in upper_events)),
                    max_attempted_excess=float(max((event.excess for event in upper_events), default=0.0)),
                    clamp_count=len(upper_events),
                )
            )
    return entries


def _choose_failure_joint(
    active_joints: tuple[str, ...],
    events: list[ClampEvent],
) -> str:
    if events:
        totals: dict[str, float] = {}
        for event in events:
            totals[event.joint] = totals.get(event.joint, 0.0) + event.excess
        return max(totals, key=lambda name: (totals[name], name))
    return active_joints[-1] if active_joints else "<none>"


def _straight_reach_boundary(
    scene: Scene,
    target: Target,
    active_joints: tuple[str, ...],
) -> dict[str, Any]:
    """Return a constraint-aware farthest boundary in the target direction.

    The analytic fast path covers the usual collinear arm: all local segments
    point along local +X.  A coarse deterministic grid search is used when the
    straight pose violates a joint interval.
    """
    root_name = active_joints[0]
    root_position = scene.bones[root_name].offset.astype(float)
    delta = _target_xy(target.position) - _xy(root_position)
    distance_to_target = float(np.linalg.norm(delta))
    if distance_to_target <= 1e-12:
        return {
            "root": _vec(root_position),
            "max_reach_length": 0.0,
            "direction": [0.0, 0.0],
            "boundary_position": _vec(root_position),
            "boundary_angles_rad": dict(scene.initial_angles),
            "recomputed_end_effector": _vec(root_position),
            "recompute_error": 0.0,
            "target_distance": 0.0,
            "beyond_max_reach": False,
            "method": "degenerate",
        }
    direction = delta / distance_to_target
    direction_angle = float(np.arctan2(delta[1], delta[0]))

    lengths: list[float] = []
    for index, joint in enumerate(active_joints):
        if index == 0:
            continue
        lengths.append(float(np.linalg.norm(scene.bones[joint].offset)))
    lengths.append(float(np.linalg.norm(scene.tip_offset)))
    reach_length = float(sum(lengths))

    straight_angles = dict(scene.initial_angles)
    for joint in active_joints:
        straight_angles[joint] = 0.0
    root_bone = scene.bones[root_name]
    straight_angles[root_name] = wrap_angle(direction_angle)
    valid_straight = all(
        scene.bones[joint].angle_min - 1e-12 <= straight_angles[joint] <= scene.bones[joint].angle_max + 1e-12
        for joint in active_joints
    )

    method = "collinear_analytic"
    if valid_straight:
        boundary_angles = straight_angles
        boundary_position = _xy(root_position) + direction * reach_length
    else:
        method = "deterministic_grid"
        samples: list[np.ndarray] = []
        per_joint = 24
        for joint in active_joints:
            bone = scene.bones[joint]
            samples.append(np.linspace(bone.angle_min, bone.angle_max, per_joint))
        grids = np.meshgrid(*samples, indexing="ij")
        angle_vectors = np.stack([grid.ravel() for grid in grids], axis=1)
        cumulative = np.cumsum(angle_vectors, axis=1)
        endpoint_offsets = np.zeros((angle_vectors.shape[0], 2), dtype=float)
        for index, length in enumerate(lengths):
            endpoint_offsets[:, 0] += length * np.cos(cumulative[:, index])
            endpoint_offsets[:, 1] += length * np.sin(cumulative[:, index])
        projections = endpoint_offsets @ direction
        best = int(np.argmax(projections))
        boundary_angles = dict(scene.initial_angles)
        for index, joint in enumerate(active_joints):
            boundary_angles[joint] = float(angle_vectors[best, index])
        boundary_position = _xy(root_position) + endpoint_offsets[best]

    fk = forward_kinematics(
        scene,
        boundary_angles,
        end_effector_bone=target.end_effector_bone or scene.end_effector_bone,
    )
    recomputed = _vec(fk.end_effector)
    return {
        "root": _vec(root_position),
        "max_reach_length": reach_length,
        "direction": [float(direction[0]), float(direction[1])],
        "boundary_position": [float(boundary_position[0]), float(boundary_position[1]), 0.0],
        "boundary_angles_rad": _angles(boundary_angles),
        "recomputed_end_effector": recomputed,
        "recompute_error": distance(
            np.asarray([boundary_position[0], boundary_position[1], 0.0]),
            fk.end_effector,
        ),
        "target_distance": distance_to_target,
        "beyond_max_reach": distance_to_target > reach_length + target.tolerance if target.tolerance is not None else distance_to_target > reach_length + scene.tolerance,
        "method": method,
    }


def solve_target(
    scene: Scene,
    target: Target,
    *,
    initial_angles: dict[str, float] | None = None,
    active_joints: tuple[str, ...] | None = None,
    max_iterations: int | None = None,
    compute_reachability: bool = True,
) -> TargetSolution:
    end_effector_bone = target.end_effector_bone or scene.end_effector_bone
    natural_chain = scene.ancestors_of(end_effector_bone)
    if active_joints is None:
        active_joints = natural_chain
    else:
        allowed = set(natural_chain)
        forbidden = sorted(set(active_joints) - allowed)
        if forbidden:
            raise ValueError(
                f"active joints do not affect target {target.id!r}: {forbidden}"
            )
        active_joints = tuple(joint for joint in scene.order if joint in active_joints)
        if not active_joints:
            raise ValueError("active joint set must not be empty")

    baseline = dict(scene.initial_angles)
    if initial_angles is not None:
        for name in scene.order:
            if name not in initial_angles:
                raise KeyError(f"baseline is missing angle for bone {name!r}")
            baseline[name] = float(initial_angles[name])
    reused = tuple(joint for joint in scene.order if joint not in active_joints)

    fk = forward_kinematics(scene, baseline, end_effector_bone=end_effector_bone)
    initial_end = fk.end_effector.copy()
    initial_error = distance(initial_end, target.position)
    angles = dict(fk.angles)
    tolerance = float(target.tolerance if target.tolerance is not None else scene.tolerance)
    iteration_limit = max_iterations or scene.max_iterations
    order = tuple(active_joints)
    events: list[ClampEvent] = []
    iterations = 0
    converged = initial_error <= tolerance
    status = "converged" if converged else "running"
    failure: dict[str, Any] | None = None

    while not converged and iterations < iteration_limit:
        iterations += 1
        error_before = distance(fk.end_effector, target.position)
        round_clamped: list[str] = []
        round_events_before = len(events)

        for joint in order:
            fk = forward_kinematics(scene, angles, end_effector_bone=end_effector_bone)
            joint_position = fk.joint_positions[joint]
            end_delta = _xy(fk.end_effector) - _xy(joint_position)
            target_delta = _target_xy(target.position) - _xy(joint_position)
            end_distance = float(np.linalg.norm(end_delta))
            target_distance = float(np.linalg.norm(target_delta))
            if end_distance <= 1e-12 or target_distance <= 1e-12:
                continue

            current_direction = math.atan2(end_delta[1], end_delta[0])
            desired_direction = math.atan2(target_delta[1], target_delta[0])
            increment = wrap_angle(desired_direction - current_direction)
            if abs(increment) <= 1e-14:
                continue

            bone = scene.bones[joint]
            attempted = angles[joint] + increment
            applied, excess = clamp_angle(attempted, bone.angle_min, bone.angle_max)
            angles[joint] = applied
            if excess > 0.0:
                bound = "lower" if applied == bone.angle_min else "upper"
                event = ClampEvent(
                    iteration=iterations,
                    joint=joint,
                    attempted_angle=attempted,
                    applied_angle=applied,
                    excess=excess,
                    bound=bound,
                )
                events.append(event)
                round_clamped.append(joint)

        fk = forward_kinematics(scene, angles, end_effector_bone=end_effector_bone)
        error_after = distance(fk.end_effector, target.position)
        if error_after <= tolerance:
            converged = True
            status = "converged"
            break

        all_clamped = len(round_clamped) == len(order)
        no_progress = error_before - error_after <= 1e-12
        if all_clamped and no_progress:
            status = "E_SOLVE"
            failure_joint = _choose_failure_joint(order, events[round_events_before:])
            failure = {
                "code": "E_SOLVE",
                "target_id": target.id,
                "joint": failure_joint,
                "residual_error": error_after,
                "iterations": iterations,
                "reason": "all_joints_clamped_and_no_progress",
            }
            break

    if not converged and status != "E_SOLVE":
        status = "E_SOLVE"
        failure_joint = _choose_failure_joint(order, events)
        failure = {
            "code": "E_SOLVE",
            "target_id": target.id,
            "joint": failure_joint,
            "residual_error": distance(fk.end_effector, target.position),
            "iterations": iterations,
            "reason": "iteration_limit",
        }

    final_angles = {name: float(angles[name]) for name in scene.order}
    final_fk = forward_kinematics(
        scene,
        final_angles,
        end_effector_bone=end_effector_bone,
    )
    final_error = distance(final_fk.end_effector, target.position)
    boundary_entries = _out_of_bounds(scene, final_angles, active_joints, events)
    max_reach = None
    if status != "converged" and compute_reachability:
        max_reach = _straight_reach_boundary(scene, target, active_joints)

    return TargetSolution(
        target_id=target.id,
        target_position=target.position.astype(float, copy=True),
        end_effector_bone=end_effector_bone,
        active_joints=active_joints,
        reused_joints=reused,
        initial_angles=dict(baseline),
        initial_end_effector=initial_end,
        initial_error=initial_error,
        final_angles=final_angles,
        final_end_effector=final_fk.end_effector.copy(),
        position_error=final_error,
        tolerance=tolerance,
        converged=converged,
        status=status,
        iterations=iterations,
        clamp_events=events,
        out_of_bounds=boundary_entries,
        failure=failure,
        max_reach=max_reach,
    )


def solve_scene_targets(
    scene: Scene,
    *,
    initial_angles: dict[str, float] | None = None,
) -> SceneSolveResult:
    solutions: list[TargetSolution] = []
    code: str | None = None
    for target in scene.targets:
        solution = solve_target(scene, target, initial_angles=initial_angles)
        solutions.append(solution)
        if not solution.converged:
            code = "E_SOLVE"
    return SceneSolveResult(solutions=solutions, code=code)
