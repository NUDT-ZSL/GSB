"""Deterministic area-light sampling and direct material response."""

from __future__ import annotations

import numpy as np

from .geometry import RAY_EPSILON, SURFACE_OFFSET, Geometry, normalize, tangent_frame
from .scene import AreaLight, Scene


def _sample_grid(count: int) -> tuple[int, np.ndarray, np.ndarray]:
    side = max(1, int(np.ceil(np.sqrt(float(count)))))
    index = np.arange(min(count, side * side))
    iy, ix = np.divmod(index, side)
    u = (ix + 0.5) / side
    v = (iy + 0.5) / side
    return side * side, u, v


def light_samples(light: AreaLight, count: int) -> tuple[np.ndarray, np.ndarray]:
    """Return sample positions and per-sample area weights."""

    sample_count, u, v = _sample_grid(count)
    tangent, bitangent = tangent_frame(light.normal)
    positions = (
        light.position[None, :]
        + tangent[None, :] * ((u - 0.5) * light.size[0])[:, None]
        + bitangent[None, :] * ((v - 0.5) * light.size[1])[:, None]
    )
    area = float(light.size[0] * light.size[1])
    weights = np.full(sample_count, area / sample_count, dtype=np.float64)
    return positions, weights


def shade_direct(
    scene: Scene,
    geometry: Geometry,
    points: np.ndarray,
    normals: np.ndarray,
    material_indices: np.ndarray,
    view_directions: np.ndarray | None = None,
    samples_per_light: int | None = None,
) -> np.ndarray:
    """Compute reflected direct radiance for a batch of surface points.

    Light samples are fixed stratified rectangle samples.  Occlusion uses the
    same scene geometry as the primary G-buffer, and no random numbers are
    consumed here, making the direct pass bit-for-bit repeatable.
    """

    points = np.asarray(points, dtype=np.float64)
    normals = np.asarray(normals, dtype=np.float64)
    material_indices = np.asarray(material_indices, dtype=np.int64)
    count = len(points)
    result = np.zeros((count, 3), dtype=np.float64)
    if count == 0 or not scene.lights:
        return result
    if samples_per_light is None:
        samples_per_light = scene.light_samples_preview
    if view_directions is not None:
        view_directions = normalize(view_directions)

    diffuse = geometry.diffuse[material_indices]
    metallic = geometry.metallic[material_indices][:, None]
    roughness = geometry.roughness[material_indices]
    specular_tint = 0.04 * (1.0 - metallic) + diffuse * metallic
    specular_power = np.clip(2.0 / np.maximum(roughness * roughness, 1e-3) - 2.0, 1.0, 2048.0)
    specular_norm = (specular_power + 8.0) / (8.0 * np.pi)
    diffuse_scale = diffuse * (1.0 - metallic) / np.pi

    for light in scene.lights:
        if light.intensity <= 0.0 or np.any(light.size <= 0.0):
            continue
        samples, area_weights = light_samples(light, samples_per_light)
        for sample_index in range(len(samples)):
            light_position = samples[sample_index]
            to_light = light_position[None, :] - points
            distance_squared = np.einsum("ij,ij->i", to_light, to_light)
            valid = distance_squared > 1e-10
            distance = np.sqrt(np.maximum(distance_squared, 1e-20))
            direction = to_light / distance[:, None]
            cos_surface = np.einsum("ij,ij->i", normals, direction)
            cos_light = -np.einsum("j,ij->i", light.normal, direction)
            valid &= (cos_surface > 0.0) & (cos_light > 0.0)
            if not np.any(valid):
                continue
            valid_indices = np.nonzero(valid)[0]
            shadow_origins = (
                points[valid_indices] + normals[valid_indices] * SURFACE_OFFSET
            )
            shadow_directions = direction[valid_indices]
            shadow_limit = distance[valid_indices] - RAY_EPSILON * 4.0
            hit = geometry.intersect_batch(
                shadow_origins, shadow_directions, max_t=shadow_limit
            )
            visible = ~hit.hit
            if not np.any(visible):
                continue
            visible_indices = valid_indices[visible]
            sample_weight = (
                light.intensity
                * area_weights[sample_index]
                * cos_surface[visible_indices]
                * cos_light[visible_indices]
                / distance_squared[visible_indices]
            )
            light_rgb = light.rgb[None, :]
            result[visible_indices] += (
                diffuse_scale[visible_indices]
                * sample_weight[:, None]
                * light_rgb
            )
            if view_directions is not None:
                half_vector = normalize(
                    direction[visible_indices] + view_directions[visible_indices]
                )
                cos_half = np.clip(
                    np.einsum(
                        "ij,ij->i",
                        normals[visible_indices],
                        half_vector,
                    ),
                    0.0,
                    1.0,
                )
                specular = (
                    specular_tint[visible_indices]
                    * specular_norm[visible_indices, None]
                    * np.power(
                        cos_half,
                        specular_power[visible_indices],
                    )[:, None]
                    * sample_weight[:, None]
                    * light_rgb
                )
                result[visible_indices] += specular
    return result


def shade_indirect_reflected(
    scene: Scene,
    irradiance: np.ndarray,
    material_indices: np.ndarray,
    geometry: Geometry,
) -> np.ndarray:
    """Convert incident diffuse irradiance to reflected diffuse radiance."""

    material_indices = np.asarray(material_indices, dtype=np.int64)
    diffuse = geometry.diffuse[material_indices]
    return diffuse * np.asarray(irradiance) / np.pi
