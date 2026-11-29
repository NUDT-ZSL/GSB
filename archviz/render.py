"""Compose direct and two-level indirect lighting into preview images."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .cache import CacheEntrySet
from .geometry import GBuffer, Geometry, normalize
from .lighting import shade_direct
from .probes import ProbeGrid
from .scene import Camera, Scene


def to_display(linear: np.ndarray) -> np.ndarray:
    """Fixed display transform shared by previews and references."""

    mapped = 1.0 - np.exp(-np.maximum(np.asarray(linear), 0.0))
    return np.power(np.clip(mapped, 0.0, 1.0), 1.0 / 2.2)


@dataclass
class ViewRender:
    view_id: str
    direct_linear: np.ndarray
    indirect_linear: np.ndarray
    final_linear: np.ndarray
    final_display: np.ndarray
    source: np.ndarray
    stats: dict
    fallback_probe_ids: set[int]


def direct_lighting_for_gbuffer(
    scene: Scene,
    geometry: Geometry,
    gbuffer: GBuffer,
    camera: Camera,
    samples_per_light: int | None = None,
) -> np.ndarray:
    image = np.empty((gbuffer.height, gbuffer.width, 3), dtype=np.float64)
    image[:] = scene.background
    hit = gbuffer.hit
    if not np.any(hit):
        return image
    positions = gbuffer.position[hit]
    normals = gbuffer.normal[hit]
    material_indices = gbuffer.material_index[hit]
    view_directions = normalize(gbuffer.camera_position[None, :] - positions)
    image[hit] = shade_direct(
        scene,
        geometry,
        positions,
        normals,
        material_indices,
        view_directions=view_directions,
        samples_per_light=samples_per_light,
    )
    return image


def compose_view(
    scene: Scene,
    camera: Camera,
    geometry: Geometry,
    gbuffer: GBuffer,
    cache: CacheEntrySet,
    probes: ProbeGrid,
    direct_linear: np.ndarray | None = None,
) -> ViewRender:
    if direct_linear is None:
        direct_linear = direct_lighting_for_gbuffer(scene, geometry, gbuffer, camera)
    indirect_linear = np.zeros_like(direct_linear)
    source = np.zeros((gbuffer.height, gbuffer.width), dtype=np.uint8)
    final_linear = direct_linear.copy()
    cache_hits = 0
    probe_fallbacks = 0
    degraded_fallbacks = 0
    surface_pixels = 0
    fallback_probe_ids: set[int] = set()

    hit_y, hit_x = np.nonzero(gbuffer.hit)
    surface_pixels = len(hit_x)
    for y, x in zip(hit_y.tolist(), hit_x.tolist()):
        position = gbuffer.position[y, x]
        normal = gbuffer.normal[y, x]
        entry, _ = cache.query(camera.id, position, normal)
        if entry is not None:
            irradiance = entry.irradiance
            source[y, x] = 1
            cache_hits += 1
        else:
            interpolation = probes.interpolate(position)
            irradiance = interpolation.irradiance
            source[y, x] = 2
            probe_fallbacks += 1
            if interpolation.method == "nearest-legal":
                degraded_fallbacks += 1
            for probe_id in interpolation.probe_ids.tolist():
                if int(probe_id) >= 0:
                    fallback_probe_ids.add(int(probe_id))
        material_index = int(gbuffer.material_index[y, x])
        reflected = geometry.diffuse[material_index] * irradiance / np.pi
        indirect_linear[y, x] = reflected
        final_linear[y, x] = direct_linear[y, x] + reflected

    display = to_display(final_linear)
    stats = {
        "view_id": camera.id,
        "resolution": [gbuffer.height, gbuffer.width],
        "surface_pixels": surface_pixels,
        "cache_hits": cache_hits,
        "cache_misses": surface_pixels - cache_hits,
        "cache_hit_ratio": (
            cache_hits / surface_pixels if surface_pixels else 0.0
        ),
        "probe_fallback_pixels": probe_fallbacks,
        "probe_fallback_ratio": (
            probe_fallbacks / surface_pixels if surface_pixels else 0.0
        ),
        "probe_degraded_pixels": degraded_fallbacks,
        "background_pixels": int(gbuffer.height * gbuffer.width - surface_pixels),
        "composition": "final = direct + (diffuse/pi) * indirect_irradiance",
    }
    return ViewRender(
        view_id=camera.id,
        direct_linear=direct_linear,
        indirect_linear=indirect_linear,
        final_linear=final_linear,
        final_display=display,
        source=source,
        stats=stats,
        fallback_probe_ids=fallback_probe_ids,
    )
