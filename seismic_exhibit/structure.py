from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .models import Building, TimeConfig


@dataclass
class IntegrationState:
    displacement: np.ndarray
    velocity: np.ndarray
    acceleration: np.ndarray


@dataclass
class StructureResult:
    time: np.ndarray
    displacements: np.ndarray
    velocities: np.ndarray
    accelerations: np.ndarray
    story_drifts: np.ndarray
    drift_angles: np.ndarray
    modes: dict[str, Any]
    rayleigh: dict[str, float]
    response_start_time: float | None
    first_excitation_sample_time: float | None
    first_nonzero_response_time: float | None
    wavefront_base_arrival: float
    onset_offset: float | None
    onset_within_tolerance: bool
    pre_onset_response_max_abs: float
    diagnostics: tuple[dict[str, Any], ...]
    state_at_end: IntegrationState
    computed_from_index: int


def _system_matrices(building: Building) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    masses = np.array([floor.mass for floor in building.floors], dtype=float)
    stiffnesses = np.array([floor.story_stiffness for floor in building.floors], dtype=float)
    count = len(masses)
    mass = np.diag(masses)
    stiffness = np.zeros((count, count), dtype=float)
    for index in range(count):
        stiffness[index, index] += stiffnesses[index]
        if index + 1 < count:
            stiffness[index, index] += stiffnesses[index + 1]
            stiffness[index, index + 1] -= stiffnesses[index + 1]
            stiffness[index + 1, index] -= stiffnesses[index + 1]
    return mass, stiffness, masses


def modal_properties(building: Building) -> tuple[dict[str, Any], dict[str, float]]:
    mass, stiffness, masses = _system_matrices(building)
    inverse_sqrt_mass = np.diag(1.0 / np.sqrt(masses))
    symmetric = inverse_sqrt_mass @ stiffness @ inverse_sqrt_mass
    eigenvalues, eigenvectors_reduced = np.linalg.eigh(symmetric)
    eigenvalues = np.maximum(eigenvalues, 0.0)
    omega = np.sqrt(eigenvalues)
    eigenvectors = inverse_sqrt_mass @ eigenvectors_reduced
    for column in range(eigenvectors.shape[1]):
        maximum = np.max(np.abs(eigenvectors[:, column]))
        if maximum > 0:
            eigenvectors[:, column] /= maximum

    zeta = float(building.damping_ratio)
    if len(omega) == 1:
        alpha = 2.0 * zeta * float(omega[0])
        beta = 0.0
    else:
        omega_1 = max(float(omega[0]), 1e-12)
        omega_2 = max(float(omega[1]), 1e-12)
        alpha = 2.0 * zeta * omega_1 * omega_2 / (omega_1 + omega_2)
        beta = 2.0 * zeta / (omega_1 + omega_2)

    mode_data = {
        "angular_frequencies": omega.tolist(),
        "frequencies_hz": (omega / (2.0 * np.pi)).tolist(),
        "mode_shapes": eigenvectors.tolist(),
        "assumed_damping_ratio": zeta,
    }
    return mode_data, {"alpha": float(alpha), "beta": float(beta)}


def _damping_matrix(mass: np.ndarray, stiffness: np.ndarray, rayleigh: dict[str, float]) -> np.ndarray:
    return rayleigh["alpha"] * mass + rayleigh["beta"] * stiffness


def _newmark_matrices(
    mass: np.ndarray,
    stiffness: np.ndarray,
    damping: np.ndarray,
    dt: float,
) -> tuple[np.ndarray, np.ndarray]:
    gamma = 0.5
    beta = 0.25
    effective = (
        stiffness
        + gamma / (beta * dt) * damping
        + 1.0 / (beta * dt * dt) * mass
    )
    return np.linalg.inv(effective), effective


def _initial_acceleration(
    mass: np.ndarray,
    stiffness: np.ndarray,
    damping: np.ndarray,
    displacement: np.ndarray,
    velocity: np.ndarray,
    ground_acceleration: float,
) -> np.ndarray:
    force = -mass @ np.ones(mass.shape[0]) * ground_acceleration
    force -= stiffness @ displacement
    force -= damping @ velocity
    return np.linalg.solve(mass, force)


def integrate_structure(
    building: Building,
    time_config: TimeConfig,
    base_acceleration: np.ndarray,
    *,
    base_arrival: float,
    previous: StructureResult | None = None,
    start_index: int = 0,
) -> StructureResult:
    time = np.asarray(list(time_config.axis()), dtype=float)
    acceleration_input = np.asarray(base_acceleration, dtype=float)
    if acceleration_input.shape != time.shape:
        raise ValueError("base acceleration length does not match integration time axis")
    count = len(building.floors)
    dt = time_config.dt_effective
    mass, stiffness, masses = _system_matrices(building)
    modes, rayleigh = modal_properties(building)
    damping = _damping_matrix(mass, stiffness, rayleigh)
    effective_inverse, _ = _newmark_matrices(mass, stiffness, damping, dt)
    gamma = 0.5
    beta = 0.25

    if previous is not None and 0 < start_index <= len(time):
        displacements = previous.displacements.copy()
        velocities = previous.velocities.copy()
        accelerations = previous.accelerations.copy()
        prior_step = start_index - 1
        if prior_step < 0:
            raise ValueError("start_index must be at least 1 when resuming")
        u = displacements[:, prior_step].copy()
        v = velocities[:, prior_step].copy()
        a = accelerations[:, prior_step].copy()
        computed_from = start_index
    else:
        displacements = np.zeros((count, time.size), dtype=float)
        velocities = np.zeros((count, time.size), dtype=float)
        accelerations = np.zeros((count, time.size), dtype=float)
        u = np.zeros(count)
        v = np.zeros(count)
        a = _initial_acceleration(mass, stiffness, damping, u, v, acceleration_input[0])
        displacements[:, 0] = u
        velocities[:, 0] = v
        accelerations[:, 0] = a
        start_index = 0
        computed_from = 0

    loop_start = max(0, start_index - 1) if previous is not None and start_index > 0 else start_index
    for index in range(loop_start, time.size - 1):
        u, v, a = _newmark_step(
            u,
            v,
            a,
            acceleration_input[index],
            acceleration_input[index + 1],
            dt,
            mass,
            damping,
            effective_inverse,
            gamma,
            beta,
        )
        displacements[:, index + 1] = u
        velocities[:, index + 1] = v
        accelerations[:, index + 1] = a

    # Enforce exact zero before the first non-zero forcing sample. Newmark's
    # zero-state step is already exact; this guard makes the invariant explicit.
    active_indices = np.flatnonzero(acceleration_input != 0.0)
    first_force_index = int(active_indices[0]) if active_indices.size else None
    if first_force_index is not None and first_force_index > 0:
        displacements[:, :first_force_index] = 0.0

    story_heights = np.array([floor.story_height for floor in building.floors], dtype=float)
    story_drifts = np.empty_like(displacements)
    story_drifts[0] = displacements[0]
    if count > 1:
        story_drifts[1:] = displacements[1:] - displacements[:-1]
    drift_angles = story_drifts / story_heights[:, None]

    nonzero_response = np.any(np.abs(drift_angles) > 1e-14, axis=0)
    first_nonzero_index = int(np.flatnonzero(nonzero_response)[0]) if np.any(nonzero_response) else None
    first_excitation_time = float(time[first_force_index]) if first_force_index is not None else None
    first_nonzero_time = float(time[first_nonzero_index]) if first_nonzero_index is not None else None
    if first_excitation_time is None:
        response_start_time = None
        onset_offset = None
        within_tolerance = False
        pre_onset_max = 0.0
    else:
        response_start_time = float(base_arrival)
        onset_offset = abs(first_excitation_time - float(base_arrival))
        within_tolerance = onset_offset <= time_config.alignment_tolerance + 1e-12
        pre_onset_max = (
            float(np.max(np.abs(drift_angles[:, :first_force_index])))
            if first_force_index > 0
            else 0.0
        )

    diagnostics: list[dict[str, Any]] = []
    if base_arrival > time[-1] + 1e-12:
        diagnostics.append(
            {
                "code": "BASE_ARRIVAL_OUTSIDE_INTEGRATION",
                "severity": "warning",
                "message": "波前首次抵达基础的时刻在积分区间之后，结构响应时程为零",
                "base_arrival": float(base_arrival),
                "integration_end": float(time[-1]),
                "attribution": "travel_time",
            }
        )
    elif not within_tolerance:
        diagnostics.append(
            {
                "code": "STRUCTURE_ONSET_MISMATCH",
                "severity": "error",
                "message": "结构响应起始采样时刻与波前抵达基础时刻偏差超出容差",
                "base_arrival": float(base_arrival),
                "first_excitation_sample_time": first_excitation_time,
                "offset": onset_offset,
                "tolerance": float(time_config.alignment_tolerance),
                "attribution": "base_arrival_quantization_or_amplification",
            }
        )
    if pre_onset_max > 1e-14:
        diagnostics.append(
            {
                "code": "STRUCTURE_RESPONSE_PRE_ONSET_LEAK",
                "severity": "error",
                "message": "基础运动到达前出现了非零结构响应",
                "pre_onset_response_max_abs": pre_onset_max,
                "attribution": "amplification_or_integration_initial_state",
            }
        )
    if first_nonzero_index is not None and first_force_index is not None and first_nonzero_index < first_force_index:
        diagnostics.append(
            {
                "code": "STRUCTURE_RESPONSE_EARLY_START",
                "severity": "error",
                "message": "结构响应早于基础输入开始",
                "first_nonzero_response_time": first_nonzero_time,
                "first_excitation_time": first_excitation_time,
                "attribution": "integration",
            }
        )

    return StructureResult(
        time=time,
        displacements=displacements,
        velocities=velocities,
        accelerations=accelerations,
        story_drifts=story_drifts,
        drift_angles=drift_angles,
        modes=modes,
        rayleigh=rayleigh,
        response_start_time=response_start_time,
        first_excitation_sample_time=first_excitation_time,
        first_nonzero_response_time=first_nonzero_time,
        wavefront_base_arrival=float(base_arrival),
        onset_offset=onset_offset,
        onset_within_tolerance=within_tolerance,
        pre_onset_response_max_abs=pre_onset_max,
        diagnostics=tuple(diagnostics),
        state_at_end=IntegrationState(
            displacement=displacements[:, -1].copy(),
            velocity=velocities[:, -1].copy(),
            acceleration=accelerations[:, -1].copy(),
        ),
        computed_from_index=computed_from,
    )


def _newmark_step(
    u: np.ndarray,
    v: np.ndarray,
    a: np.ndarray,
    ground_acceleration_current: float,
    ground_acceleration_next: float,
    dt: float,
    mass: np.ndarray,
    damping: np.ndarray,
    effective_inverse: np.ndarray,
    gamma: float,
    beta: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    count = mass.shape[0]
    force_next = -mass @ np.ones(count) * ground_acceleration_next
    rhs = force_next.copy()
    rhs += mass @ (
        u / (beta * dt * dt)
        + v / (beta * dt)
        + (1.0 / (2.0 * beta) - 1.0) * a
    )
    rhs += damping @ (
        gamma / (beta * dt) * u
        + (gamma / beta - 1.0) * v
        + dt * (gamma / (2.0 * beta) - 1.0) * a
    )
    u_next = effective_inverse @ rhs
    a_next = (
        (u_next - u) / (beta * dt * dt)
        - v / (beta * dt)
        - (1.0 / (2.0 * beta) - 1.0) * a
    )
    v_next = v + dt * ((1.0 - gamma) * a + gamma * a_next)
    return u_next, v_next, a_next


def interpolation_at_time(time: np.ndarray, values: np.ndarray, target: float) -> np.ndarray:
    if target < time[0] - 1e-12 or target > time[-1] + 1e-12:
        raise ValueError("target time outside integration interval")
    return np.array([float(np.interp(target, time, row)) for row in values])
