"""PCF shadow sampling, frame compositing and seam quality metrics."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .cascade import SplitPlan, cascade_weights
from .config import LightConfig, RenderConfig, SeamConfig
from .light import LightCascade


def pcf_taps(count: int, radius_texels: float) -> np.ndarray:
    count = max(1, int(count))
    indices = np.arange(count, dtype=np.float64)
    golden_angle = np.pi * (3.0 - np.sqrt(5.0))
    angles = indices * golden_angle
    radii = np.sqrt((indices + 0.5) / count) * float(radius_texels)
    return np.stack((radii * np.cos(angles), radii * np.sin(angles)), axis=1)


def evaluate_cascade_factor(
    light: LightCascade,
    world_positions: np.ndarray,
    normals: np.ndarray,
    valid: np.ndarray,
    render_config: RenderConfig,
    light_config: LightConfig,
    seed: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Return camera-resolution PCF lit factor and inside-map mask."""
    height, width = valid.shape
    factor = np.ones((height, width), dtype=np.float32)
    inside_map = np.zeros((height, width), dtype=bool)
    if not np.any(valid):
        return factor, inside_map

    positions = world_positions[valid].astype(np.float64)
    surface_normals = normals[valid].astype(np.float64)
    normal_lengths = np.linalg.norm(surface_normals, axis=1, keepdims=True)
    surface_normals = surface_normals / np.maximum(normal_lengths, 1e-12)
    biased_positions = positions + surface_normals * float(light_config.normal_bias)
    coords = light.basis.coordinates(biased_positions)
    light_x = coords[:, 0]
    light_y = coords[:, 1]
    light_depth = coords[:, 2]

    u = (light_x - light.left) / max(light.side, 1e-12)
    v = (light_y - light.bottom) / max(light.side, 1e-12)
    inside = (u >= -1e-4) & (u <= 1.0 + 1e-4) & (v >= -1e-4) & (v <= 1.0 + 1e-4)
    inside_map[valid] = inside
    if not np.any(inside):
        return factor, inside_map

    texel_radius = float(render_config.pcf_radius_world) / max(light.texel_world, 1e-9)
    texel_radius = float(np.clip(texel_radius, 0.35, float(render_config.pcf_radius_max_texels)))
    taps = pcf_taps(int(render_config.pcf_taps), texel_radius)
    base_x = u * light.resolution
    base_y = (1.0 - v) * light.resolution
    depth_map = light.depth_map
    assert depth_map is not None
    occluded_sum = np.zeros(int(np.count_nonzero(inside)), dtype=np.float32)
    inside_indices = np.where(valid)
    valid_flat_positions = np.flatnonzero(valid.ravel())
    inside_flat = valid_flat_positions[inside]
    flat_factor = factor.ravel()

    for tap_x, tap_y in taps:
        sample_x = np.rint(base_x[inside] + float(tap_x)).astype(np.int64)
        sample_y = np.rint(base_y[inside] + float(tap_y)).astype(np.int64)
        sample_x = np.clip(sample_x, 0, light.resolution - 1)
        sample_y = np.clip(sample_y, 0, light.resolution - 1)
        blocker = depth_map[sample_y, sample_x]
        occluded = (light_depth[inside] - float(light_config.bias)) > blocker
        occluded_sum += occluded.astype(np.float32)

    tap_count = max(1, len(taps))
    lit_factor = 1.0 - occluded_sum / tap_count
    flat_factor[inside_flat] = np.clip(lit_factor, 0.0, 1.0).astype(np.float32)
    factor = flat_factor.reshape(height, width)
    return factor, inside_map


def composite_shadow(
    depth_buffer: np.ndarray,
    world_positions: np.ndarray,
    camera_normals: np.ndarray,
    plan: SplitPlan,
    light_cascades: list[LightCascade],
    render_config: RenderConfig,
    light_config: LightConfig,
    seed: int,
) -> tuple[np.ndarray, list[np.ndarray], np.ndarray]:
    valid = np.isfinite(depth_buffer) & (depth_buffer > 0.0)
    factors: list[np.ndarray] = []
    inside_masks: list[np.ndarray] = []
    for light in light_cascades:
        factor, inside = evaluate_cascade_factor(
            light,
            world_positions,
            camera_normals,
            valid,
            render_config,
            light_config,
            seed + light.cascade_id * 97,
        )
        factors.append(factor)
        inside_masks.append(inside)
    weights = cascade_weights(depth_buffer, plan)
    final_shadow = np.sum(weights * np.stack(factors, axis=0), axis=0).astype(np.float32)
    final_shadow = np.clip(final_shadow, 0.0, 1.0)
    return final_shadow, factors, weights


def shade_frame(
    camera_color: np.ndarray,
    camera_normal: np.ndarray,
    camera_depth: np.ndarray,
    shadow_factor: np.ndarray,
    light_config: LightConfig,
    render_config: RenderConfig,
) -> tuple[np.ndarray, np.ndarray]:
    toward_light = -np.asarray(light_config.direction, dtype=np.float64)
    toward_light = toward_light / max(np.linalg.norm(toward_light), 1e-12)
    normals = camera_normal.astype(np.float64)
    normal_lengths = np.linalg.norm(normals, axis=-1, keepdims=True)
    normals = normals / np.maximum(normal_lengths, 1e-12)
    ndl = np.maximum(np.sum(normals * toward_light[None, None, :], axis=-1), 0.0)
    direct = float(render_config.directional_intensity) * ndl[..., None] * np.asarray(light_config.color)
    ambient = float(render_config.ambient)

    geometry_mask = np.isfinite(camera_depth) & (camera_depth > 0.0)
    albedo = np.clip(camera_color.astype(np.float64), 0.0, 1.0)
    base_lit = albedo * (ambient + direct)
    final_lit = albedo * (ambient + direct * np.clip(shadow_factor[..., None].astype(np.float64), 0.0, 1.0))

    base_rgb = np.empty(camera_color.shape, dtype=np.uint8)
    final_rgb = np.empty(camera_color.shape, dtype=np.uint8)
    base_rgb[geometry_mask] = np.clip(np.round(base_lit[geometry_mask] * 255.0), 0, 255).astype(np.uint8)
    final_rgb[geometry_mask] = np.clip(np.round(final_lit[geometry_mask] * 255.0), 0, 255).astype(np.uint8)
    background = np.clip(np.round(np.asarray(camera_color[~geometry_mask], dtype=np.float64) * 255.0), 0, 255).astype(np.uint8)
    base_rgb[~geometry_mask] = background
    final_rgb[~geometry_mask] = background
    return base_rgb, final_rgb


def box_blur_1d(values: np.ndarray, radius: int) -> np.ndarray:
    radius = max(0, int(radius))
    if radius == 0:
        return values.copy()
    padded = np.pad(values, radius, mode="edge")
    cumulative = np.concatenate(([0.0], np.cumsum(padded, dtype=np.float64)))
    width = 2 * radius + 1
    return (cumulative[width:] - cumulative[:-width]) / width


def box_blur_2d(image: np.ndarray, radius: int) -> np.ndarray:
    temporary = np.apply_along_axis(box_blur_1d, 0, image.astype(np.float64), radius)
    return np.apply_along_axis(box_blur_1d, 1, temporary, radius)


@dataclass
class SeamReport:
    metrics: list[dict[str, Any]]
    violations: list[dict[str, Any]]
    step_maps: list[np.ndarray]


def compute_seam_report(
    plan: SplitPlan,
    factors: list[np.ndarray],
    final_shadow: np.ndarray,
    depth_buffer: np.ndarray,
    seam_config: SeamConfig,
) -> SeamReport:
    valid = np.isfinite(depth_buffer) & (depth_buffer > 0.0)
    metrics: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    step_maps: list[np.ndarray] = []

    gradient_y, gradient_x = np.gradient(final_shadow.astype(np.float64))
    final_gradient = np.hypot(gradient_x, gradient_y)

    for band in plan.bands:
        mask = valid & (depth_buffer >= band.overlap_near) & (depth_buffer <= band.overlap_far)
        near_factor = factors[band.near_cascade_id].astype(np.float64)
        far_factor = factors[band.far_cascade_id].astype(np.float64)
        step_map = np.zeros(depth_buffer.shape, dtype=np.float32)
        if np.any(mask):
            step_values = np.abs(near_factor - far_factor)
            step_map[mask] = step_values[mask].astype(np.float32)
            values = step_map[mask]
            headline = float(np.percentile(values, seam_config.metric_percentile))
            mean_step = float(np.mean(values))
            p95 = float(np.percentile(values, 95.0))
            max_step = float(np.max(values))
            high_frequency = step_map - box_blur_2d(step_map, 2)
            stripe_strength = float(np.sqrt(np.mean(high_frequency[mask] ** 2)))
            final_gradient_rms = float(np.sqrt(np.mean(final_gradient[mask] ** 2)))
            hotspot_pixels = int(np.count_nonzero(values > seam_config.luminance_tolerance))
        else:
            headline = mean_step = p95 = max_step = stripe_strength = final_gradient_rms = 0.0
            hotspot_pixels = 0

        step_exceeds = headline > float(seam_config.luminance_tolerance)
        stripe_exceeds = stripe_strength > float(seam_config.stripe_tolerance)
        item = {
            "pair_id": f"cascade_{band.near_cascade_id}_cascade_{band.far_cascade_id}",
            "near_cascade_id": band.near_cascade_id,
            "far_cascade_id": band.far_cascade_id,
            "boundary_depth": band.boundary_depth,
            "transition_width_requested": band.requested_width,
            "transition_width_effective": band.effective_width,
            "overlap_near_depth": band.overlap_near,
            "overlap_far_depth": band.overlap_far,
            "sample_pixels": int(np.count_nonzero(mask)),
            "luminance_step_percentile": seam_config.metric_percentile,
            "luminance_step": headline,
            "luminance_step_mean": mean_step,
            "luminance_step_p95": p95,
            "luminance_step_max": max_step,
            "stripe_strength_rms": stripe_strength,
            "final_gradient_rms": final_gradient_rms,
            "hotspot_pixels": hotspot_pixels,
            "luminance_tolerance": float(seam_config.luminance_tolerance),
            "stripe_tolerance": float(seam_config.stripe_tolerance),
            "luminance_exceeds": bool(step_exceeds),
            "stripe_exceeds": bool(stripe_exceeds),
            "exceeds_tolerance": bool(step_exceeds or stripe_exceeds),
        }
        metrics.append(item)
        step_maps.append(step_map)
        if item["exceeds_tolerance"]:
            violations.append(item)

    return SeamReport(metrics=metrics, violations=violations, step_maps=step_maps)
