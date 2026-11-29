from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .model import Operation, Project
from .train import TrainSolution, solve_train, train_analysis


_TAU = 2.0 * math.pi
_EPS = 1.0e-12


@dataclass
class _Runtime:
    mainspring_turns: float
    oscillating: bool
    phase_rad: float
    axis_angles_rad: dict[str, float]
    escape_release_angle_rad: float = 0.0
    release_index: int = 0


@dataclass
class _MotionContext:
    actual: TrainSolution
    design: TrainSolution
    gear_only: TrainSolution


def simulate_project(
    project: Project,
    *,
    solution: TrainSolution | None = None,
) -> dict[str, Any]:
    actual_solution = solution or solve_train(project)
    design_solution = solve_train(
        project,
        ratio_overrides={
            mesh_id: mesh.design_ratio
            for mesh_id, mesh in project.meshes.items()
        },
        escapement=project.design_reference.escapement,
    )
    gear_only_solution = solve_train(
        project,
        escapement=project.design_reference.escapement,
    )
    context = _MotionContext(
        actual=actual_solution,
        design=design_solution,
        gear_only=gear_only_solution,
    )
    state = _Runtime(
        mainspring_turns=project.timeline.initial_state.mainspring_turns,
        oscillating=project.timeline.initial_state.oscillating,
        phase_rad=_wrap_rad(project.timeline.initial_state.oscillator_phase_rad),
        axis_angles_rad={
            axis_id: axis.initial_angle_rad
            for axis_id, axis in project.axes.items()
        },
    )

    hands_by_axis: dict[str, list[Any]] = {}
    for hand in project.hands:
        hands_by_axis.setdefault(hand.axis_id, []).append(hand)

    elapsed_s = 0.0
    segment_outputs: list[dict[str, Any]] = []
    all_release_records: list[dict[str, Any]] = []
    operation_log: list[dict[str, Any]] = []

    for segment in project.timeline.segments:
        start_s = elapsed_s
        applied_operations: list[dict[str, Any]] = []
        for operation in segment.operations:
            record = _apply_operation(
                operation,
                state,
                context.actual,
                project,
            )
            applied_operations.append(record)
            operation_log.append(record)

        running = state.oscillating and state.mainspring_turns > _EPS
        phase_start = _wrap_rad(state.phase_rad)
        if running:
            releases = _release_events(
                project,
                state,
                segment_id=segment.id,
                start_s=start_s,
                duration_s=segment.duration_s,
            )
        else:
            releases = []
        all_release_records.extend(releases)

        axis_before = dict(state.axis_angles_rad)
        axis_after: dict[str, float] = {}
        active_run_duration = segment.duration_s if running else 0.0
        for axis_id, train_axis in actual_solution.axes.items():
            speed_rpm = train_axis.speed_rpm if running else 0.0
            delta_rad = math.radians(speed_rpm * 6.0 * segment.duration_s)
            new_angle = axis_before[axis_id] + delta_rad
            axis_after[axis_id] = new_angle

        state.axis_angles_rad = axis_after
        if running:
            state.phase_rad = _wrap_rad(
                phase_start
                + _TAU
                * (segment.duration_s / project.escapement.period_s)
            )
        phase_end = _wrap_rad(state.phase_rad)
        elapsed_s += segment.duration_s

        axis_output: dict[str, Any] = {}
        segment_hands: dict[str, Any] = {}
        for axis_id in actual_solution.axis_order:
            train_axis = actual_solution.axes[axis_id]
            axis = project.axes[axis_id]
            speed_rpm = train_axis.speed_rpm if running else 0.0
            hand_angles: dict[str, float] = {}
            for hand in hands_by_axis.get(axis_id, []):
                hand_angle_deg = _wrap_deg(
                    math.degrees(axis_after[axis_id] + hand.offset_angle_rad)
                )
                hand_angles[hand.id] = hand_angle_deg
                segment_hands[hand.id] = {
                    "name": hand.name,
                    "axis_id": axis_id,
                    "angle_deg": hand_angle_deg,
                    "cumulative_axis_angle_deg": _clean_deg(
                        math.degrees(axis_after[axis_id])
                    ),
                    "delta_deg": _clean_deg(
                        math.degrees(axis_after[axis_id] - axis_before[axis_id])
                    ),
                }
            axis_output[axis_id] = {
                "id": axis_id,
                "label": axis.label,
                "speed_rpm": _clean(speed_rpm),
                "direction_sign": train_axis.direction_sign,
                "motion_direction": (
                    _direction_label(train_axis.direction_sign)
                    if running and abs(speed_rpm) > _EPS
                    else "STATIONARY"
                ),
                "angle_before_deg": _clean_deg(
                    math.degrees(axis_before[axis_id])
                ),
                "angle_after_deg": _clean_deg(
                    math.degrees(axis_after[axis_id])
                ),
                "hand_angles_deg": hand_angles,
            }

        segment_output = {
            "segment_id": segment.id,
            "sequence": segment.sequence,
            "label": segment.label,
            "start_s": _clean(start_s),
            "end_s": _clean(elapsed_s),
            "duration_s": _clean(segment.duration_s),
            "operations": applied_operations,
            "state": {
                "running": running,
                "mainspring_turns": _clean(state.mainspring_turns),
                "power_available": state.mainspring_turns > _EPS,
                "oscillation_enabled": state.oscillating,
                "oscillator_phase_start_deg": _clean_deg(
                    math.degrees(phase_start)
                ),
                "oscillator_phase_end_deg": _clean_deg(
                    math.degrees(phase_end)
                ),
            },
            "active_run_duration_s": _clean(active_run_duration),
            "axes": axis_output,
            "hands": segment_hands,
            "release_count": len(releases),
            "release_records": releases,
            "deviation": _cause_allocation(
                project,
                context,
                segment.duration_s,
                running,
            ),
        }
        segment_outputs.append(segment_output)

    actual_train = train_analysis(project, actual_solution)
    design_train = train_analysis(project, design_solution)
    return {
        "schema_version": "1.0",
        "project_id": project.id,
        "project_name": project.name,
        "mode": "actual",
        "units": {
            "input": project.units.as_dict(),
            "normalized_internal": {
                "length": "m",
                "angle": "rad",
                "inertia": "kg*m^2",
                "stiffness": "N*m/rad",
                "time": "s",
                "angular_speed": "rad/s",
            },
            "output": {
                "length": "mm",
                "angle": "deg",
                "angular_speed": "rpm",
                "time": "s",
                "inertia": "kg*m^2",
                "stiffness": "N*m/rad",
                "ratio": "dimensionless",
            },
        },
        "train_analysis": actual_train,
        "design_train_analysis": design_train,
        "escapement_model": {
            "id": project.escapement.id,
            "axis_id": project.escapement.axis_id,
            "method": "T = 2*pi*sqrt(I/k)",
            "inertia_kg_m2": _clean(project.escapement.inertia_kg_m2),
            "stiffness_Nm_per_rad": _clean(
                project.escapement.stiffness_nm_per_rad
            ),
            "period_s": _clean(project.escapement.period_s),
            "releases_per_period": project.escapement.releases_per_period,
            "releases_per_second": _clean(
                project.escapement.releases_per_second
            ),
            "release_phases_deg": [
                _clean_deg(math.degrees(phase))
                for phase in project.escapement.release_phases_rad
            ],
            "wheel_step_deg": _clean_deg(
                math.degrees(project.escapement.wheel_step_rad)
            ),
        },
        "deviation_model": {
            "metric": "timekeeping_axis_advance_deg",
            "timekeeping_axis_id": project.design_reference.timekeeping_axis_id,
            "allocation_order": [
                "gear_ratio_mismatch",
                "escapement_parameter",
            ],
            "closure_rule": (
                "gear contribution uses design escapement with actual tooth "
                "ratios; escapement contribution is total minus gear contribution"
            ),
        },
        "timeline": {
            "initial_state": {
                "mainspring_turns": project.timeline.initial_state.mainspring_turns,
                "oscillating": project.timeline.initial_state.oscillating,
                "oscillator_phase_deg": _clean_deg(
                    math.degrees(
                        project.timeline.initial_state.oscillator_phase_rad
                    )
                ),
                "timekeeping_axis_id": project.design_reference.timekeeping_axis_id,
            },
            "segments": [
                {
                    "segment_id": segment.id,
                    "sequence": segment.sequence,
                    "duration_s": segment.duration_s,
                    "operations": [
                        operation.id for operation in segment.operations
                    ],
                }
                for segment in project.timeline.segments
            ],
        },
        "segments": segment_outputs,
        "operation_log": operation_log,
        "release_records": all_release_records,
    }


def _apply_operation(
    operation: Operation,
    state: _Runtime,
    solution: TrainSolution,
    project: Project,
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "id": operation.id,
        "sequence": operation.sequence,
        "segment_id": operation.segment_id,
        "type": operation.type,
    }
    if operation.type == "wind":
        before = state.mainspring_turns
        amount = float(operation.amount_turns or 0.0)
        state.mainspring_turns += amount
        record.update(
            {
                "amount_turns": _clean(amount),
                "turns_before": _clean(before),
                "turns_after": _clean(state.mainspring_turns),
            }
        )
        return record

    if operation.type in {"start_oscillation", "stop_oscillation", "set_oscillation"}:
        before = state.oscillating
        enabled = (
            operation.enabled
            if operation.type == "set_oscillation"
            else operation.type == "start_oscillation"
        )
        phase_reset = bool(enabled and not before)
        if phase_reset:
            state.phase_rad = 0.0
        state.oscillating = bool(enabled)
        record.update(
            {
                "oscillating_before": before,
                "oscillating_after": state.oscillating,
                "oscillator_phase_reset": phase_reset,
            }
        )
        return record

    if operation.type == "set_hands":
        target_axis_id = operation.target_axis_id
        target_angle_rad = float(operation.target_angle_rad or 0.0)
        if target_axis_id is None or target_axis_id not in state.axis_angles_rad:
            raise ValueError(f"unknown set_hands target axis: {target_axis_id}")
        current_angle_rad = state.axis_angles_rad[target_axis_id]
        delta_target_rad = _shortest_delta_rad(current_angle_rad, target_angle_rad)
        target_ratio = solution.axes[target_axis_id].cumulative_ratio
        if math.isclose(target_ratio, 0.0, abs_tol=1e-15):
            raise ValueError("set_hands target has zero cumulative ratio")
        root_delta_rad = delta_target_rad / target_ratio

        theoretical_positions: dict[str, float] = {}
        differences: dict[str, float] = {}
        before_positions: dict[str, float] = {}
        for axis_id, axis_state in solution.axes.items():
            before = state.axis_angles_rad[axis_id]
            delta = root_delta_rad * axis_state.cumulative_ratio
            after = before + delta
            state.axis_angles_rad[axis_id] = after
            theoretical_positions[axis_id] = _clean_deg(math.degrees(after))
            differences[axis_id] = _clean(math.degrees(delta))
            before_positions[axis_id] = _clean_deg(math.degrees(before))

        record.update(
            {
                "target_axis_id": target_axis_id,
                "target_angle_deg": _clean_deg(math.degrees(target_angle_rad)),
                "current_angle_before_deg": _clean_deg(
                    math.degrees(current_angle_rad)
                ),
                "applied_delta_deg": _clean_deg(math.degrees(delta_target_rad)),
                "root_equivalent_delta_deg": _clean_deg(
                    math.degrees(root_delta_rad)
                ),
                "positions_before_deg": before_positions,
                "theoretical_positions_deg": theoretical_positions,
                "differences_from_current_deg": differences,
            }
        )
        return record

    raise ValueError(f"unsupported operation: {operation.type}")


def _release_events(
    project: Project,
    state: _Runtime,
    *,
    segment_id: str,
    start_s: float,
    duration_s: float,
) -> list[dict[str, Any]]:
    escapement = project.escapement
    period_s = escapement.period_s
    phase_start_deg = math.degrees(state.phase_rad) % 360.0
    rate_deg_s = 360.0 / period_s
    event_rows: list[tuple[float, float]] = []
    for phase_rad in escapement.release_phases_rad:
        target_deg = math.degrees(phase_rad) % 360.0
        advance_deg = (target_deg - phase_start_deg) % 360.0
        first_t = advance_deg / rate_deg_s
        if first_t < 1.0e-10:
            first_t += period_s
        if first_t > duration_s + 1.0e-10:
            continue
        max_cycles = int(
            math.floor((duration_s - first_t) / period_s + 1.0e-10)
        )
        cycles = np.arange(max_cycles + 1, dtype=np.float64)
        times = first_t + cycles * period_s
        times = times[times <= duration_s + 1.0e-10]
        for local_time in times:
            event_rows.append((float(local_time), target_deg))

    event_rows.sort(key=lambda item: (item[0], item[1]))
    records: list[dict[str, Any]] = []
    for local_time, phase_deg in event_rows:
        state.release_index += 1
        before_deg = math.degrees(state.escape_release_angle_rad)
        state.escape_release_angle_rad += escapement.wheel_step_rad
        after_deg = math.degrees(state.escape_release_angle_rad)
        records.append(
            {
                "release_index": state.release_index,
                "segment_id": segment_id,
                "time_s": _clean(start_s + local_time),
                "segment_time_s": _clean(local_time),
                "phase_deg": _clean_deg(phase_deg),
                "wheel_step_deg": _clean_deg(
                    math.degrees(escapement.wheel_step_rad)
                ),
                "escape_wheel_angle_before_deg": _clean_deg(before_deg),
                "escape_wheel_angle_after_deg": _clean_deg(after_deg),
            }
        )
    return records


def _cause_allocation(
    project: Project,
    context: _MotionContext,
    duration_s: float,
    running: bool,
) -> dict[str, Any]:
    axis_id = project.design_reference.timekeeping_axis_id
    actual_speed = context.actual.axes[axis_id].speed_rpm
    design_speed = context.design.axes[axis_id].speed_rpm
    gear_only_speed = context.gear_only.axes[axis_id].speed_rpm
    active_duration = duration_s if running else 0.0
    actual_advance = actual_speed * 6.0 * active_duration
    design_advance = design_speed * 6.0 * active_duration
    gear_only_advance = gear_only_speed * 6.0 * active_duration
    total = actual_advance - design_advance
    gear_amount = gear_only_advance - design_advance
    total_output = _clean(total)
    gear_output = _clean(gear_amount)
    escapement_output = _clean(total_output - gear_output)

    contributions = [
        {
            "label": "gear_ratio_mismatch",
            "amount_deg": gear_output,
            "definition": "actual tooth ratios at design escapement versus all-design train",
        },
        {
            "label": "escapement_parameter",
            "amount_deg": escapement_output,
            "definition": (
                "actual escapement at actual tooth ratios versus "
                "design escapement at actual tooth ratios"
            ),
        },
    ]
    ranking = sorted(
        contributions,
        key=lambda item: (abs(item["amount_deg"]), item["label"]),
        reverse=True,
    )
    for rank, item in enumerate(ranking, start=1):
        item["rank"] = rank
        item["share_of_absolute_deviation"] = (
            _clean(abs(item["amount_deg"]) / abs(total_output))
            if abs(total_output) > 1e-12
            else 0.0
        )
    contribution_sum = sum(item["amount_deg"] for item in contributions)
    closure_error = total_output - contribution_sum
    return {
        "metric": "timekeeping_axis_advance_deg",
        "axis_id": axis_id,
        "active_run_duration_s": _clean(active_duration),
        "actual_advance_deg": _clean(actual_advance),
        "design_advance_deg": _clean(design_advance),
        "observable_deviation_deg": total_output,
        "is_deviation_segment": abs(total) > 1e-9,
        "cause_ranking": ranking,
        "allocation_sum_deg": _clean(contribution_sum),
        "closure_error_deg": _clean(closure_error),
        "closed": math.isclose(
            total_output,
            contribution_sum,
            rel_tol=1e-9,
            abs_tol=1e-8,
        ),
    }


def _shortest_delta_rad(current: float, target: float) -> float:
    delta = (target - current) % _TAU
    if delta > math.pi:
        delta -= _TAU
    if math.isclose(delta, -math.pi, abs_tol=1e-12):
        delta = math.pi
    return delta


def _wrap_rad(value: float) -> float:
    return value % _TAU


def _wrap_deg(value: float) -> float:
    result = value % 360.0
    if math.isclose(result, 360.0, abs_tol=1e-10):
        return 0.0
    return result


def _clean_deg(value: float) -> float:
    wrapped = _wrap_deg(value)
    if math.isclose(wrapped, 0.0, abs_tol=1e-9):
        return 0.0
    return _clean(wrapped)


def _clean(value: float) -> float:
    if abs(value) < 5e-14:
        value = 0.0
    return float(f"{value:.12g}")


def _direction_label(sign: int) -> str:
    if sign > 0:
        return "CCW"
    if sign < 0:
        return "CW"
    return "STATIONARY"
