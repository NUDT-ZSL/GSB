"""Depth-layered refocus synthesis with disk diffusion."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from . import SYNTHESIS_VERSION
from .calibration import CalibrationResult
from .config import FocusCandidate, FocusConfig
from .estimator import FrameRadiusResult
from .imageops import (
    clipped_laplacian_energy,
    convolve2d,
    disk_kernel,
    gradient_energy,
    normalized_extract,
    richardson_lucy_deconvolve,
    weighted_mean,
)
from .validation import FrameRecord


@dataclass
class RefocusResult:
    frame_id: int
    focus_id: str
    focus_depth: float
    target_layer: int
    image: np.ndarray
    layer_weights: np.ndarray
    transition_mask: np.ndarray
    desired_sigma: np.ndarray
    disk_radius: np.ndarray
    metrics: dict[str, Any]
    mask_version: str
    synthesis_version: str = SYNTHESIS_VERSION

    def as_arrays(self) -> dict[str, np.ndarray]:
        return {
            "frame_id": np.asarray(self.frame_id, dtype=np.int32),
            "focus_id": np.asarray(self.focus_id),
            "focus_depth": np.asarray(self.focus_depth, dtype=np.float32),
            "target_layer": np.asarray(self.target_layer, dtype=np.int32),
            "image": self.image.astype(np.float32),
            "layer_weights": self.layer_weights.astype(np.float32),
            "transition_mask": self.transition_mask.astype(np.float32),
            "desired_sigma": self.desired_sigma.astype(np.float32),
            "disk_radius": self.disk_radius.astype(np.float32),
            "mask_version": np.asarray(self.mask_version),
            "synthesis_version": np.asarray(self.synthesis_version),
        }


def synthesize_refocus(
    frame: FrameRecord,
    radius_result: FrameRadiusResult,
    candidate: FocusCandidate,
    focus_config: FocusConfig,
    calibration: CalibrationResult,
    *,
    deconvolution_iterations: int = 10,
    max_target_gain: float = 3.0,
    max_desired_sigma: float = 5.5,
) -> RefocusResult:
    depths = np.asarray(focus_config.layer_depths, dtype=np.float64)
    layers = frame.layer_count
    input_radii = radius_result.synthesis_radii
    input_gaps = np.abs(depths - frame.focus_depth)
    output_gaps = np.abs(depths - candidate.depth)

    usable = input_gaps > 0.10
    if np.any(usable):
        ratios = input_radii[usable] / input_gaps[usable]
        aperture_scale = float(np.median(ratios))
    else:
        aperture_scale = float(np.median(input_radii))
    aperture_scale = float(np.clip(aperture_scale, 0.0, max_desired_sigma))
    desired_sigma = np.clip(aperture_scale * output_gaps, 0.0, max_desired_sigma)
    desired_sigma[candidate.target_layer] = 0.0

    disk_radii = np.sqrt(2.0) * desired_sigma
    processed_layers = np.zeros(
        (frame.height, frame.width, layers, frame.image.shape[2]), dtype=np.float64
    )
    sharpness_before = []
    sharpness_after = []
    for layer_index in range(layers):
        support = frame.depth_masks[:, :, layer_index].astype(np.float64)
        core = frame.layer_valid_masks[:, :, layer_index] & frame.valid_mask
        extracted = _layer_observation(frame.image, support)
        input_sigma = float(input_radii[layer_index])
        target_sigma = float(desired_sigma[layer_index])
        if layer_index == candidate.target_layer:
            processed = richardson_lucy_deconvolve(
                extracted,
                input_sigma,
                iterations=deconvolution_iterations,
                clip_min=-0.08,
                clip_max=1.08,
            )
            if int(core.sum()) > 32:
                before_energy = clipped_laplacian_energy(
                    frame.image, core.astype(np.float64)
                )
                processed, cap_applied = _limit_sharpness_gain(
                    processed,
                    extracted,
                    core.astype(np.float64),
                    before_energy,
                    max_target_gain,
                )
            else:
                cap_applied = False
        else:
            additional_sigma = float(
                np.sqrt(max(target_sigma * target_sigma - input_sigma * input_sigma, 0.0))
            )
            if additional_sigma > 0.12:
                kernel = disk_kernel(float(np.sqrt(2.0) * additional_sigma))
                processed = convolve2d(extracted, kernel)
            else:
                processed = extracted
            cap_applied = False
        processed_layers[:, :, layer_index, :] = processed
        if layer_index == candidate.target_layer and int(core.sum()) > 32:
            sharpness_before.append(
                clipped_laplacian_energy(frame.image, core.astype(np.float64))
            )
            sharpness_after.append(
                clipped_laplacian_energy(processed, core.astype(np.float64))
            )

    weights = _blend_weights(frame.depth_masks, depths, candidate.depth)
    output = np.sum(processed_layers * weights[:, :, :, None], axis=2)
    output = np.clip(output, 0.0, 1.0).astype(np.float32)
    transition = _transition_mask(weights)

    target_core = (
        frame.layer_valid_masks[:, :, candidate.target_layer] & frame.valid_mask
    )
    before_energy = float(sharpness_before[0]) if sharpness_before else float("nan")
    after_energy = float(sharpness_after[0]) if sharpness_after else float("nan")
    gain_ratio = (
        float(after_energy / before_energy)
        if np.isfinite(before_energy) and before_energy > 1e-12
        else float("nan")
    )
    background_indices = (
        [layers - 1] if candidate.target_layer != layers - 1 else []
    )
    if background_indices:
        background_weights = np.zeros_like(target_core, dtype=np.float64)
        for index in background_indices:
            background_weights += (
                frame.layer_valid_masks[:, :, index] & frame.valid_mask
            ).astype(np.float64)
        background_weights = background_weights > 0
        bg_before = weighted_mean(gradient_energy(frame.image, 0.6), background_weights)
        bg_after = weighted_mean(gradient_energy(output, 0.6), background_weights)
        background_mean_desired_sigma = float(np.mean(desired_sigma[background_indices]))
    else:
        # The farthest background layer is itself the target: diffusion is zero.
        bg_before = bg_after = float("nan")
        background_mean_desired_sigma = 0.0
    if background_indices:
        bg_ratio = (
            float(bg_after / bg_before)
            if np.isfinite(bg_before) and bg_before > 1e-12
            else float("nan")
        )
    else:
        bg_ratio = 1.0
    metrics = {
        "target_layer": int(candidate.target_layer),
        "target_layer_sharpness_before": before_energy,
        "target_layer_sharpness_after": after_energy,
        "target_sharpness_gain_ratio": gain_ratio,
        "target_sharpness_improved": bool(
            np.isfinite(gain_ratio) and gain_ratio > 1.0
        ),
        "background_diffusion_sigma_px": background_mean_desired_sigma,
        "background_high_frequency_ratio": bg_ratio,
        "background_diffusion_controlled": bool(
            np.isfinite(bg_ratio) and bg_ratio <= 1.12
        ),
        "aperture_scale_px_per_depth": aperture_scale,
        "input_sigma": input_radii.tolist(),
        "desired_sigma": desired_sigma.tolist(),
        "disk_radius": disk_radii.tolist(),
        "target_valid_pixels": int(target_core.sum()),
        "kernel": "circular_disk",
        "deconvolution": "richardson_lucy",
        "deconvolution_iterations": deconvolution_iterations,
        "target_gain_cap": max_target_gain,
        "target_gain_cap_applied": bool(cap_applied),
    }
    return RefocusResult(
        frame_id=frame.frame_id,
        focus_id=candidate.id,
        focus_depth=float(candidate.depth),
        target_layer=int(candidate.target_layer),
        image=output,
        layer_weights=weights.astype(np.float32),
        transition_mask=transition.astype(np.float32),
        desired_sigma=desired_sigma.astype(np.float32),
        disk_radius=disk_radii.astype(np.float32),
        metrics=metrics,
        mask_version=frame.mask_version,
    )


def _blend_weights(
    masks: np.ndarray, depths: np.ndarray, focus_depth: float
) -> np.ndarray:
    depth_span = max(float(np.max(depths) - np.min(depths)), 1e-6)
    transition_sigma = max(depth_span / 5.0, 0.08)
    affinity = np.exp(-((depths - focus_depth) ** 2) / (2.0 * transition_sigma**2))
    weights = masks.astype(np.float64) * (0.96 + 0.08 * affinity)[None, None, :]
    denominator = np.maximum(weights.sum(axis=2, keepdims=True), 1e-9)
    return (weights / denominator).astype(np.float64)


def _transition_mask(weights: np.ndarray) -> np.ndarray:
    # Low maximum confidence means a pixel sits on or near a layer boundary.
    return np.clip(1.0 - np.max(weights, axis=2), 0.0, 1.0)


def _layer_observation(image: np.ndarray, support: np.ndarray) -> np.ndarray:
    filled = normalized_extract(image, support, fill_sigma=2.0)
    inside = support[:, :, None] >= 0.5
    return np.where(inside, np.asarray(image, dtype=np.float64), filled)


def _limit_sharpness_gain(
    processed: np.ndarray,
    baseline: np.ndarray,
    weights: np.ndarray,
    before_energy: float,
    max_gain: float,
) -> tuple[np.ndarray, bool]:
    after_energy = clipped_laplacian_energy(processed, weights)
    if (
        not np.isfinite(before_energy)
        or before_energy <= 1e-12
        or not np.isfinite(after_energy)
        or after_energy <= max_gain * before_energy
    ):
        return processed, False
    desired_energy = max_gain * before_energy
    low = 0.0
    high = 1.0
    best = baseline.copy()
    for _ in range(5):
        alpha = 0.5 * (low + high)
        candidate = baseline + alpha * (processed - baseline)
        energy = clipped_laplacian_energy(candidate, weights)
        if np.isfinite(energy) and energy <= desired_energy:
            best = candidate
            low = alpha
        else:
            high = alpha
    return best, True

