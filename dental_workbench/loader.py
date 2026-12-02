from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError
from .model import EDGE_NAMES, BoundaryCurve, DentalModel, SurfacePatch


REQUIRED_PATCH_FIELDS = (
    "patch_id",
    "control_shape",
    "control_points",
    "degree_u",
    "degree_v",
    "knot_u",
    "knot_v",
    "boundaries",
    "neighbors",
)


def _field_error(patch_id: str | None, field: str, message: str) -> BusinessError:
    return BusinessError("E_SURF", message, patch_id=patch_id, field=field)


def _parse_array(value: Any, patch_id: str, field: str, shape: tuple[int, ...] | None = None) -> np.ndarray:
    if value is None:
        raise _field_error(patch_id, field, "required control data is missing")
    try:
        array = np.asarray(value, dtype=float)
    except (TypeError, ValueError) as exc:
        raise _field_error(patch_id, field, f"control data is not numeric: {exc}") from exc
    if array.size == 0:
        raise _field_error(patch_id, field, "control data is empty")
    if not np.all(np.isfinite(array)):
        raise _field_error(patch_id, field, "control data contains missing or non-finite values")
    if shape is not None and array.shape != shape:
        raise _field_error(
            patch_id,
            field,
            f"control array shape mismatch: expected {shape}, got {array.shape}",
        )
    return array


def _parse_boundary(
    patch_id: str,
    edge: str,
    payload: Any,
    expected_controls: np.ndarray,
    expected_degree: int,
    expected_knots: np.ndarray,
) -> BoundaryCurve:
    field = f"boundaries.{edge}"
    if payload is None:
        raise _field_error(patch_id, field, "boundary curve is missing")
    try:
        degree = int(payload["degree"])
        knots = _parse_array(payload["knots"], patch_id, f"{field}.knots")
        controls = _parse_array(payload["control_points"], patch_id, f"{field}.control_points")
    except (KeyError, TypeError) as exc:
        raise _field_error(patch_id, field, f"boundary field is missing: {exc}") from exc
    if controls.shape != expected_controls.shape:
        raise _field_error(
            patch_id,
            f"{field}.control_points",
            f"boundary control shape mismatch: expected {expected_controls.shape}, got {controls.shape}",
        )
    if degree != expected_degree:
        raise _field_error(
            patch_id,
            f"{field}.degree",
            f"boundary degree mismatch: expected {expected_degree}, got {degree}",
        )
    if knots.shape != expected_knots.shape or not np.allclose(knots, expected_knots, atol=0.0, rtol=0.0):
        raise _field_error(patch_id, f"{field}.knots", "boundary knot vector mismatch")
    if not np.allclose(controls, expected_controls, atol=1.0e-10, rtol=0.0):
        raise _field_error(
            patch_id,
            f"{field}.control_points",
            "boundary curve control points do not match the surface edge",
        )
    return BoundaryCurve(edge=edge, degree=degree, knots=knots, control_points=controls)


def _parse_patch(payload: dict[str, Any]) -> SurfacePatch:
    for field in REQUIRED_PATCH_FIELDS:
        if field not in payload:
            raise _field_error(payload.get("patch_id"), field, "required patch field is missing")
    patch_id = str(payload["patch_id"])
    shape_value = payload["control_shape"]
    if (
        not isinstance(shape_value, (list, tuple))
        or len(shape_value) != 2
        or not all(isinstance(v, int) and v > 0 for v in shape_value)
    ):
        raise _field_error(patch_id, "control_shape", "control_shape must contain two positive integers")
    expected_shape = (int(shape_value[0]), int(shape_value[1]))
    controls = _parse_array(payload["control_points"], patch_id, "control_points", (expected_shape[0], expected_shape[1], 3))
    degree_u = int(payload["degree_u"])
    degree_v = int(payload["degree_v"])
    if degree_u <= 0 or degree_v <= 0:
        raise _field_error(patch_id, "degree_u/degree_v", "spline degrees must be positive")
    if expected_shape[0] <= degree_u or expected_shape[1] <= degree_v:
        raise _field_error(
            patch_id,
            "control_shape",
            "control grid is too small for the declared spline degree",
        )
    knot_u = _parse_array(payload["knot_u"], patch_id, "knot_u")
    knot_v = _parse_array(payload["knot_v"], patch_id, "knot_v")
    expected_knot_u = expected_shape[0] + degree_u + 1
    expected_knot_v = expected_shape[1] + degree_v + 1
    if knot_u.shape != (expected_knot_u,) or knot_v.shape != (expected_knot_v,):
        raise _field_error(
            patch_id,
            "knot_u/knot_v",
            f"knot vector length mismatch: expected ({expected_knot_u},), ({expected_knot_v},)",
        )
    boundaries_payload = payload["boundaries"]
    if not isinstance(boundaries_payload, dict):
        raise _field_error(patch_id, "boundaries", "boundaries must be an object")
    boundaries = {}
    for edge in EDGE_NAMES:
        if edge not in boundaries_payload:
            raise _field_error(patch_id, f"boundaries.{edge}", "boundary curve is missing")
        if edge in {"u_min", "u_max"}:
            index = 0 if edge == "u_min" else controls.shape[0] - 1
            expected = controls[index, :, :]
            boundaries[edge] = _parse_boundary(
                patch_id, edge, boundaries_payload[edge], expected, degree_v, knot_v
            )
        else:
            index = 0 if edge == "v_min" else controls.shape[1] - 1
            expected = controls[:, index, :]
            boundaries[edge] = _parse_boundary(
                patch_id, edge, boundaries_payload[edge], expected, degree_u, knot_u
            )
    neighbors = payload.get("neighbors", {})
    if not isinstance(neighbors, dict):
        raise _field_error(patch_id, "neighbors", "neighbors must be an object")
    for edge, neighbor in neighbors.items():
        if edge not in EDGE_NAMES:
            raise _field_error(patch_id, f"neighbors.{edge}", "unknown edge name")
        if neighbor is None or str(neighbor) == "":
            raise _field_error(patch_id, f"neighbors.{edge}", "neighbor identifier is empty")
    return SurfacePatch(
        patch_id=patch_id,
        control_points=controls,
        degree_u=degree_u,
        degree_v=degree_v,
        knot_u=knot_u,
        knot_v=knot_v,
        boundaries=boundaries,
        neighbors={str(edge): str(neighbor) for edge, neighbor in sorted(neighbors.items())},
        role=str(payload.get("role", "crown")),
        contact_points=list(payload.get("contact_points", [])),
        contact_neighbor_id=payload.get("contact_neighbor_id"),
        metadata=dict(payload.get("metadata", {})),
        version=int(payload.get("version", 0)),
    )


def load_document(document: dict[str, Any]) -> DentalModel:
    if not isinstance(document, dict):
        raise BusinessError("E_SURF", "model document must be an object", field="document")
    if "patches" not in document:
        raise BusinessError("E_SURF", "patch list is missing", field="patches")
    raw_patches = document["patches"]
    if not isinstance(raw_patches, list):
        raise BusinessError("E_SURF", "patch list must be an array", field="patches")
    patches: dict[str, SurfacePatch] = {}
    for index, payload in enumerate(raw_patches):
        if not isinstance(payload, dict):
            raise BusinessError("E_SURF", "patch record must be an object", field=f"patches[{index}]")
        patch = _parse_patch(payload)
        if patch.patch_id in patches:
            raise BusinessError(
                "E_SURF",
                "duplicate patch identifier",
                patch_id=patch.patch_id,
                field="patch_id",
            )
        patches[patch.patch_id] = patch
    for patch in patches.values():
        for edge, neighbor in patch.neighbors.items():
            if neighbor not in patches:
                raise BusinessError(
                    "E_SURF",
                    "neighbor identifier points to a missing patch",
                    patch_id=patch.patch_id,
                    field=f"neighbors.{edge}",
                    details={"missing_neighbor": neighbor},
                )
        if patch.contact_neighbor_id is not None and patch.contact_neighbor_id not in patches:
            raise BusinessError(
                "E_SURF",
                "contact neighbor identifier points to a missing patch",
                patch_id=patch.patch_id,
                field="contact_neighbor_id",
                details={"missing_neighbor": patch.contact_neighbor_id},
            )
    return DentalModel(
        seed=int(document.get("seed", 0)),
        scenario=str(document.get("scenario", "unknown")),
        patches=patches,
        metadata=dict(document.get("metadata", {})),
    )


def load_model(path: str | Path) -> DentalModel:
    source = Path(path)
    try:
        document = json.loads(source.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise BusinessError(
            "E_SURF", f"invalid JSON model document: {exc}", field="document"
        ) from exc
    return load_document(document)


def models_equal_pointwise(first: DentalModel, second: DentalModel) -> bool:
    if set(first.patches) != set(second.patches):
        return False
    for pid in first.patches:
        a, b = first.patches[pid], second.patches[pid]
        if a.control_points.shape != b.control_points.shape:
            return False
        if not np.array_equal(a.control_points, b.control_points):
            return False
        for edge in EDGE_NAMES:
            if not np.array_equal(
                a.boundaries[edge].control_points, b.boundaries[edge].control_points
            ):
                return False
    return True
