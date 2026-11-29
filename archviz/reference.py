"""Independent higher-sample one-bounce path-traced reference generation."""

from __future__ import annotations

from dataclasses import dataclass
import zlib

import numpy as np

from .geometry import GBuffer, Geometry, build_gbuffer
from .indirect import _seed_mix, evaluate_indirect_irradiance
from .render import direct_lighting_for_gbuffer, to_display
from .scene import Scene


@dataclass
class ReferenceRender:
    view_id: str
    linear: np.ndarray
    display: np.ndarray
    stats: dict


def render_reference_view(
    scene: Scene,
    geometry: Geometry,
    gbuffer: GBuffer,
    camera,
) -> ReferenceRender:
    direct = direct_lighting_for_gbuffer(
        scene,
        geometry,
        gbuffer,
        camera,
        samples_per_light=scene.light_samples_reference,
    )
    final = direct.copy()
    hit_y, hit_x = np.nonzero(gbuffer.hit)
    if len(hit_x):
        positions = gbuffer.position[hit_y, hit_x]
        normals = gbuffer.normal[hit_y, hit_x]
        view_seed = int(zlib.crc32(camera.id.encode("utf-8")) & 0xFFFFFFFF)
        seeds = np.array(
            [
                _seed_mix(scene.seed, view_seed, int(y), int(x), 0x7EFF)
                for y, x in zip(hit_y, hit_x)
            ],
            dtype=np.int64,
        )
        irradiance = evaluate_indirect_irradiance(
            scene,
            geometry,
            positions,
            normals,
            seeds,
            scene.reference_directions,
        )
        materials = gbuffer.material_index[hit_y, hit_x]
        final[hit_y, hit_x] += geometry.diffuse[materials] * irradiance / np.pi
    display = to_display(final)
    return ReferenceRender(
        view_id=camera.id,
        linear=final,
        display=display,
        stats={
            "view_id": camera.id,
            "directions": scene.reference_directions,
            "light_samples": scene.light_samples_reference,
            "path_bounces": 1,
        },
    )


def render_references(scene: Scene, geometry: Geometry) -> dict[str, ReferenceRender]:
    result: dict[str, ReferenceRender] = {}
    for camera in scene.cameras:
        gbuffer = build_gbuffer(scene, camera, geometry)
        result[camera.id] = render_reference_view(scene, geometry, gbuffer, camera)
    return result
