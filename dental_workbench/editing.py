from __future__ import annotations

import copy
from typing import Any

import numpy as np

from .bspline import greville_abscissae
from .errors import BusinessError
from .model import EDGE_NAMES, DentalModel, SurfacePatch


def copy_model(model: DentalModel) -> DentalModel:
    patches: dict[str, SurfacePatch] = {}
    for pid, patch in model.patches.items():
        boundaries = {}
        for edge, curve in patch.boundaries.items():
            boundaries[edge] = type(curve)(
                edge=curve.edge,
                degree=curve.degree,
                knots=curve.knots.copy(),
                control_points=curve.control_points.copy(),
            )
        patches[pid] = SurfacePatch(
            patch_id=patch.patch_id,
            control_points=patch.control_points.copy(),
            degree_u=patch.degree_u,
            degree_v=patch.degree_v,
            knot_u=patch.knot_u.copy(),
            knot_v=patch.knot_v.copy(),
            boundaries=boundaries,
            neighbors=dict(patch.neighbors),
            role=patch.role,
            contact_points=copy.deepcopy(patch.contact_points),
            contact_neighbor_id=patch.contact_neighbor_id,
            metadata=copy.deepcopy(patch.metadata),
            version=patch.version,
        )
    return DentalModel(
        seed=model.seed,
        scenario=model.scenario,
        patches=patches,
        metadata=copy.deepcopy(model.metadata),
    )


def _sync_boundary(patch: SurfacePatch, edge: str) -> None:
    if edge in {"u_min", "u_max"}:
        index = 0 if edge == "u_min" else patch.control_points.shape[0] - 1
        patch.boundaries[edge].control_points = patch.control_points[index, :, :].copy()
    else:
        index = 0 if edge == "v_min" else patch.control_points.shape[1] - 1
        patch.boundaries[edge].control_points = patch.control_points[:, index, :].copy()


def _mutual_neighbor_edge(
    model: DentalModel, patch_id: str, edge: str
) -> tuple[str, str, bool] | None:
    patch = model.patches[patch_id]
    neighbor_id = patch.neighbors.get(edge)
    if neighbor_id is None or neighbor_id not in model.patches:
        return None
    neighbor = model.patches[neighbor_id]
    if patch_id not in neighbor.neighbors.values():
        return None
    curve = patch.boundaries[edge].control_points
    for candidate in EDGE_NAMES:
        if candidate not in neighbor.neighbors:
            continue
        other = neighbor.boundaries[candidate].control_points
        if other.shape == curve.shape:
            if np.allclose(curve, other, atol=1.0e-12, rtol=0.0):
                return neighbor_id, candidate, False
            if np.allclose(curve[::-1], other, atol=1.0e-12, rtol=0.0):
                return neighbor_id, candidate, True
    return None


def _set_edge_controls(patch: SurfacePatch, edge: str, controls: np.ndarray) -> None:
    if controls.ndim != 2 or controls.shape[1] != 3:
        raise BusinessError(
            "E_SURF",
            "boundary control points must be an N x 3 array",
            patch_id=patch.patch_id,
            field=f"boundaries.{edge}.control_points",
        )
    if edge in {"u_min", "u_max"}:
        if controls.shape[0] != patch.control_points.shape[1]:
            raise BusinessError(
                "E_SURF",
                "boundary control point count does not match the surface edge",
                patch_id=patch.patch_id,
                field=f"boundaries.{edge}.control_points",
            )
        index = 0 if edge == "u_min" else patch.control_points.shape[0] - 1
        patch.control_points[index, :, :] = controls
    else:
        if controls.shape[0] != patch.control_points.shape[0]:
            raise BusinessError(
                "E_SURF",
                "boundary control point count does not match the surface edge",
                patch_id=patch.patch_id,
                field=f"boundaries.{edge}.control_points",
            )
        index = 0 if edge == "v_min" else patch.control_points.shape[1] - 1
        patch.control_points[:, index, :] = controls
    _sync_boundary(patch, edge)


def edit_boundary_controls(
    model: DentalModel,
    patch_id: str,
    edge: str,
    controls: np.ndarray,
    *,
    propagate_to_neighbor: bool = True,
) -> DentalModel:
    edited = copy_model(model)
    if patch_id not in edited.patches:
        raise BusinessError("E_SURF", "edited patch does not exist", patch_id=patch_id, field="patch_id")
    if edge not in EDGE_NAMES:
        raise BusinessError("E_SURF", "unknown boundary edge", patch_id=patch_id, field="edge")
    patch = edited.patches[patch_id]
    shared = _mutual_neighbor_edge(edited, patch_id, edge)
    _set_edge_controls(patch, edge, np.asarray(controls, dtype=float))
    if shared is not None and propagate_to_neighbor:
        neighbor_id, neighbor_edge, reversed_orientation = shared
        propagated = (
            patch.boundaries[edge].control_points[::-1].copy()
            if reversed_orientation
            else patch.boundaries[edge].control_points.copy()
        )
        _set_edge_controls(edited.patches[neighbor_id], neighbor_edge, propagated)
        edited.patches[neighbor_id].version += 1
    patch.version += 1
    edited.metadata["edit_version"] = int(edited.metadata.get("edit_version", 0)) + 1
    edited.metadata.setdefault("edit_history", []).append(
        {"patch_id": patch_id, "edge": edge, "propagated_to": shared[0] if shared else None}
    )
    return edited


def edit_local_curvature(
    model: DentalModel,
    patch_id: str,
    *,
    u: float = 0.025,
    v: float = 0.273,
    radius: float = 0.12,
    amplitude: float = 0.18,
) -> DentalModel:
    edited = copy_model(model)
    if patch_id not in edited.patches:
        raise BusinessError("E_SURF", "edited patch does not exist", patch_id=patch_id, field="patch_id")
    patch = edited.patches[patch_id]
    patch.validate_parameter("u", u)
    patch.validate_parameter("v", v)
    gu = greville_abscissae(patch.knot_u, patch.degree_u)
    gv = greville_abscissae(patch.knot_v, patch.degree_v)
    for i in range(1, patch.control_points.shape[0] - 1):
        for j in range(1, patch.control_points.shape[1] - 1):
            distance_squared = (gu[i] - u) ** 2 + (gv[j] - v) ** 2
            weight = np.exp(-distance_squared / (2.0 * radius * radius))
            patch.control_points[i, j, 2] += amplitude * weight
    for edge in EDGE_NAMES:
        _sync_boundary(patch, edge)
    patch.version += 1
    edited.metadata["edit_version"] = int(edited.metadata.get("edit_version", 0)) + 1
    edited.metadata.setdefault("edit_history", []).append(
        {"patch_id": patch_id, "kind": "local_curvature", "u": u, "v": v, "amplitude": amplitude}
    )
    return edited


def remove_adjacency(
    model: DentalModel, patch_id: str, edge: str, *, reciprocal: bool = True
) -> DentalModel:
    edited = copy_model(model)
    if patch_id not in edited.patches:
        raise BusinessError("E_SURF", "patch does not exist", patch_id=patch_id, field="patch_id")
    patch = edited.patches[patch_id]
    if edge not in EDGE_NAMES:
        raise BusinessError("E_SURF", "unknown boundary edge", patch_id=patch_id, field="edge")
    neighbor_id = patch.neighbors.pop(edge, None)
    if neighbor_id is not None and reciprocal and neighbor_id in edited.patches:
        neighbor = edited.patches[neighbor_id]
        for neighbor_edge, other_id in list(neighbor.neighbors.items()):
            if other_id == patch_id:
                neighbor.neighbors.pop(neighbor_edge)
    edited.metadata["edit_version"] = int(edited.metadata.get("edit_version", 0)) + 1
    edited.metadata.setdefault("edit_history", []).append(
        {"kind": "remove_adjacency", "patch_id": patch_id, "edge": edge, "neighbor": neighbor_id}
    )
    return edited


def add_adjacency(
    model: DentalModel, patch_id: str, edge: str, neighbor_id: str
) -> DentalModel:
    edited = copy_model(model)
    if patch_id not in edited.patches or neighbor_id not in edited.patches:
        raise BusinessError("E_SURF", "adjacency endpoint does not exist", patch_id=patch_id, field="neighbors")
    if edge not in EDGE_NAMES:
        raise BusinessError("E_SURF", "unknown boundary edge", patch_id=patch_id, field="edge")
    edited.patches[patch_id].neighbors[edge] = neighbor_id
    edited.metadata["edit_version"] = int(edited.metadata.get("edit_version", 0)) + 1
    edited.metadata.setdefault("edit_history", []).append(
        {"kind": "add_adjacency", "patch_id": patch_id, "edge": edge, "neighbor": neighbor_id}
    )
    return edited
