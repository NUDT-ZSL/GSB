"""Cyclic coordinate descent (CCD) with joint-limit clamping.

Each sweep visits fold lines in root-to-leaf chain order.  For one joint all
other angles are held fixed; every target whose facet descends from the joint
contributes a single-axis rotation least-squares observation.  The closed
form optimum is the phase of ``sum(z_target * conj(z_actual))`` in the plane
perpendicular to the crease axis, then box-clamped to the joint range.

The solver is deterministic: fixed traversal order, fixed floating-point
operation order, no randomness.  ``active_joint_ids`` restricts updates to a
facet's ancestor chain so requirement-7 local re-solves share exactly the
same update trajectory as the corresponding joints in a full re-solve when
the warm start is identical.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .geometry3d import (
    angle_rad_to_deg,
    clamp,
    invert_rigid,
    apply_transform,
)
from .kinematics import evaluate_targets, forward_kinematics, max_target_error
from .topology import Topology


@dataclass
class SolveResult:
    angles_deg: dict[str, float]
    joint_records: list[dict[str, Any]]
    target_errors: list[dict[str, Any]]
    max_error_mm: float
    rms_error_mm: float
    sweeps: int
    converged: bool
    stop_reason: str
    active_joint_ids: list[str]
    error_history: list[float] = field(default_factory=list)

    def to_report(self) -> dict[str, Any]:
        return {
            "converged": self.converged,
            "stop_reason": self.stop_reason,
            "sweeps": self.sweeps,
            "max_target_error_mm": self.max_error_mm,
            "rms_target_error_mm": self.rms_error_mm,
            "active_joint_ids": self.active_joint_ids,
            "angles_deg": {k: float(v) for k, v in self.angles_deg.items()},
            "joints": self.joint_records,
            "target_errors": self.target_errors,
            "error_history": [float(v) for v in self.error_history],
        }


def _perpendicular_basis(axis: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    reference = np.array([0.0, 0.0, 1.0])
    if abs(float(np.dot(axis, reference))) > 0.9:
        reference = np.array([1.0, 0.0, 0.0])
    e1 = np.cross(axis, reference)
    e1 /= np.linalg.norm(e1)
    e2 = np.cross(axis, e1)
    e2 /= np.linalg.norm(e2)
    return e1, e2


def _joint_optimal_angle(
    topology: Topology,
    joint,
    angles_deg: dict[str, float],
    observations: list[dict[str, Any]],
) -> float | None:
    """Closed-form unconstrained optimal angle (radians) for one joint."""
    axis_point = joint.axis_point
    axis = joint.axis_dir
    e1, e2 = _perpendicular_basis(axis)

    sum_re = 0.0
    sum_im = 0.0
    used = 0
    for observation in observations:
        facet_id = observation["facet_id"]
        vertex_id = observation["vertex_id"]
        requested = observation["requested_mm"]
        chain = topology.facet_ancestors[facet_id]
        if joint.fold_id not in chain:
            continue
        position_in_chain = chain.index(joint.fold_id)

        prefix = np.eye(4)
        for fold_id in chain[:position_in_chain]:
            prefix = prefix @ _joint_matrix(
                topology.fold_by_id[fold_id], angles_deg[fold_id]
            )

        suffix = np.eye(4)
        for fold_id in chain[position_in_chain + 1 :]:
            suffix = suffix @ _joint_matrix(topology.fold_by_id[fold_id], angles_deg[fold_id])

        facet_index = topology.facet_index_by_id[facet_id]
        facet_vertex_ids = [str(v) for v in topology.dataset["facets"][facet_index]["vertices"]]
        net_point = topology.vertex_xyz[vertex_id]
        if vertex_id not in facet_vertex_ids:
            continue

        q = apply_transform(suffix, net_point[None, :])[0]
        target_world = np.asarray(requested, dtype=np.float64)
        r = apply_transform(invert_rigid(prefix), target_world[None, :])[0]

        q_rel = q - axis_point
        r_rel = r - axis_point
        q_perp = q_rel - axis * float(np.dot(axis, q_rel))
        r_perp = r_rel - axis * float(np.dot(axis, r_rel))

        xq, yq = float(np.dot(q_perp, e1)), float(np.dot(q_perp, e2))
        xr, yr = float(np.dot(r_perp, e1)), float(np.dot(r_perp, e2))
        sum_re += xr * xq + yr * yq
        sum_im += yr * xq - xr * yq
        used += 1

    if used == 0:
        return None
    magnitude = np.hypot(sum_re, sum_im)
    if magnitude < 1e-18:
        return None
    return float(np.arctan2(sum_im, sum_re))


def _joint_matrix(joint, angle_deg: float) -> np.ndarray:
    from .kinematics import joint_transform

    return joint_transform(joint, angle_deg)


def solve_fold_angles(
    topology: Topology,
    targets: list[dict[str, Any]],
    solver_config: dict[str, Any],
    *,
    active_joint_ids: list[str] | set[str] | None = None,
    init_angles_deg: dict[str, float] | None = None,
) -> SolveResult:
    max_sweeps = int(solver_config.get("max_sweeps", 800))
    tol_distance = float(solver_config.get("tol_distance_mm", 1e-8))
    tol_angle_deg = float(solver_config.get("tol_angle_deg", 1e-12))
    init_default = float(solver_config.get("init_angle_deg", 0.0))
    stationary_window = int(solver_config.get("convergence_window", 20))
    bound_eps_deg = 1e-10

    all_ids = topology.chain_order
    if active_joint_ids is None:
        active = set(all_ids)
    else:
        active = {str(joint_id) for joint_id in active_joint_ids}
        unknown = active - set(all_ids)
        if unknown:
            raise KeyError(f"active joint ids not in chain: {sorted(unknown)}")

    angles: dict[str, float] = {}
    clamp_counts: dict[str, int] = {lid: 0 for lid in all_ids}
    last_delta: dict[str, float] = {lid: 0.0 for lid in all_ids}
    bound_side: dict[str, str | None] = {lid: None for lid in all_ids}
    init_clamped: set[str] = set()

    for joint in topology.folds:
        initial = init_default
        if init_angles_deg is not None and joint.fold_id in init_angles_deg:
            initial = float(init_angles_deg[joint.fold_id])
        lower, upper = joint.min_deg, joint.max_deg
        clamped_initial = clamp(initial, lower, upper)
        if abs(clamped_initial - initial) > 1e-12:
            init_clamped.add(joint.fold_id)
            clamp_counts[joint.fold_id] += 1
            bound_side[joint.fold_id] = "lower" if initial < lower else "upper"
        angles[joint.fold_id] = clamped_initial

    observations = [
        {
            "target_id": str(target["id"]),
            "facet_id": str(target["facet"]),
            "vertex_id": str(target["vertex"]),
            "requested_mm": [float(x) for x in target["position_mm"]],
        }
        for target in targets
    ]

    history: list[float] = []
    converged = False
    stop_reason = "max_sweeps"
    stationary_streak = 0
    sweeps_done = 0

    for sweep in range(1, max_sweeps + 1):
        sweeps_done = sweep
        sweep_max_delta = 0.0

        for joint in topology.folds:
            lid = joint.fold_id
            if lid not in active:
                continue

            optimal_rad = _joint_optimal_angle(
                topology, joint, angles, observations
            )
            if optimal_rad is None:
                last_delta[lid] = 0.0
                continue

            lower_rad = np.deg2rad(joint.min_deg)
            upper_rad = np.deg2rad(joint.max_deg)
            optimal_deg = angle_rad_to_deg(optimal_rad)
            new_angle = optimal_deg
            side = None
            if optimal_rad < lower_rad - 1e-12:
                new_angle = joint.min_deg
                side = "lower"
            elif optimal_rad > upper_rad + 1e-12:
                new_angle = joint.max_deg
                side = "upper"
            else:
                new_angle = clamp(optimal_deg, joint.min_deg, joint.max_deg)

            if side is not None:
                clamp_counts[lid] += 1
                bound_side[lid] = side

            delta = abs(new_angle - angles[lid])
            last_delta[lid] = delta
            sweep_max_delta = max(sweep_max_delta, delta)
            angles[lid] = float(new_angle)

        pose = forward_kinematics(topology, angles)
        target_results = evaluate_targets(topology, pose, targets)
        max_error = max_target_error(target_results)
        history.append(max_error)

        if max_error <= tol_distance:
            converged = True
            stop_reason = "target_distance_tolerance"
            break

        if sweep_max_delta <= tol_angle_deg:
            stationary_streak += 1
        else:
            stationary_streak = 0
        if stationary_streak >= stationary_window:
            stop_reason = (
                "stationary_with_residual"
                if max_error > tol_distance
                else "target_distance_tolerance"
            )
            if max_error <= tol_distance:
                converged = True
            break

    pose = forward_kinematics(topology, angles)
    target_results = evaluate_targets(topology, pose, targets)
    max_error = max_target_error(target_results)
    rms_error = float(
        np.sqrt(np.mean([item["distance_error_mm"] ** 2 for item in target_results]))
    ) if target_results else 0.0
    if max_error <= tol_distance and not converged:
        converged = True
        stop_reason = "target_distance_tolerance"

    records: list[dict[str, Any]] = []
    for joint in topology.folds:
        lid = joint.fold_id
        final_angle = angles[lid]
        at_lower = abs(final_angle - joint.min_deg) <= bound_eps_deg
        at_upper = abs(final_angle - joint.max_deg) <= bound_eps_deg
        ever_clamped = clamp_counts[lid] > 0
        records.append(
            {
                "chain_index": joint.chain_index,
                "fold_line_id": lid,
                "edge_id": joint.edge_id,
                "parent_facet": joint.parent_facet_id,
                "child_facet": joint.child_facet_id,
                "min_deg": joint.min_deg,
                "max_deg": joint.max_deg,
                "initial_angle_deg": float(
                    (init_angles_deg or {}).get(lid, init_default)
                ),
                "final_angle_deg": float(final_angle),
                "convergence_residual_deg": float(last_delta[lid]),
                "clamp_count": int(clamp_counts[lid]),
                "clamped": bool(ever_clamped or at_lower or at_upper),
                "at_lower_limit": bool(at_lower),
                "at_upper_limit": bool(at_upper),
                "bound_side": bound_side[lid],
                "init_clamped": lid in init_clamped,
                "active_in_solve": lid in active,
            }
        )

    return SolveResult(
        angles_deg=angles,
        joint_records=records,
        target_errors=target_results,
        max_error_mm=float(max_error),
        rms_error_mm=rms_error,
        sweeps=sweeps_done,
        converged=converged,
        stop_reason=stop_reason,
        active_joint_ids=[lid for lid in topology.chain_order if lid in active],
        error_history=history,
    )
