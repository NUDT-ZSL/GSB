from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .util import EPS, hammersley_2d, normalize, stable_unit_float, vec3


@dataclass(frozen=True)
class RayHit:
    occluder_id: str
    t: float


def light_corners(light: dict[str, Any], scale_factor: float = 1.0) -> np.ndarray:
    center = vec3(light["center"])
    axis_u = normalize(vec3(light["axis_u"]))
    axis_v = normalize(vec3(light["axis_v"]))
    half_u = float(light["size_u_m"]) * float(scale_factor) * 0.5
    half_v = float(light["size_v_m"]) * float(scale_factor) * 0.5
    return np.asarray(
        [
            center - axis_u * half_u - axis_v * half_v,
            center + axis_u * half_u - axis_v * half_v,
            center + axis_u * half_u + axis_v * half_v,
            center - axis_u * half_u + axis_v * half_v,
        ],
        dtype=np.float64,
    )


def analytic_irradiance(
    light: dict[str, Any],
    point: np.ndarray,
    receiver_normal: np.ndarray,
    scale_factor: float = 1.0,
) -> float:
    source_normal = normalize(vec3(light["normal"]))
    center = vec3(light["center"])
    to_point = vec3(point) - center
    if float(np.dot(to_point, source_normal)) <= EPS:
        return 0.0
    corners = light_corners(light, scale_factor)
    total = 0.0
    for index in range(4):
        first = corners[index] - point
        second = corners[(index + 1) % 4] - point
        cross = np.cross(first, second)
        cross_norm = float(np.linalg.norm(cross))
        if cross_norm <= EPS:
            continue
        angle = math.atan2(cross_norm, float(np.dot(first, second)))
        cosine = float(np.dot(normalize(receiver_normal), cross / cross_norm))
        total += angle * cosine
    if total < 0.0:
        total = -total
    return max(0.0, 0.5 * float(light["radiance_cd_m2"]) * total)


def ray_box_interval(
    origin: np.ndarray,
    direction: np.ndarray,
    minimum: np.ndarray,
    maximum: np.ndarray,
) -> tuple[float, float] | None:
    t_min = 0.0
    t_max = math.inf
    for axis in range(3):
        if abs(float(direction[axis])) <= EPS:
            if float(origin[axis]) < float(minimum[axis]) - EPS or float(origin[axis]) > float(maximum[axis]) + EPS:
                return None
            continue
        first = (float(minimum[axis]) - float(origin[axis])) / float(direction[axis])
        second = (float(maximum[axis]) - float(origin[axis])) / float(direction[axis])
        if first > second:
            first, second = second, first
        t_min = max(t_min, first)
        t_max = min(t_max, second)
        if t_min > t_max:
            return None
    return t_min, t_max


def ray_segment_box_hit(
    origin: np.ndarray,
    destination: np.ndarray,
    occluder: dict[str, Any],
) -> bool:
    direction = vec3(destination) - vec3(origin)
    length = float(np.linalg.norm(direction))
    if length <= EPS:
        return False
    interval = ray_box_interval(
        vec3(origin),
        direction,
        vec3(occluder["minimum"]),
        vec3(occluder["maximum"]),
    )
    if interval is None:
        return False
    start, end = interval
    return start < length - 1.0e-9 and end > 1.0e-9


def first_box_hit(
    origin: np.ndarray,
    destination: np.ndarray,
    occluders: list[dict[str, Any]],
) -> RayHit | None:
    direction = vec3(destination) - vec3(origin)
    length = float(np.linalg.norm(direction))
    if length <= EPS:
        return None
    best: RayHit | None = None
    for occluder in occluders:
        interval = ray_box_interval(
            vec3(origin),
            direction,
            vec3(occluder["minimum"]),
            vec3(occluder["maximum"]),
        )
        if interval is None:
            continue
        start, end = interval
        if start >= length - 1.0e-9 or end <= 1.0e-9:
            continue
        entry = RayHit(occluder_id=str(occluder["id"]), t=max(0.0, start))
        if best is None or entry.t < best.t:
            best = entry
    return best


def ray_segment_box_hits_batch(
    origin: np.ndarray,
    destinations: np.ndarray,
    occluders: list[dict[str, Any]],
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    count = int(destinations.shape[0])
    blocked = np.zeros(count, dtype=bool)
    distance = np.full(count, np.inf, dtype=np.float64)
    occluder_index = np.full(count, -1, dtype=np.int64)
    if occluders:
        ray_vector = destinations - vec3(origin)
        length = np.linalg.norm(ray_vector, axis=1)
        valid_length = length > EPS
        for index, occluder in enumerate(occluders):
            minimum = vec3(occluder["minimum"])
            maximum = vec3(occluder["maximum"])
            t_near = np.zeros(count, dtype=np.float64)
            t_far = np.full(count, np.inf, dtype=np.float64)
            intersects = valid_length.copy()
            for axis in range(3):
                direction = ray_vector[:, axis]
                parallel = np.abs(direction) <= EPS
                outside_origin = (
                    float(origin[axis]) < float(minimum[axis]) - EPS
                    or float(origin[axis]) > float(maximum[axis]) + EPS
                )
                if parallel.any():
                    intersects &= ~(parallel & outside_origin)
                first = (minimum[axis] - origin[axis]) / np.where(parallel, 1.0, direction)
                second = (maximum[axis] - origin[axis]) / np.where(parallel, 1.0, direction)
                first_ordered = np.minimum(first, second)
                second_ordered = np.maximum(first, second)
                t_near = np.maximum(t_near, np.where(parallel, 0.0, first_ordered))
                t_far = np.minimum(t_far, np.where(parallel, np.inf, second_ordered))
                intersects &= t_near <= t_far
            hit = intersects & (t_near < length - 1.0e-9) & (t_far > 1.0e-9)
            new_hit = hit & (t_near < distance)
            distance[new_hit] = t_near[new_hit]
            occluder_index[new_hit] = index
            blocked |= hit
    return blocked, distance, occluder_index


def build_light_samples(
    light: dict[str, Any],
    count: int,
    scale_factor: float,
    sequence_seed: int,
) -> tuple[np.ndarray, float]:
    shift_a = stable_unit_float(sequence_seed, light["id"], "hammersley-u")
    shift_b = stable_unit_float(sequence_seed, light["id"], "hammersley-v")
    uv = hammersley_2d(count, shift=(shift_a, shift_b))
    center = vec3(light["center"])
    axis_u = normalize(vec3(light["axis_u"]))
    axis_v = normalize(vec3(light["axis_v"]))
    half_u = float(light["size_u_m"]) * float(scale_factor) * 0.5
    half_v = float(light["size_v_m"]) * float(scale_factor) * 0.5
    samples = (
        center[None, :]
        + (uv[:, 0:1] - 0.5) * 2.0 * half_u * axis_u[None, :]
        + (uv[:, 1:2] - 0.5) * 2.0 * half_v * axis_v[None, :]
    )
    area = float(light["size_u_m"] * light["size_v_m"]) * float(scale_factor) ** 2
    return samples, area


def _evaluate_samples(
    light: dict[str, Any],
    point: np.ndarray,
    receiver_normal: np.ndarray,
    occluders: list[dict[str, Any]],
    sample_count: int,
    scale_factor: float,
    sequence_seed: int,
) -> dict[str, Any]:
    samples, area = build_light_samples(light, sample_count, scale_factor, sequence_seed)
    ray_vectors = samples - point[None, :]
    distances_sq = np.sum(ray_vectors * ray_vectors, axis=1)
    distances = np.sqrt(distances_sq)
    safe_distances = np.maximum(distances, 1.0e-9)
    directions = ray_vectors / safe_distances[:, None]
    receiver_cos = directions @ normalize(receiver_normal)
    source_cos = -(directions @ normalize(vec3(light["normal"])))
    receiver_cos = np.maximum(receiver_cos, 0.0)
    source_cos = np.maximum(source_cos, 0.0)
    kernel = receiver_cos * source_cos / np.maximum(distances_sq, 1.0e-12)
    kernel_weight = kernel * area / float(sample_count)
    unoccluded_per_sample = float(light["radiance_cd_m2"]) * kernel_weight
    blocked, hit_distances, occluder_index = ray_segment_box_hits_batch(point, samples, occluders)
    visible_kernel = kernel_weight * (~blocked)
    visible_per_sample = float(light["radiance_cd_m2"]) * visible_kernel
    unoccluded_total = float(np.sum(unoccluded_per_sample))
    visible_total = float(np.sum(visible_per_sample))
    blocked_indices = np.flatnonzero(blocked)
    hit_ids = sorted(
        {
            str(occluders[int(index)]["id"])
            for index in np.unique(occluder_index[blocked_indices])
            if int(index) >= 0
        }
    )
    return {
        "light_id": str(light["id"]),
        "unoccluded_lux": unoccluded_total,
        "visible_lux": visible_total,
        "visibility_weight": visible_total / unoccluded_total if unoccluded_total > EPS else 0.0,
        "sample_count": sample_count,
        "blocked_sample_count": int(blocked_indices.size),
        "occluder_ids": hit_ids,
        "unoccluded_per_sample": unoccluded_per_sample,
        "visible_per_sample": visible_per_sample,
        "blocked": blocked,
        "samples": samples,
        "kernel_weight": kernel_weight,
        "hit_distances": hit_distances,
    }


def evaluate_point(
    project: dict[str, Any],
    point: np.ndarray,
    normal: np.ndarray,
    sample_count: int | None = None,
    light_scale_factors: dict[str, float] | None = None,
) -> dict[str, Any]:
    config = project["analysis_config"]
    count = int(sample_count or config["sampling"]["samples_per_light"])
    seed = int(project["seed"])
    occluders = project["columns"]
    per_light: list[dict[str, Any]] = []
    total_unoccluded = 0.0
    total_visible = 0.0
    total_blocked = 0
    total_samples = 0
    all_occluders: set[str] = set()
    for light in project["lights"]:
        scale = 1.0
        if light_scale_factors is not None:
            scale = float(light_scale_factors.get(str(light["id"]), 1.0))
        result = _evaluate_samples(
            light,
            vec3(point),
            vec3(normal),
            occluders,
            count,
            scale,
            seed,
        )
        per_light.append(
            {
                "light_id": result["light_id"],
                "unoccluded_lux": result["unoccluded_lux"],
                "visible_lux": result["visible_lux"],
                "visibility_weight": result["visibility_weight"],
                "blocked_sample_count": result["blocked_sample_count"],
                "sample_count": result["sample_count"],
                "occluder_ids": result["occluder_ids"],
            }
        )
        total_unoccluded += result["unoccluded_lux"]
        total_visible += result["visible_lux"]
        total_blocked += result["blocked_sample_count"]
        total_samples += result["sample_count"]
        all_occluders.update(result["occluder_ids"])
    visibility = total_visible / total_unoccluded if total_unoccluded > EPS else 0.0
    return {
        "point": point.tolist(),
        "normal": normalize(normal).tolist(),
        "direct_lux": total_visible,
        "unoccluded_lux": total_unoccluded,
        "visibility_weight": visibility,
        "blocked_sample_count": total_blocked,
        "sample_count": total_samples,
        "per_light": per_light,
        "occluder_ids": sorted(all_occluders),
    }


def evaluate_light_point(
    project: dict[str, Any],
    point: np.ndarray,
    normal: np.ndarray,
    light_id: str,
    sample_count: int | None = None,
    scale_factor: float = 1.0,
) -> dict[str, Any]:
    config = project["analysis_config"]
    count = int(sample_count or config["sampling"]["samples_per_light"])
    light = next(
        item for item in project["lights"] if str(item["id"]) == str(light_id)
    )
    result = _evaluate_samples(
        light,
        vec3(point),
        vec3(normal),
        project["columns"],
        count,
        float(scale_factor),
        int(project["seed"]),
    )
    return {
        "light_id": str(light_id),
        "unoccluded_lux": result["unoccluded_lux"],
        "visible_lux": result["visible_lux"],
        "visibility_weight": result["visibility_weight"],
        "blocked_sample_count": result["blocked_sample_count"],
        "sample_count": result["sample_count"],
        "occluder_ids": result["occluder_ids"],
    }


def evaluate_unoccluded_point(
    project: dict[str, Any],
    point: np.ndarray,
    normal: np.ndarray,
    light_scale_factors: dict[str, float] | None = None,
) -> dict[str, Any]:
    per_light = []
    total = 0.0
    for light in project["lights"]:
        scale = 1.0
        if light_scale_factors is not None:
            scale = float(light_scale_factors.get(str(light["id"]), 1.0))
        value = analytic_irradiance(light, point, normal, scale)
        per_light.append({"light_id": str(light["id"]), "direct_lux": value})
        total += value
    return {"direct_lux": total, "per_light": per_light}


def estimate_discretization(
    project: dict[str, Any],
    point: np.ndarray,
    normal: np.ndarray,
    sample_count: int,
    light_scale_factors: dict[str, float] | None = None,
) -> dict[str, Any]:
    full = evaluate_point(project, point, normal, sample_count, light_scale_factors)
    half_count = max(8, sample_count // 2)
    half = evaluate_point(project, point, normal, half_count, light_scale_factors)
    analytic = evaluate_unoccluded_point(project, point, normal, light_scale_factors)
    direction = normalize(vec3(point) - np.mean([vec3(light["center"]) for light in project["lights"]], axis=0))
    receiver_cos = abs(float(np.dot(normalize(normal), direction)))
    source_cosines = []
    for light in project["lights"]:
        vector = vec3(light["center"]) - vec3(point)
        distance = float(np.linalg.norm(vector))
        source_cosines.append(abs(float(np.dot(normalize(vec3(light["normal"])), vector / max(distance, EPS)))))
    grazing = bool(receiver_cos < 0.25 or min(source_cosines, default=1.0) < 0.25)
    partial = bool(0.01 < full["visibility_weight"] < 0.99)
    visibility_delta = abs(float(full["visibility_weight"] - half["visibility_weight"]))
    unoccluded_error = abs(float(full["unoccluded_lux"] - analytic["direct_lux"]))
    relative_error = unoccluded_error / max(float(analytic["direct_lux"]), EPS)
    partial_error = abs(float(full["direct_lux"] - half["direct_lux"]))
    return {
        "grazing_incidence": grazing,
        "partially_occluded": partial,
        "flagged": grazing or partial,
        "analytic_unoccluded_lux": analytic["direct_lux"],
        "unoccluded_sampling_error_lux": unoccluded_error,
        "unoccluded_sampling_error_relative": relative_error,
        "visibility_half_sample_delta": visibility_delta,
        "visible_irradiance_half_sample_delta_lux": partial_error,
        "receiver_cosine_min": receiver_cos,
        "source_cosine_min": min(source_cosines, default=1.0),
    }
