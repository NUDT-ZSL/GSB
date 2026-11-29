from __future__ import annotations

from typing import Any

import numpy as np

from .quaternion import conjugate, multiply, normalize, rotate_vector


def world_collider(project: dict[str, Any], pose: dict[str, Any], collider: dict[str, Any]) -> dict[str, Any]:
    local_center = np.asarray(collider["local_center"], dtype=np.float64)
    local_orientation = normalize(
        np.asarray(collider.get("orientation", [1.0, 0.0, 0.0, 0.0]), dtype=np.float64)
    )
    owner = collider["owner"]
    if owner == "world":
        center = local_center
        orientation = local_orientation
    else:
        owner_rotation = pose["world_rotations"][owner]
        center = pose["world_positions"][owner] + rotate_vector(owner_rotation, local_center)
        orientation = normalize(multiply(owner_rotation, local_orientation))
    return {
        "id": collider["id"],
        "kind": collider["kind"],
        "owner": owner,
        "center": center,
        "half_extents": np.asarray(collider["half_extents"], dtype=np.float64),
        "orientation": orientation,
    }


def sphere_obb_penetration(
    sphere_center: np.ndarray,
    sphere_radius: float,
    box_center: np.ndarray,
    half_extents: np.ndarray,
    box_orientation: np.ndarray,
) -> float:
    """Return penetration depth; non-positive means separated.

    For an outside center, depth is radius minus distance to the box surface.
    For a center inside the box, depth is radius plus the distance to the
    nearest face (the shortest sphere translation that clears the box).
    """

    local = rotate_vector(conjugate(box_orientation), np.asarray(sphere_center) - np.asarray(box_center))
    half = np.asarray(half_extents, dtype=np.float64)
    outside = np.maximum(np.abs(local) - half, 0.0)
    outside_distance = float(np.linalg.norm(outside))
    if outside_distance > 0.0:
        return float(sphere_radius) - outside_distance
    return float(sphere_radius) + float(np.min(half - np.abs(local)))


def find_collisions(
    project: dict[str, Any],
    pose: dict[str, Any],
    frame: int,
) -> list[dict[str, Any]]:
    colliders = [world_collider(project, pose, collider) for collider in project["colliders"]]
    records: list[dict[str, Any]] = []
    for hand_name in ("left", "right"):
        hand_center = pose["hands"][hand_name]
        for collider in colliders:
            depth = sphere_obb_penetration(
                hand_center,
                float(project["hand_radius"]),
                collider["center"],
                collider["half_extents"],
                collider["orientation"],
            )
            if depth > 1e-9:
                records.append(
                    {
                        "frame": frame,
                        "hand": hand_name,
                        "collider_id": collider["id"],
                        "collider_kind": collider["kind"],
                        "depth": round(depth, 12),
                        "rank": 0,
                        "primary": False,
                    }
                )
    records.sort(key=lambda record: (-record["depth"], record["hand"], record["collider_id"]))
    for rank, record in enumerate(records, start=1):
        record["rank"] = rank
        record["primary"] = rank == 1
    return records

