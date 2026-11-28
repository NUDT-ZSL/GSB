from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .loader import BoundingBox, LoadedProject


EPSILON = 1e-12


@dataclass(frozen=True, slots=True)
class RayHit:
    prop_id: str
    distance_m: float
    angle_rad: float
    score: float


def unit(vector: np.ndarray, fallback: np.ndarray | None = None) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm <= EPSILON:
        if fallback is None:
            return np.asarray([0.0, 0.0, 1.0], dtype=np.float64)
        return np.asarray(fallback, dtype=np.float64)
    return np.asarray(vector, dtype=np.float64) / norm


def pet_head_position(project: LoadedProject, frame: int) -> np.ndarray:
    return project.keypoints["pet"][frame]["head_center"]


def pet_head_forward(project: LoadedProject, frame: int) -> np.ndarray:
    joints = project.keypoints["pet"][frame]
    return unit(joints["nose"] - joints["head_center"], fallback=np.asarray([0.0, 0.0, 1.0]))


def pet_body_forward(project: LoadedProject, frame: int) -> np.ndarray:
    joints = project.keypoints["pet"][frame]
    front = (joints["left_front_paw"] + joints["right_front_paw"]) * 0.5
    rear = (joints["left_rear_paw"] + joints["right_rear_paw"]) * 0.5
    return unit(front - rear, fallback=unit(joints["neck"] - joints["tail_base"]))


def pet_owner_distance(project: LoadedProject, frame: int) -> float:
    pet = project.keypoints["pet"][frame]["body_root"]
    owner = project.keypoints["owner"][frame]["body_root"]
    return float(np.linalg.norm(pet - owner))


def ray_aabb_intersection(origin: np.ndarray, direction: np.ndarray, box: BoundingBox) -> float | None:
    """Return the entry distance of a forward ray against an axis-aligned box."""
    t_min = -np.inf
    t_max = np.inf
    for axis in range(3):
        component = float(direction[axis])
        if abs(component) <= EPSILON:
            if origin[axis] < box.minimum[axis] or origin[axis] > box.maximum[axis]:
                return None
            continue
        inverse = 1.0 / component
        near = (float(box.minimum[axis]) - float(origin[axis])) * inverse
        far = (float(box.maximum[axis]) - float(origin[axis])) * inverse
        if near > far:
            near, far = far, near
        t_min = max(t_min, near)
        t_max = min(t_max, far)
        if t_min > t_max:
            return None
    if t_max < 0.0:
        return None
    return float(t_min if t_min >= 0.0 else t_max)


def _angle_between(left: np.ndarray, right: np.ndarray) -> float:
    cosine = float(np.dot(unit(left), unit(right)))
    return float(np.arccos(np.clip(cosine, -1.0, 1.0)))


def rank_hits(hits: list[RayHit]) -> list[RayHit]:
    """Rank by score, then smaller angle, then lexical prop id."""
    return sorted(
        hits,
        key=lambda hit: (-round(hit.score, 12), round(hit.angle_rad, 12), hit.prop_id),
    )


def select_gaze_target(project: LoadedProject, frame: int) -> dict[str, Any]:
    gaze_config = project.config["gaze"]
    head_weight = float(gaze_config["head_weight"])
    body_weight = float(gaze_config["body_weight"])

    origin = pet_head_position(project, frame)
    head_forward = pet_head_forward(project, frame)
    body_forward = pet_body_forward(project, frame)
    weighted = head_forward * head_weight + body_forward * body_weight
    ray_direction = unit(weighted, fallback=head_forward)

    hits: list[RayHit] = []
    hit_ids: list[str] = []
    for prop_id, box in project.props.items():
        distance = ray_aabb_intersection(origin, ray_direction, box)
        if distance is None:
            continue
        hit_ids.append(prop_id)
        to_center = unit(box.center - origin)
        angle = _angle_between(ray_direction, to_center)
        score = (
            head_weight * float(np.dot(head_forward, to_center))
            + body_weight * float(np.dot(body_forward, to_center))
        )
        hits.append(RayHit(prop_id=prop_id, distance_m=distance, angle_rad=angle, score=score))

    ranked = rank_hits(hits)
    selected = ranked[0] if ranked else None
    return {
        "frame": frame,
        "target_id": selected.prop_id if selected else None,
        "angle_deg": float(np.degrees(selected.angle_rad)) if selected else None,
        "score": selected.score if selected else None,
        "ray_distance_m": selected.distance_m if selected else None,
        "hit_prop_ids": sorted(hit_ids),
        "ray_direction": ray_direction,
        "head_position": origin,
        "head_forward": head_forward,
        "body_forward": body_forward,
        "pet_owner_distance_m": pet_owner_distance(project, frame),
    }

