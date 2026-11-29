from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .model import DesignEscapement, Escapement, Mesh, Project


@dataclass(frozen=True)
class AxisTrainState:
    axis_id: str
    label: str
    parent_axis_id: str | None
    branch_id: str | None
    depth: int
    path_meshes: tuple[str, ...]
    cumulative_ratio: float
    absolute_ratio: float
    speed_rpm: float
    direction_sign: int


@dataclass(frozen=True)
class MeshTrainState:
    mesh_id: str
    branch_id: str
    driver_axis_id: str
    driven_axis_id: str
    actual_ratio: float
    design_ratio: float
    signed_ratio: float
    direction_sign: int
    is_mismatch: bool
    absolute_deviation: float
    relative_deviation: float


@dataclass(frozen=True)
class TrainSolution:
    axes: dict[str, AxisTrainState]
    meshes: dict[str, MeshTrainState]
    axis_order: tuple[str, ...]
    root_rpm: float
    escapement_rpm: float
    escapement_period_s: float
    ratio_overrides: dict[str, float]


def solve_train(
    project: Project,
    *,
    ratio_overrides: dict[str, float] | None = None,
    escapement: Escapement | DesignEscapement | None = None,
) -> TrainSolution:
    """Solve a directed gear tree from the escapement anchor back to the root.

    Ratio overrides are positive ratios keyed by mesh id. They are useful for
    the independent design-reference calculation. The direction sign still
    comes from the mesh engagement, so a design ratio cannot silently change
    an external mesh into an internal mesh.
    """

    overrides = dict(ratio_overrides or {})
    active_escapement = escapement or project.escapement
    axis_ids = sorted(project.axes)
    index = {axis_id: position for position, axis_id in enumerate(axis_ids)}
    count = len(axis_ids)
    adjacency = np.zeros((count, count), dtype=np.int8)
    indegree = np.zeros(count, dtype=np.int16)

    meshes_by_driver_axis: dict[str, list[Mesh]] = {
        axis_id: [] for axis_id in axis_ids
    }
    for mesh in project.meshes.values():
        driver_axis = project.gears[mesh.driver_gear_id].axis_id
        driven_axis = project.gears[mesh.driven_gear_id].axis_id
        adjacency[index[driver_axis], index[driven_axis]] = 1
        indegree[index[driven_axis]] += 1
        meshes_by_driver_axis[driver_axis].append(mesh)

    queue = [index[project.root_axis_id]]
    axis_order: list[str] = []
    while queue:
        current = queue.pop(0)
        axis_order.append(axis_ids[current])
        children = np.flatnonzero(adjacency[current]).tolist()
        children.sort(key=lambda child: axis_ids[child])
        queue.extend(children)
    if len(axis_order) != count:
        raise ValueError("validated gear tree did not produce a complete axis order")

    cumulative_ratio = np.zeros(count, dtype=np.float64)
    depth = np.zeros(count, dtype=np.int32)
    parent_index = np.full(count, -1, dtype=np.int32)
    parent_mesh_id: list[str | None] = [None] * count
    path_meshes: list[tuple[str, ...]] = [tuple() for _ in range(count)]
    root_index = index[project.root_axis_id]
    cumulative_ratio[root_index] = 1.0

    mesh_states: dict[str, MeshTrainState] = {}
    for axis_id in axis_order:
        current = index[axis_id]
        for mesh in sorted(
            meshes_by_driver_axis[axis_id], key=lambda item: item.id
        ):
            driver_gear = project.gears[mesh.driver_gear_id]
            driven_gear = project.gears[mesh.driven_gear_id]
            child = index[driven_gear.axis_id]
            actual_ratio = driver_gear.teeth / driven_gear.teeth
            design_or_override = overrides.get(mesh.id)
            ratio_for_solve = (
                design_or_override
                if design_or_override is not None
                else actual_ratio
            )
            signed_ratio = ratio_for_solve * mesh.direction_sign
            cumulative_ratio[child] = cumulative_ratio[current] * signed_ratio
            depth[child] = depth[current] + 1
            parent_index[child] = current
            parent_mesh_id[child] = mesh.id
            path_meshes[child] = path_meshes[current] + (mesh.id,)

            absolute_deviation = actual_ratio - mesh.design_ratio
            relative_deviation = absolute_deviation / mesh.design_ratio
            mesh_states[mesh.id] = MeshTrainState(
                mesh_id=mesh.id,
                branch_id=mesh.branch_id,
                driver_axis_id=driver_gear.axis_id,
                driven_axis_id=driven_gear.axis_id,
                actual_ratio=actual_ratio,
                design_ratio=mesh.design_ratio,
                signed_ratio=signed_ratio,
                direction_sign=mesh.direction_sign,
                is_mismatch=not math.isclose(
                    actual_ratio,
                    mesh.design_ratio,
                    rel_tol=1e-10,
                    abs_tol=1e-12,
                ),
                absolute_deviation=absolute_deviation,
                relative_deviation=relative_deviation,
            )

    escape_axis_id = getattr(
        active_escapement, "axis_id", project.escapement.axis_id
    )
    escape_ratio = float(cumulative_ratio[index[escape_axis_id]])
    if math.isclose(escape_ratio, 0.0, abs_tol=1e-15):
        raise ValueError("escapement cumulative ratio is zero")
    escape_rpm = float(active_escapement.wheel_rpm)
    root_rpm = escape_rpm / escape_ratio
    speed_rpm = cumulative_ratio * root_rpm

    axes: dict[str, AxisTrainState] = {}
    for axis_id in axis_ids:
        position = index[axis_id]
        cumulative = float(cumulative_ratio[position])
        parent_position = int(parent_index[position])
        parent_mesh = parent_mesh_id[position]
        axes[axis_id] = AxisTrainState(
            axis_id=axis_id,
            label=project.axes[axis_id].label,
            parent_axis_id=(
                axis_ids[parent_position] if parent_position >= 0 else None
            ),
            branch_id=(
                project.meshes[parent_mesh].branch_id
                if parent_mesh is not None
                else None
            ),
            depth=int(depth[position]),
            path_meshes=path_meshes[position],
            cumulative_ratio=cumulative,
            absolute_ratio=abs(cumulative),
            speed_rpm=float(speed_rpm[position]),
            direction_sign=_sign(cumulative),
        )

    return TrainSolution(
        axes=axes,
        meshes=mesh_states,
        axis_order=tuple(axis_order),
        root_rpm=root_rpm,
        escapement_rpm=escape_rpm,
        escapement_period_s=active_escapement.period_s,
        ratio_overrides=overrides,
    )


def train_analysis(
    project: Project,
    solution: TrainSolution | None = None,
) -> dict[str, Any]:
    solution = solution or solve_train(project)
    actual_esc = project.escapement
    design_esc = project.design_reference.escapement
    hands_by_axis: dict[str, list[str]] = {}
    for hand in project.hands:
        hands_by_axis.setdefault(hand.axis_id, []).append(hand.id)

    axes_output: dict[str, Any] = {}
    for axis_id in solution.axis_order:
        state = solution.axes[axis_id]
        axis = project.axes[axis_id]
        axes_output[axis_id] = {
            "id": axis_id,
            "label": state.label,
            "position_mm": [round(value * 1000.0, 9) for value in axis.position_m],
            "initial_angle_deg": round(math.degrees(axis.initial_angle_rad), 12),
            "parent_axis_id": state.parent_axis_id,
            "branch_id": state.branch_id,
            "depth": state.depth,
            "path_meshes": list(state.path_meshes),
            "cumulative_ratio": _clean(state.cumulative_ratio),
            "absolute_cumulative_ratio": _clean(state.absolute_ratio),
            "speed_rpm": _clean(state.speed_rpm),
            "direction_sign": state.direction_sign,
            "direction": _direction_label(state.direction_sign),
            "hands": sorted(hands_by_axis.get(axis_id, [])),
        }

    meshes_output: list[dict[str, Any]] = []
    for mesh_id in sorted(solution.meshes):
        state = solution.meshes[mesh_id]
        mesh = project.meshes[mesh_id]
        driver_gear = project.gears[mesh.driver_gear_id]
        driven_gear = project.gears[mesh.driven_gear_id]
        meshes_output.append(
            {
                "id": mesh_id,
                "branch_id": state.branch_id,
                "driver_gear_id": mesh.driver_gear_id,
                "driven_gear_id": mesh.driven_gear_id,
                "driver_axis_id": state.driver_axis_id,
                "driven_axis_id": state.driven_axis_id,
                "driver_teeth": driver_gear.teeth,
                "driven_teeth": driven_gear.teeth,
                "module_mm": round(driver_gear.module_m * 1000.0, 9),
                "engagement": mesh.engagement,
                "direction_sign": state.direction_sign,
                "actual_ratio": _clean(state.actual_ratio),
                "design_ratio": _clean(state.design_ratio),
                "absolute_deviation": _clean(state.absolute_deviation),
                "relative_deviation": _clean(state.relative_deviation),
                "ratio_mismatch": state.is_mismatch,
            }
        )

    mismatches = [
        {
            "mesh_id": item["id"],
            "branch_id": item["branch_id"],
            "driver_axis_id": item["driver_axis_id"],
            "driven_axis_id": item["driven_axis_id"],
            "actual_ratio": item["actual_ratio"],
            "design_ratio": item["design_ratio"],
            "absolute_deviation": item["absolute_deviation"],
            "relative_deviation": item["relative_deviation"],
        }
        for item in meshes_output
        if item["ratio_mismatch"]
    ]

    escapement_comparison = {
        "actual": {
            "inertia_kg_m2": _clean(actual_esc.inertia_kg_m2),
            "stiffness_Nm_per_rad": _clean(actual_esc.stiffness_nm_per_rad),
            "wheel_step_deg": _clean(math.degrees(actual_esc.wheel_step_rad)),
            "releases_per_period": actual_esc.releases_per_period,
            "period_s": _clean(actual_esc.period_s),
            "wheel_rpm": _clean(actual_esc.wheel_rpm),
        },
        "design": {
            "inertia_kg_m2": _clean(design_esc.inertia_kg_m2),
            "stiffness_Nm_per_rad": _clean(design_esc.stiffness_nm_per_rad),
            "wheel_step_deg": _clean(math.degrees(design_esc.wheel_step_rad)),
            "releases_per_period": design_esc.releases_per_period,
            "period_s": _clean(design_esc.period_s),
            "wheel_rpm": _clean(design_esc.wheel_rpm),
        },
        "stiffness_matches_design": math.isclose(
            actual_esc.stiffness_nm_per_rad,
            design_esc.stiffness_nm_per_rad,
            rel_tol=1e-9,
            abs_tol=1e-15,
        ),
        "inertia_matches_design": math.isclose(
            actual_esc.inertia_kg_m2,
            design_esc.inertia_kg_m2,
            rel_tol=1e-9,
            abs_tol=1e-15,
        ),
        "wheel_step_matches_design": math.isclose(
            actual_esc.wheel_step_rad,
            design_esc.wheel_step_rad,
            rel_tol=1e-9,
            abs_tol=1e-15,
        ),
        "releases_per_period_matches_design": (
            actual_esc.releases_per_period
            == design_esc.releases_per_period
        ),
        "release_phases_match_design": all(
            math.isclose(actual, design, rel_tol=1e-9, abs_tol=1e-15)
            for actual, design in zip(
                actual_esc.release_phases_rad,
                design_esc.release_phases_rad,
            )
        )
        and len(actual_esc.release_phases_rad)
        == len(design_esc.release_phases_rad),
    }
    escapement_comparison["matches_design"] = all(
        escapement_comparison[key]
        for key in (
            "inertia_matches_design",
            "stiffness_matches_design",
            "wheel_step_matches_design",
            "releases_per_period_matches_design",
            "release_phases_match_design",
        )
    )

    return {
        "method": (
            "directed gear-tree traversal with signed tooth ratios; "
            "escape-wheel speed anchored by torsional pendulum period"
        ),
        "root_axis_id": project.root_axis_id,
        "escape_axis_id": project.escapement.axis_id,
        "escapement_rpm": _clean(solution.escapement_rpm),
        "root_rpm": _clean(solution.root_rpm),
        "axis_order": list(solution.axis_order),
        "axes": axes_output,
        "meshes": meshes_output,
        "ratio_mismatches": mismatches,
        "ratio_table_consistent": not mismatches,
        "escapement_design_comparison": escapement_comparison,
    }


def cumulative_ratio_table(project: Project) -> dict[str, float]:
    return {
        axis_id: state.cumulative_ratio
        for axis_id, state in solve_train(project).axes.items()
    }


def _sign(value: float) -> int:
    if value > 0:
        return 1
    if value < 0:
        return -1
    return 0


def _direction_label(sign: int) -> str:
    if sign > 0:
        return "CCW"
    if sign < 0:
        return "CW"
    return "STATIONARY"


def _clean(value: float) -> float:
    if abs(value) < 5e-15:
        value = 0.0
    return float(f"{value:.12g}")
