"""Initial and importance-guided Monte Carlo caustic accumulation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .lights import LightSet, projected_light_terms
from .optics import PixelOptics


@dataclass
class SamplingResult:
    irradiance: np.ndarray
    initial_irradiance: np.ndarray
    variance: np.ndarray
    standard_error: np.ndarray
    initial_variance: np.ndarray
    initial_standard_error: np.ndarray
    sample_count: np.ndarray
    initial_sample_count: np.ndarray
    high_variance_mask: np.ndarray
    insufficient_mask: np.ndarray
    resampled_mask: np.ndarray
    effective_sample_size: np.ndarray
    initial_directions: np.ndarray | None = None
    resample_weight_summary: dict[str, float] | None = None


def _gaussian_2d(x: np.ndarray, y: np.ndarray, sigma: np.ndarray) -> np.ndarray:
    safe = np.maximum(sigma, 1e-12)
    return np.exp(-0.5 * (x * x + y * y) / (safe * safe)) / (2.0 * np.pi * safe * safe)


def draw_standard_normal_offsets(
    pixel_indices: np.ndarray,
    sample_count: int,
    seed: int,
    view_index: int,
    phase: int,
) -> np.ndarray:
    """Per-pixel deterministic normal draws, independent of light parameters."""

    result = np.empty((pixel_indices.size, sample_count, 2), dtype=np.float64)
    for row, pixel in enumerate(pixel_indices):
        rng = np.random.default_rng(np.random.SeedSequence([int(seed), int(view_index), int(phase), int(pixel)]))
        result[row] = rng.standard_normal((sample_count, 2))
    return result


def _draw_importance_offsets(
    pixel_indices: np.ndarray,
    sample_count: int,
    seed: int,
    view_index: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    m = pixel_indices.size
    component = np.empty((m, sample_count), dtype=np.float64)
    base_unit = np.empty((m, sample_count, 2), dtype=np.float64)
    prop_unit = np.empty((m, sample_count, 2), dtype=np.float64)
    for row, pixel in enumerate(pixel_indices):
        rng = np.random.default_rng(np.random.SeedSequence([int(seed), int(view_index), 23, int(pixel)]))
        component[row] = rng.uniform(size=sample_count)
        base_unit[row] = rng.standard_normal((sample_count, 2))
        prop_unit[row] = rng.standard_normal((sample_count, 2))
    return component, base_unit, prop_unit, None


def sample_hits_for_light(
    offsets: np.ndarray,
    terms: dict[str, np.ndarray],
    intensity: float,
) -> np.ndarray:
    hit = (
        (np.abs(offsets[..., 0] - terms["cx"][:, None]) <= terms["hx"][:, None])
        & (np.abs(offsets[..., 1] - terms["cy"][:, None]) <= terms["hy"][:, None])
        & terms["front"][:, None]
    )
    return hit.astype(np.float64) * float(intensity)


def _hit_contributions(offsets: np.ndarray, optics: PixelOptics, lights: LightSet) -> np.ndarray:
    y = np.zeros(offsets.shape[:-1], dtype=np.float64)
    for light_index in range(lights.count):
        terms = {key: value[0, ..., light_index] for key, value in optics.light_terms.items()}
        y += sample_hits_for_light(offsets, terms, float(lights.intensity[light_index]))
    return y


def initial_direction_collection(
    optics: PixelOptics, offsets: np.ndarray, counts: np.ndarray
) -> np.ndarray:
    dx = offsets[..., 0][..., None]
    dy = offsets[..., 1][..., None]
    sigma = optics.sigma[0][:, None, None]
    directions = optics.reflected[0][:, None, :] + sigma * (
        dx * optics.e1[0][:, None, :] + dy * optics.e2[0][:, None, :]
    )
    directions /= np.linalg.norm(directions, axis=-1, keepdims=True)
    return directions.astype(np.float32)


def run_sampling(
    optics: PixelOptics,
    lights: LightSet,
    sample_budget_map: np.ndarray,
    seed: int,
    view_index: int,
    sampling_config: dict[str, Any],
    selected_pixels: np.ndarray | None = None,
    store_initial_directions: bool = False,
) -> SamplingResult:
    height, width = optics.valid.shape
    total_pixels = height * width
    if selected_pixels is None:
        selected = np.arange(total_pixels, dtype=np.int64)
        full_selection = True
    else:
        selected = np.asarray(selected_pixels, dtype=np.int64).reshape(-1)
        full_selection = selected.size == total_pixels and bool(np.all(selected == np.arange(total_pixels)))

    valid_flat = optics.valid.reshape(-1)
    sigma_flat = optics.sigma.reshape(-1)
    points_flat = optics.points.reshape(-1, 3)
    reflected_flat = optics.reflected.reshape(-1, 3)
    e1_flat = optics.e1.reshape(-1, 3)
    e2_flat = optics.e2.reshape(-1, 3)
    terms_flat = {key: value.reshape(-1, lights.count) for key, value in optics.light_terms.items()}
    budget_flat = sample_budget_map.reshape(-1)

    sub_optics = PixelOptics(
        points=points_flat[selected].reshape(1, -1, 3),
        normals=optics.normals.reshape(-1, 3)[selected].reshape(1, -1, 3),
        valid=valid_flat[selected].reshape(1, -1),
        camera_rays=optics.camera_rays.reshape(-1, 3)[selected].reshape(1, -1, 3),
        reflected=reflected_flat[selected].reshape(1, -1, 3),
        e1=e1_flat[selected].reshape(1, -1, 3),
        e2=e2_flat[selected].reshape(1, -1, 3),
        sigma=sigma_flat[selected].reshape(1, -1),
        normal_diff=optics.normal_diff.reshape(-1)[selected].reshape(1, -1),
        light_terms={
            key: value[selected].reshape(1, -1, lights.count) for key, value in terms_flat.items()
        },
    )
    m = selected.size
    counts = budget_flat[selected].astype(np.int64)
    n_max = int(np.max(counts)) if counts.size else 1
    offsets = draw_standard_normal_offsets(selected, n_max, seed, view_index, phase=11)
    offsets *= sigma_flat[selected][:, None, None]
    sample_mask = np.arange(n_max)[None, :] < counts[:, None]
    initial_y = _hit_contributions(offsets, sub_optics, lights)
    initial_y *= sample_mask & valid_flat[selected][:, None]

    initial_mean = np.sum(initial_y, axis=1) / counts
    sumsq = np.sum(initial_y * initial_y, axis=1)
    initial_var = np.zeros_like(initial_mean)
    enough = counts > 1
    initial_var[enough] = np.maximum(
        (sumsq[enough] - counts[enough] * initial_mean[enough] ** 2) / (counts[enough] - 1), 0.0
    )
    initial_se = np.sqrt(initial_var / np.maximum(counts, 1))
    high_variance = initial_var > float(sampling_config["variance_threshold"])
    insufficient = high_variance | (initial_se > float(sampling_config["standard_error_threshold"]))
    high_variance &= valid_flat[selected]
    insufficient &= valid_flat[selected]

    final_mean = initial_mean.copy()
    final_var = initial_var.copy()
    final_se = initial_se.copy()
    final_count = counts.astype(np.int64)
    effective_n = counts.astype(np.float64)
    resampled = np.zeros(m, dtype=bool)
    weight_summary = None

    resample_count = int(sampling_config["resample_samples"])
    high_rows = np.flatnonzero(insufficient)
    if high_rows.size > 0:
        resampled[high_rows] = True
        resample_pixels = selected[high_rows]
        component_random, base_unit, prop_unit, _ = _draw_importance_offsets(
            resample_pixels, resample_count, seed, view_index
        )
        alpha = float(sampling_config["importance_alpha"])
        sigma_scale = float(sampling_config["importance_sigma_scale"])
        sig_high = sigma_flat[resample_pixels]

        success = initial_y[high_rows] > 0.0
        success_count = np.sum(success, axis=1)
        weighted_x = np.sum(np.where(success, offsets[high_rows, :, 0], 0.0), axis=1)
        weighted_y = np.sum(np.where(success, offsets[high_rows, :, 1], 0.0), axis=1)
        center_x = np.where(success_count > 0, weighted_x / np.maximum(success_count, 1), 0.0)
        center_y = np.where(success_count > 0, weighted_y / np.maximum(success_count, 1), 0.0)
        sigma_prop = sig_high * sigma_scale

        component = component_random < alpha
        res_offsets = np.where(
            component[..., None],
            sig_high[:, None, None] * base_unit,
            np.stack([center_x, center_y], axis=1)[:, None, :] + sigma_prop[:, None, None] * prop_unit,
        )
        f0 = _gaussian_2d(res_offsets[..., 0], res_offsets[..., 1], sig_high[:, None])
        f1 = _gaussian_2d(
            res_offsets[..., 0] - center_x[:, None],
            res_offsets[..., 1] - center_y[:, None],
            sigma_prop[:, None],
        )
        q = alpha * f0 + (1.0 - alpha) * f1
        importance_weights = f0 / np.maximum(q, 1e-300)

        resample_y = _hit_contributions(
            res_offsets,
            PixelOptics(
                points=sub_optics.points[:, high_rows, :],
                normals=sub_optics.normals[:, high_rows, :],
                valid=sub_optics.valid[:, high_rows],
                camera_rays=sub_optics.camera_rays[:, high_rows, :],
                reflected=sub_optics.reflected[:, high_rows, :],
                e1=sub_optics.e1[:, high_rows, :],
                e2=sub_optics.e2[:, high_rows, :],
                sigma=sub_optics.sigma[:, high_rows],
                normal_diff=sub_optics.normal_diff[:, high_rows],
                light_terms={
                    key: value[:, high_rows, :] for key, value in sub_optics.light_terms.items()
                },
            ),
            lights,
        )
        init_count_high = counts[high_rows]
        init_sum_high = np.sum(initial_y[high_rows], axis=1)
        sum_w = np.sum(importance_weights, axis=1)
        sum_wy = np.sum(importance_weights * resample_y, axis=1)
        total_w = init_count_high.astype(np.float64) + sum_w
        merged_mean = (init_sum_high + sum_wy) / total_w
        init_residual = (
            np.sum(initial_y[high_rows] ** 2, axis=1)
            - 2.0 * merged_mean * init_sum_high
            + init_count_high * merged_mean**2
        )
        imp_residual = np.sum(
            (importance_weights * (resample_y - merged_mean[:, None])) ** 2, axis=1
        )
        residual_sum = np.maximum(init_residual + imp_residual, 0.0)
        merged_var = residual_sum / np.maximum(total_w - 1.0, 1.0)
        merged_se = np.sqrt(residual_sum) / np.maximum(total_w, 1.0)
        effective = total_w**2 / (init_count_high.astype(np.float64) + np.sum(importance_weights**2, axis=1))

        final_mean[high_rows] = merged_mean
        final_var[high_rows] = merged_var
        final_se[high_rows] = merged_se
        final_count[high_rows] = init_count_high + resample_count
        effective_n[high_rows] = effective
        weight_summary = {
            "minimum": float(np.min(importance_weights)),
            "mean": float(np.mean(importance_weights)),
            "maximum": float(np.max(importance_weights)),
            "resampled_pixels": int(high_rows.size),
        }
    else:
        weight_summary = {
            "minimum": 0.0,
            "mean": 0.0,
            "maximum": 0.0,
            "resampled_pixels": 0,
        }

    shape = (height, width)
    if full_selection:
        def full(array: np.ndarray) -> np.ndarray:
            return np.asarray(array).reshape(shape)

        irradiance = full(final_mean)
        initial_irradiance = full(initial_mean)
        variance = full(final_var)
        standard_error = full(final_se)
        initial_variance = full(initial_var)
        initial_standard_error = full(initial_se)
        sample_count = full(final_count)
        initial_sample_count = full(counts)
        high_mask = full(high_variance)
        insufficient_mask = full(insufficient)
        resampled_mask = full(resampled)
        effective_sample_size = full(effective_n)
    else:
        def scatter(array: np.ndarray, fill: float = 0.0) -> np.ndarray:
            result = np.full(total_pixels, fill, dtype=np.asarray(array).dtype)
            result[selected] = array
            return result.reshape(shape)

        irradiance = scatter(final_mean, np.nan)
        initial_irradiance = scatter(initial_mean, np.nan)
        variance = scatter(final_var, np.nan)
        standard_error = scatter(final_se, np.nan)
        initial_variance = scatter(initial_var, np.nan)
        initial_standard_error = scatter(initial_se, np.nan)
        sample_count = scatter(final_count, 0)
        initial_sample_count = scatter(counts, 0)
        high_mask = scatter(high_variance, False)
        insufficient_mask = scatter(insufficient, False)
        resampled_mask = scatter(resampled, False)
        effective_sample_size = scatter(effective_n, np.nan)

    directions = None
    if store_initial_directions and full_selection:
        directions = initial_direction_collection(sub_optics, offsets, counts).reshape(
            height, width, n_max, 3
        )

    return SamplingResult(
        irradiance=irradiance,
        initial_irradiance=initial_irradiance,
        variance=variance,
        standard_error=standard_error,
        initial_variance=initial_variance,
        initial_standard_error=initial_standard_error,
        sample_count=sample_count,
        initial_sample_count=initial_sample_count,
        high_variance_mask=high_mask,
        insufficient_mask=insufficient_mask,
        resampled_mask=resampled_mask,
        effective_sample_size=effective_sample_size,
        initial_directions=directions,
        resample_weight_summary=weight_summary,
    )


def changed_light_sample_difference(
    optics: PixelOptics,
    old_light: LightSet,
    new_light: LightSet,
    old_index_in_new_set: int,
    sample_budget_map: np.ndarray,
    old_resampled_mask: np.ndarray,
    all_lights: LightSet,
    sampling_config: dict[str, Any],
    seed: int,
    view_index: int,
) -> tuple[np.ndarray, np.ndarray]:
    """Return affected pixel mask and per-pixel max sample-weight change."""

    height, width = optics.valid.shape
    total = height * width
    pixels = np.arange(total, dtype=np.int64)
    counts = sample_budget_map.reshape(-1).astype(np.int64)
    n_max = int(np.max(counts))
    sigma_flat = optics.sigma.reshape(-1)
    offsets = draw_standard_normal_offsets(pixels, n_max, seed, view_index, phase=11)
    offsets *= sigma_flat[:, None, None]
    valid_samples = np.arange(n_max)[None, :] < counts[:, None]

    terms = projected_light_terms(
        optics.points.reshape(1, -1, 3),
        optics.reflected.reshape(1, -1, 3),
        optics.e1.reshape(1, -1, 3),
        optics.e2.reshape(1, -1, 3),
        old_light,
    )
    old_terms = {key: value[..., 0].reshape(-1) for key, value in terms.items()}
    old_y = sample_hits_for_light(offsets, old_terms, float(old_light.intensity[0]))

    new_terms_all = projected_light_terms(
        optics.points.reshape(1, -1, 3),
        optics.reflected.reshape(1, -1, 3),
        optics.e1.reshape(1, -1, 3),
        optics.e2.reshape(1, -1, 3),
        new_light,
    )
    new_terms = {key: value[..., old_index_in_new_set].reshape(-1) for key, value in new_terms_all.items()}
    new_y = sample_hits_for_light(offsets, new_terms, float(new_light.intensity[old_index_in_new_set]))

    delta = np.abs(new_y - old_y) * valid_samples
    max_delta = np.max(delta, axis=1)
    affected = max_delta > 1e-14

    # Importance-resampling rays are part of the estimator too.  A moved lamp
    # can be hit by those rays even when none of the initial samples hit it.
    resampled_pixels = np.flatnonzero(old_resampled_mask.reshape(-1) & optics.valid.reshape(-1))
    if resampled_pixels.size:
        total_y = np.zeros((resampled_pixels.size, n_max), dtype=np.float64)
        for light_index in range(all_lights.count):
            resampled_terms = {
                key: value.reshape(-1, all_lights.count)[resampled_pixels, light_index]
                for key, value in optics.light_terms.items()
            }
            total_y += sample_hits_for_light(
                offsets[resampled_pixels], resampled_terms, float(all_lights.intensity[light_index])
            )
        resample_count = int(sampling_config["resample_samples"])
        component_random, base_unit, prop_unit, _ = _draw_importance_offsets(
            resampled_pixels, resample_count, seed, view_index
        )
        alpha = float(sampling_config["importance_alpha"])
        sigma_scale = float(sampling_config["importance_sigma_scale"])
        sig_high = sigma_flat[resampled_pixels]
        success = total_y > 0.0
        success_count = np.sum(success, axis=1)
        mean_x = np.sum(np.where(success, offsets[resampled_pixels, :, 0], 0.0), axis=1) / np.maximum(
            success_count, 1
        )
        mean_y = np.sum(np.where(success, offsets[resampled_pixels, :, 1], 0.0), axis=1) / np.maximum(
            success_count, 1
        )
        center_x = np.where(success_count > 0, mean_x, 0.0)
        center_y = np.where(success_count > 0, mean_y, 0.0)
        sigma_prop = sig_high * sigma_scale
        component = component_random < alpha
        res_offsets = np.where(
            component[..., None],
            sig_high[:, None, None] * base_unit,
            np.stack([center_x, center_y], axis=1)[:, None, :] + sigma_prop[:, None, None] * prop_unit,
        )
        old_terms_resampled = {key: value[resampled_pixels] for key, value in old_terms.items()}
        new_terms_resampled = {key: value[resampled_pixels] for key, value in new_terms.items()}
        old_res_y = sample_hits_for_light(res_offsets, old_terms_resampled, float(old_light.intensity[0]))
        new_res_y = sample_hits_for_light(
            res_offsets, new_terms_resampled, float(new_light.intensity[old_index_in_new_set])
        )
        res_delta = np.abs(new_res_y - old_res_y)
        res_max = np.max(res_delta, axis=1)
        max_delta[resampled_pixels] = np.maximum(max_delta[resampled_pixels], res_max)
        affected[resampled_pixels] |= res_max > 1e-14
    return affected.reshape(height, width), max_delta.reshape(height, width)
