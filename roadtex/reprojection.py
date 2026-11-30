"""Project restored surface textures back through each calibrated camera."""

from __future__ import annotations

import numpy as np

from .geometry import Camera, SurfaceLayout, sample_bilinear, sample_nearest


def reproject_surface(
    camera: Camera, layout: SurfaceLayout, surface_rgb: np.ndarray
) -> tuple[np.ndarray, np.ndarray]:
    height, width = camera.height, camera.width
    vv, uu = np.indices((height, width), dtype=np.float64)
    world, valid = camera.ray_ground_intersection(uu + 0.5, vv + 0.5)
    valid &= layout.inside_world(world)
    atlas_x, atlas_y = layout.world_to_atlas(world)
    rgb = sample_bilinear(surface_rgb, atlas_x, atlas_y, valid)
    result = np.zeros((height, width, 3), dtype=np.float64)
    result[valid] = rgb[valid]
    return np.clip(result, 0.0, 1.0), valid


def sample_atlas_to_view(
    camera: Camera,
    layout: SurfaceLayout,
    atlas: np.ndarray,
    *,
    nearest: bool = False,
) -> tuple[np.ndarray, np.ndarray]:
    height, width = camera.height, camera.width
    vv, uu = np.indices((height, width), dtype=np.float64)
    world, valid = camera.ray_ground_intersection(uu + 0.5, vv + 0.5)
    valid &= layout.inside_world(world)
    atlas_x, atlas_y = layout.world_to_atlas(world)
    if nearest:
        sampled = sample_nearest(atlas, atlas_x, atlas_y, valid)
    else:
        sampled = sample_bilinear(atlas, atlas_x, atlas_y, valid)
    return sampled, valid


def image_atlas_coordinates(
    camera: Camera, layout: SurfaceLayout
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    height, width = camera.height, camera.width
    vv, uu = np.indices((height, width), dtype=np.float64)
    world, valid = camera.ray_ground_intersection(uu + 0.5, vv + 0.5)
    valid &= layout.inside_world(world)
    atlas_x, atlas_y = layout.world_to_atlas(world)
    return atlas_x, atlas_y, valid

