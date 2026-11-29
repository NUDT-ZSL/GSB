"""Stratified indirect-ray sampling shared by caches, probes, and references."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .geometry import (
    SURFACE_OFFSET,
    Geometry,
    normalize,
    tangent_frame,
)
from .lighting import shade_direct
from .scene import Scene


def _seed_mix(scene_seed: int, *values: int) -> int:
    state = (int(scene_seed) & 0xFFFFFFFF) ^ 0x9E3779B9
    for value in values:
        state ^= int(value) & 0xFFFFFFFF
        state = (state * 0x85EBCA6B) & 0xFFFFFFFF
        state ^= state >> 13
        state = (state * 0xC2B2AE35) & 0xFFFFFFFF
        state ^= state >> 16
    return int(state)


def cosine_directions(
    normal: np.ndarray,
    count: int,
    seed: int,
) -> np.ndarray:
    """Stratified cosine-hemisphere samples with deterministic per-point jitter."""

    source_count = max(1, int(count))
    side = max(1, int(np.ceil(np.sqrt(float(source_count)))))
    rng = np.random.default_rng(_seed_mix(seed, source_count))
    tangent, bitangent = tangent_frame(normal)
    directions = np.empty((source_count, 3), dtype=np.float64)
    for index in range(source_count):
        iy, ix = divmod(index, side)
        u = (ix + float(rng.random())) / side
        v = (iy + float(rng.random())) / side
        radius = np.sqrt(np.clip(u, 0.0, 1.0))
        phi = 2.0 * np.pi * v
        local = np.array(
            [
                radius * np.cos(phi),
                radius * np.sin(phi),
                np.sqrt(max(0.0, 1.0 - u)),
            ]
        )
        directions[index] = tangent * local[0] + bitangent * local[1] + normal * local[2]
    return normalize(directions)


def fibonacci_sphere_directions(count: int) -> np.ndarray:
    count = max(1, int(count))
    index = np.arange(count, dtype=np.float64)
    z = 1.0 - 2.0 * (index + 0.5) / count
    radius = np.sqrt(np.maximum(0.0, 1.0 - z * z))
    phi = index * np.pi * (3.0 - np.sqrt(5.0))
    return np.stack([radius * np.cos(phi), radius * np.sin(phi), z], axis=1)


@dataclass
class IndirectResult:
    irradiance: np.ndarray
    sample_count: np.ndarray


def evaluate_indirect_irradiance(
    scene: Scene,
    geometry: Geometry,
    positions: np.ndarray,
    normals: np.ndarray,
    seeds: np.ndarray,
    direction_count: int,
    max_distance: float | None = None,
) -> np.ndarray:
    """Estimate incident diffuse irradiance by tracing one indirect bounce.

    The returned value is irradiance (``pi * mean incident radiance`` over
    cosine-weighted directions).  A miss contributes the deterministic
    environment radiance.  Points are processed in bounded batches so larger
    scenes do not create large temporary ray arrays.
    """

    positions = np.asarray(positions, dtype=np.float64)
    normals = np.asarray(normals, dtype=np.float64)
    seeds = np.asarray(seeds, dtype=np.int64)
    count = len(positions)
    result = np.zeros((count, 3), dtype=np.float64)
    if count == 0:
        return result
    distance = float(max_distance if max_distance is not None else scene.indirect_max_distance)
    chunk_size = max(1, min(384, int(65536 / max(direction_count, 1))))
    for start in range(0, count, chunk_size):
        stop = min(count, start + chunk_size)
        chunk = stop - start
        directions = np.empty((chunk, direction_count, 3), dtype=np.float64)
        for local_index in range(chunk):
            directions[local_index] = cosine_directions(
                normals[start + local_index],
                direction_count,
                int(seeds[start + local_index]),
            )
        origins = (
            positions[start:stop, None, :]
            + normals[start:stop, None, :] * SURFACE_OFFSET
        )
        origins = np.broadcast_to(origins, directions.shape)
        flat_origins = origins.reshape(-1, 3)
        flat_directions = directions.reshape(-1, 3)
        hits = geometry.intersect_batch(
            flat_origins,
            flat_directions,
            max_t=distance,
        )
        radiance = np.broadcast_to(
            scene.environment_radiance[None, :],
            (len(flat_directions), 3),
        ).copy()
        if np.any(hits.hit):
            hit_indices = np.nonzero(hits.hit)[0]
            hit_origins = flat_origins[hit_indices]
            hit_directions = flat_directions[hit_indices]
            hit_points = hit_origins + hits.t[hit_indices, None] * hit_directions
            hit_normals = geometry.normals_at(
                hits.triangle[hit_indices],
                hits.u[hit_indices],
                hits.v[hit_indices],
                hit_directions,
            )
            hit_materials = geometry.triangle_material_index[hits.triangle[hit_indices]]
            radiance[hit_indices] = shade_direct(
                scene,
                geometry,
                hit_points,
                hit_normals,
                hit_materials,
                view_directions=-hit_directions,
                samples_per_light=scene.light_samples_preview,
            )
        radiance = radiance.reshape(chunk, direction_count, 3)
        result[start:stop] = np.pi * radiance.mean(axis=1)
    return result
