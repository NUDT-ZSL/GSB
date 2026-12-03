"""Block extraction, illumination baseline fitting and texture descriptors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .errors import RunError


@dataclass
class BlockData:
    image_h: int
    image_w: int
    padded_image: np.ndarray
    padded_h: int
    padded_w: int
    block_h: int
    block_w: int
    grid_h: int
    grid_w: int
    block_mean: np.ndarray
    block_contrast: np.ndarray
    grad_x_energy: np.ndarray
    grad_y_energy: np.ndarray
    baseline_block: np.ndarray
    baseline_poly: np.ndarray
    illumination_residual: np.ndarray
    illumination_anomaly: np.ndarray
    corrected_image: np.ndarray
    corrected_contrast: np.ndarray
    normalized_grad_x: np.ndarray
    normalized_grad_y: np.ndarray
    texture_features: np.ndarray
    feature_vectors: np.ndarray
    texture_scale: float
    texture_angle_rad: float

    @property
    def block_count(self) -> int:
        return self.grid_h * self.grid_w


def _reshape_blocks(array: np.ndarray, gh: int, gw: int, bh: int, bw: int) -> np.ndarray:
    return array.reshape(gh, bh, gw, bw).transpose(0, 2, 1, 3)


def _fit_polynomial(
    x_values: np.ndarray,
    y_values: np.ndarray,
    degree: int,
    robust_iterations: int,
) -> np.ndarray:
    x_values = np.asarray(x_values, dtype=np.float64)
    y_values = np.asarray(y_values, dtype=np.float64)
    coefficients = np.polyfit(x_values, y_values, degree)
    mask = np.ones(y_values.shape, dtype=bool)
    for _ in range(robust_iterations):
        predicted = np.polyval(coefficients, x_values)
        residual = y_values - predicted
        centre = float(np.median(residual[mask]))
        mad = float(np.median(np.abs(residual[mask] - centre)))
        spread = max(1.0, 1.4826 * mad)
        next_mask = np.abs(residual - centre) <= 3.5 * spread
        if np.count_nonzero(next_mask) <= degree + 1:
            break
        if np.array_equal(next_mask, mask):
            break
        mask = next_mask
        coefficients = np.polyfit(x_values[mask], y_values[mask], degree)
    return coefficients


def _normalize_angle(angle: float) -> float:
    return float(((angle + np.pi / 2.0) % np.pi) - np.pi / 2.0)


def extract_blocks(image: np.ndarray, config: dict[str, Any]) -> BlockData:
    image = np.asarray(image, dtype=np.float64)
    if image.ndim != 2:
        raise RunError("image", "图像必须为二维灰度数组")
    height, width = image.shape
    bh = int(config["block"]["height"])
    bw = int(config["block"]["width"])
    if bh > height or bw > width:
        field = "block.height" if bh > height else "block.width"
        raise RunError(field, "分块尺寸大于图像尺寸")

    pad_h = (-height) % bh
    pad_w = (-width) % bw
    padded = np.pad(image, ((0, pad_h), (0, pad_w)), mode="edge")
    padded_h, padded_w = padded.shape
    gh = padded_h // bh
    gw = padded_w // bw
    blocks = _reshape_blocks(padded, gh, gw, bh, bw)

    block_mean = blocks.mean(axis=(2, 3))
    block_contrast = blocks.std(axis=(2, 3))
    gy, gx = np.gradient(padded)
    grad_x_energy = _reshape_blocks(gx * gx, gh, gw, bh, bw).mean(axis=(2, 3))
    grad_y_energy = _reshape_blocks(gy * gy, gh, gw, bh, bw).mean(axis=(2, 3))

    centre_x = (np.arange(gw, dtype=np.float64) + 0.5) * bw
    normalized_centre_x = 2.0 * centre_x / max(1, padded_w - 1) - 1.0
    column_medians = np.median(block_mean, axis=0)
    degree = int(config["lighting"]["poly_degree"])
    coefficients = _fit_polynomial(
        normalized_centre_x,
        column_medians,
        degree,
        int(config["lighting"]["robust_iterations"]),
    )

    all_x = np.broadcast_to(normalized_centre_x[None, :], (gh, gw)).reshape(-1)
    all_means = block_mean.reshape(-1)
    for _ in range(int(config["lighting"]["robust_iterations"])):
        predicted = np.polyval(coefficients, all_x)
        residual = all_means - predicted
        centre = float(np.median(residual))
        mad = float(np.median(np.abs(residual - centre)))
        spread = max(1.0, 1.4826 * mad)
        keep = np.abs(residual - centre) <= 3.5 * spread
        if np.count_nonzero(keep) < 2 * (degree + 1):
            break
        refit = np.polyfit(all_x[keep], all_means[keep], degree)
        if np.allclose(refit, coefficients, rtol=1e-10, atol=1e-10):
            coefficients = refit
            break
        coefficients = refit

    baseline_block = np.polyval(coefficients, normalized_centre_x)[None, :].repeat(
        gh, axis=0
    )
    illumination_residual = block_mean - baseline_block
    illumination_anomaly = (
        np.abs(illumination_residual)
        > float(config["lighting"]["residual_threshold"])
    )

    pixel_norm_x = 2.0 * np.arange(padded_w, dtype=np.float64) / max(
        1, padded_w - 1
    ) - 1.0
    baseline_pixels = np.polyval(coefficients, pixel_norm_x)
    positive_floor = max(1.0, 0.08 * float(np.median(baseline_pixels)))
    baseline_pixels = np.maximum(baseline_pixels, positive_floor)
    global_level = float(np.median(baseline_pixels))
    corrected = padded / baseline_pixels[None, :] * global_level
    corrected_blocks = _reshape_blocks(corrected, gh, gw, bh, bw)
    corrected_contrast = corrected_blocks.std(axis=(2, 3))
    texture_scale = max(
        0.25, float(np.median(corrected_contrast[np.isfinite(corrected_contrast)]))
    )

    cy, cx = np.gradient(corrected)
    jxx = float(np.mean(cx * cx))
    jyy = float(np.mean(cy * cy))
    jxy = float(np.mean(cx * cy))
    gradient_angle = 0.5 * float(np.arctan2(2.0 * jxy, jxx - jyy))
    texture_angle = _normalize_angle(gradient_angle + np.pi / 2.0)

    grad_x_corrected = _reshape_blocks(cx * cx, gh, gw, bh, bw).mean(axis=(2, 3))
    grad_y_corrected = _reshape_blocks(cy * cy, gh, gw, bh, bw).mean(axis=(2, 3))
    gx_scale = max(1e-9, float(np.median(grad_x_corrected)))
    gy_scale = max(1e-9, float(np.median(grad_y_corrected)))
    normalized_grad_x = grad_x_corrected / gx_scale
    normalized_grad_y = grad_y_corrected / gy_scale

    global_mean = float(np.median(corrected))
    normalized_patches = (corrected_blocks - global_mean) / texture_scale
    texture_features = normalized_patches.astype(np.float32)
    feature_vectors = normalized_patches.reshape(gh * gw, bh * bw)

    return BlockData(
        image_h=height,
        image_w=width,
        padded_image=padded,
        padded_h=padded_h,
        padded_w=padded_w,
        block_h=bh,
        block_w=bw,
        grid_h=gh,
        grid_w=gw,
        block_mean=block_mean,
        block_contrast=block_contrast,
        grad_x_energy=grad_x_energy,
        grad_y_energy=grad_y_energy,
        baseline_block=baseline_block,
        baseline_poly=np.asarray(coefficients),
        illumination_residual=illumination_residual,
        illumination_anomaly=illumination_anomaly,
        corrected_image=corrected,
        corrected_contrast=corrected_contrast,
        normalized_grad_x=normalized_grad_x,
        normalized_grad_y=normalized_grad_y,
        texture_features=texture_features,
        feature_vectors=feature_vectors,
        texture_scale=texture_scale,
        texture_angle_rad=texture_angle,
    )
