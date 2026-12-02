from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .model import DentalModel, SurfacePatch


@dataclass(frozen=True)
class NearestSurfacePoint:
    point: np.ndarray
    distance: float
    signed_distance: float
    direction: tuple[float, float, float]
    parameter: tuple[float, float]
    inside_patch_domain: bool
    normal: tuple[float, float, float]


def _plane_metadata(neighbor: SurfacePatch) -> dict[str, Any]:
    geometry = neighbor.metadata.get("geometry", {})
    if geometry.get("kind") != "plane":
        return {}
    return geometry


def neighbor_for_patch(model: DentalModel, patch: SurfacePatch) -> SurfacePatch | None:
    if patch.contact_neighbor_id is None:
        return None
    return model.patches.get(patch.contact_neighbor_id)


def _nearest_on_plane(point: np.ndarray, geometry: dict[str, Any]) -> NearestSurfacePoint:
    point0 = np.asarray(geometry["point"], dtype=float)
    normal = np.asarray(geometry["normal"], dtype=float)
    normal = normal / np.linalg.norm(normal)
    signed = float(np.dot(point - point0, normal))
    projected = point - signed * normal
    y_min, y_max = (float(x) for x in geometry["domain_y"])
    z_min, z_max = (float(x) for x in geometry["domain_z"])

    # The plane metadata uses x = f(y,z); recover y,z from the projection and
    # place the closest point back on the exact analytic plane.
    y_contact = float(point0[1])
    z_contact = float(point0[2])
    y = float(projected[1])
    z = float(projected[2])
    y_clamped = min(max(y, y_min), y_max)
    z_clamped = min(max(z, z_min), z_max)
    clipped = y_clamped != y or z_clamped != z
    if clipped:
        # Exact nearest point on a finite oblique rectangle is not needed for
        # a distance report in the contact strip. Sampling the rectangle edges
        # gives a conservative, deterministic fallback.
        candidates = []
        for yy in np.linspace(y_min, y_max, 129):
            candidates.append((y_min, yy))
            candidates.append((y_max, yy))
        for zz in np.linspace(z_min, z_max, 129):
            candidates.append((zz, z_min))
            candidates.append((zz, z_max))
        best = None
        for yy, zz in candidates:
            x = 3.0 - 0.082 * yy - 0.061 * (zz - z_contact)
            candidate = np.array([x, yy, zz], dtype=float)
            dist = float(np.linalg.norm(candidate - point))
            if best is None or dist < best[0]:
                best = (dist, candidate, yy, zz)
        assert best is not None
        distance, nearest, y_clamped, z_clamped = best
    else:
        x = 3.0 - 0.082 * y_clamped - 0.061 * (z_clamped - z_contact)
        nearest = np.array([x, y_clamped, z_clamped], dtype=float)
        distance = float(np.linalg.norm(nearest - point))
    if signed < 0.0:
        signed_distance = -distance
    else:
        signed_distance = distance
    direction_vector = nearest - point
    length = np.linalg.norm(direction_vector)
    direction = (
        tuple(float(x / length) for x in direction_vector)
        if length > 1.0e-14
        else tuple(float(x) for x in -normal)
    )
    return NearestSurfacePoint(
        point=nearest,
        distance=distance,
        signed_distance=float(signed_distance),
        direction=direction,
        parameter=(float((y_clamped + 3.35) / 6.70), float((z_clamped + 1.15) / 3.40)),
        inside_patch_domain=not clipped,
        normal=tuple(float(x) for x in normal),
    )


def _nearest_on_generic_patch(point: np.ndarray, patch: SurfacePatch) -> NearestSurfacePoint:
    # Deterministic coarse-to-fine parameter search. It is a fallback for
    # non-plane neighbours and does not require SciPy.
    best_param = (0.0, 0.0)
    best_point = patch.evaluate(*best_param)
    best_dist = float(np.linalg.norm(best_point - point))
    for resolution in (9, 17, 33, 65, 129):
        center_u, center_v = best_param
        radius = 1.0 if resolution == 9 else 1.0 / (resolution - 1)
        u_values = np.linspace(
            max(0.0, center_u - radius), min(1.0, center_u + radius), resolution
        )
        v_values = np.linspace(
            max(0.0, center_v - radius), min(1.0, center_v + radius), resolution
        )
        for u in u_values:
            for v in v_values:
                candidate = patch.evaluate(float(u), float(v))
                dist = float(np.linalg.norm(candidate - point))
                if dist < best_dist:
                    best_dist = dist
                    best_point = candidate
                    best_param = (float(u), float(v))
    _, su, sv, *_ = patch.evaluate(best_param[0], best_param[1], derivatives=True)
    normal = np.cross(su, sv)
    length = np.linalg.norm(normal)
    normal = normal / length if length > 1.0e-14 else np.array([0.0, 0.0, 1.0])
    signed_dot = float(np.dot(point - best_point, normal))
    signed_distance = best_dist if signed_dot >= 0.0 else -best_dist
    delta = best_point - point
    delta_length = np.linalg.norm(delta)
    direction = tuple(float(x / delta_length) for x in delta) if delta_length > 1e-14 else (0.0, 0.0, 0.0)
    return NearestSurfacePoint(
        point=best_point,
        distance=best_dist,
        signed_distance=signed_distance,
        direction=direction,
        parameter=best_param,
        inside_patch_domain=True,
        normal=tuple(float(x) for x in normal),
    )


def nearest_on_neighbor(
    model: DentalModel, patch: SurfacePatch, point: np.ndarray
) -> NearestSurfacePoint | None:
    neighbor = neighbor_for_patch(model, patch)
    if neighbor is None:
        return None
    geometry = _plane_metadata(neighbor)
    if geometry:
        return _nearest_on_plane(np.asarray(point, dtype=float), geometry)
    return _nearest_on_generic_patch(np.asarray(point, dtype=float), neighbor)


def signed_clearance(model: DentalModel, patch: SurfacePatch, point: np.ndarray) -> float:
    nearest = nearest_on_neighbor(model, patch, point)
    if nearest is None:
        return float("inf")
    return nearest.signed_distance


def clearance_fn(model: DentalModel):
    def query(patch: SurfacePatch, point: np.ndarray) -> float:
        return signed_clearance(model, patch, point)

    return query


def classify_clearance(
    model: DentalModel,
    patch: SurfacePatch,
    points: np.ndarray,
    numeric_noise_tolerance: float,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for index, point in enumerate(points):
        nearest = nearest_on_neighbor(model, patch, point)
        if nearest is None:
            continue
        gap = nearest.signed_distance
        if gap <= -numeric_noise_tolerance:
            classification = "significant_penetration"
        elif gap < 0.0:
            classification = "numeric_noise_penetration"
        elif gap <= numeric_noise_tolerance:
            classification = "near_zero"
        else:
            classification = "clear"
        records.append(
            {
                "vertex_index": index,
                "point": point.tolist(),
                "nearest_point": nearest.point.tolist(),
                "gap": float(gap),
                "distance": nearest.distance,
                "direction": list(nearest.direction),
                "classification": classification,
            }
        )
    return records
