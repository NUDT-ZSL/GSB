"""Multi-view photometric decomposition into diffuse and water-film terms."""

from __future__ import annotations

import numpy as np

from .geometry import Camera, SurfaceLayout
from .imageops import box_filter, grayscale


def camera_grazing_maps(
    layout: SurfaceLayout, cameras: list[Camera]
) -> np.ndarray:
    world = layout.atlas_to_world()
    grazing = np.zeros((len(cameras), layout.height, layout.width), dtype=np.float64)
    for index, camera in enumerate(cameras):
        to_camera = camera.position[None, None, :] - world
        length = np.linalg.norm(to_camera, axis=-1)
        direction_z = to_camera[..., 2] / np.maximum(length, 1e-9)
        grazing[index] = np.clip(1.0 - np.abs(direction_z), 0.0, 1.0)
    return grazing


def decompose_multiview(
    observations: np.ndarray,
    valid: np.ndarray,
    grazing: np.ndarray,
    *,
    outlier_k: float = 1.35,
    outlier_floor: float = 0.032,
    specular_threshold: float = 0.038,
    local_radius: int = 2,
    local_floor: float = 0.020,
) -> dict[str, np.ndarray]:
    """Estimate a shared diffuse texture and per-view water-film highlights."""

    view_count, height, width, _ = observations.shape
    obs_luma = grayscale(observations)
    valid_float = valid.astype(np.float64)
    luma_for_median = np.where(valid, obs_luma, np.nan)
    diffuse_base = np.nanmedian(np.where(valid[..., None], observations, np.nan), axis=0)
    diffuse_base = np.where(np.isfinite(diffuse_base), diffuse_base, 0.0)
    base_luma = grayscale(diffuse_base)
    residual_base = np.maximum(obs_luma - base_luma[None, ...], 0.0)
    residual_base[~valid] = 0.0
    smooth_base = box_filter(residual_base, local_radius)
    camera_gain = 0.76 + 0.24 * grazing
    threshold_map = np.maximum(local_floor, specular_threshold * 0.72) / camera_gain
    specular_masks = (
        valid
        & (smooth_base >= threshold_map)
        & (residual_base >= specular_threshold * 0.42)
        & (grazing >= 0.025)
    )

    clean = valid & ~specular_masks
    clean_count = np.sum(clean, axis=0)
    diffuse = np.sum(np.where(clean[..., None], observations, 0.0), axis=0)
    diffuse = diffuse / np.maximum(clean_count[..., None], 1.0)
    empty_clean = clean_count == 0
    if np.any(empty_clean):
        low_luma = np.nanpercentile(luma_for_median, 25.0, axis=0)
        low_cut = np.where(np.isfinite(low_luma), low_luma, np.inf) + 0.012
        fallback_keep = valid & (obs_luma <= low_cut[None, ...])
        fallback_count = np.sum(fallback_keep, axis=0)
        fallback_color = (
            np.sum(
                np.where(fallback_keep[..., None], observations, 0.0), axis=0
            )
            / np.maximum(fallback_count[..., None], 1.0)
        )
        diffuse = np.where(empty_clean[..., None], fallback_color, diffuse)
    diffuse = np.clip(diffuse, 0.0, 1.0)
    confidence = clean_count / np.maximum(np.sum(valid, axis=0), 1)

    diffuse_luma = grayscale(diffuse)
    residual_luma = np.maximum(obs_luma - diffuse_luma[None, ...], 0.0)
    residual_luma[~valid] = 0.0
    smooth_residual = box_filter(residual_luma, local_radius)
    specular_masks = (
        valid
        & (smooth_residual >= threshold_map)
        & (residual_luma >= specular_threshold * 0.42)
        & (grazing >= 0.025)
    )
    specular_strength = np.max(np.where(specular_masks, residual_luma, 0.0), axis=0)
    surface_specular_mask = np.any(specular_masks, axis=0)
    return {
        "diffuse": diffuse,
        "confidence": confidence,
        "specular_masks": specular_masks,
        "surface_specular_mask": surface_specular_mask,
        "specular_strength": specular_strength,
        "residual_luma": residual_luma,
        "threshold_map": threshold_map,
        "valid_float": valid_float,
    }
