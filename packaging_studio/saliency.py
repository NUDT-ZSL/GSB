from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
from PIL import ImageOps

from .config import KernelConfig
from .geometry import GeometryResult


def to_grayscale(pattern: np.ndarray) -> np.ndarray:
    if pattern.ndim == 2:
        return pattern.astype(np.float64)
    rgb = pattern[:, :, :3].astype(np.float64)
    return rgb[..., 0] * 0.299 + rgb[..., 1] * 0.587 + rgb[..., 2] * 0.114


def sobel_gradient(gray: np.ndarray) -> np.ndarray:
    padded = np.pad(gray, 1, mode="edge")
    center_y = padded[1:-1, 1:-1]
    gx = (
        -padded[:-2, :-2] - 2.0 * padded[1:-1, :-2] - padded[2:, :-2]
        + padded[:-2, 2:] + 2.0 * padded[1:-1, 2:] + padded[2:, 2:]
    )
    gy = (
        -padded[:-2, :-2] - 2.0 * padded[:-2, 1:-1] - padded[:-2, 2:]
        + padded[2:, :-2] + 2.0 * padded[2:, 1:-1] + padded[2:, 2:]
    )
    _ = center_y
    return np.hypot(gx, gy)


def distribution_stats(values: np.ndarray, mask: np.ndarray | None = None) -> dict[str, float]:
    data = values[mask] if mask is not None else values.ravel()
    if data.size == 0:
        return {"count": 0, "mean": 0.0, "std": 0.0, "min": 0.0, "p25": 0.0,
                "median": 0.0, "p75": 0.0, "max": 0.0}
    quantiles = np.percentile(data, [0, 25, 50, 75, 100])
    return {
        "count": int(data.size),
        "mean": float(np.mean(data)),
        "std": float(np.std(data)),
        "min": float(quantiles[0]),
        "p25": float(quantiles[1]),
        "median": float(quantiles[2]),
        "p75": float(quantiles[3]),
        "max": float(quantiles[4]),
    }


def heatmap_image(values: np.ndarray, percentile_clip: float = 99.0) -> "Image.Image":
    import PIL.Image as Image

    finite = values[np.isfinite(values)]
    if finite.size == 0:
        normalized = np.zeros(values.shape, dtype=np.uint8)
    else:
        low = float(np.percentile(finite, 1.0))
        high = float(np.percentile(finite, percentile_clip))
        if high <= low:
            high = low + 1.0
        normalized = np.clip((values - low) / (high - low), 0.0, 1.0)
        normalized = (normalized * 255.0).astype(np.uint8)
    gray = Image.fromarray(normalized, mode="L")
    return ImageOps.colorize(gray, black=(8, 12, 48), mid=(0, 176, 214), white=(255, 232, 150))


@dataclass
class SaliencyResult:
    saliency: np.ndarray
    gradient: np.ndarray
    gradient_normalized: np.ndarray
    boundary_weight: np.ndarray
    seam_cost: np.ndarray
    stats: dict[str, Any]


def compute_saliency(pattern: np.ndarray, geometry: GeometryResult,
                     config: KernelConfig) -> SaliencyResult:
    gray = to_grayscale(pattern)
    gradient = sobel_gradient(gray)
    gradient_scale = float(np.percentile(gradient, 99.0))
    if gradient_scale <= 1e-12:
        gradient_scale = float(gradient.max()) if gradient.size else 1.0
    if gradient_scale <= 1e-12:
        gradient_scale = 1.0
    gradient_norm = np.clip(gradient / gradient_scale, 0.0, 1.0)

    boundary_weight = np.exp(-geometry.boundary_distance / max(config.boundary_sigma_px, 1e-6))
    protection_weight = geometry.protection_weight

    # Same-gradient protection dominance:
    # S = g*(1 + gain*B) + priority*P, with g,B,P in [0,1].
    # Worst protected/non-protected margin is priority - gain > 0.
    saliency = (
        gradient_norm * (1.0 + config.boundary_gain * boundary_weight)
        + config.protection_priority * protection_weight
    )

    normalized_saliency = np.clip(saliency / 1.4, 0.0, 1.0)
    seam_cost = (
        config.seam_cost_gradient_weight * gradient_norm
        + config.seam_cost_boundary_weight * boundary_weight
        + 0.25 * normalized_saliency
    )

    inside_stats = distribution_stats(saliency, geometry.protection_mask)
    outside_stats = distribution_stats(saliency, ~geometry.protection_mask)
    gradient_inside = distribution_stats(gradient_norm, geometry.protection_mask)
    gradient_outside = distribution_stats(gradient_norm, ~geometry.protection_mask)

    strict_margin = float(config.protection_priority - config.boundary_gain)
    matched_bins = 0
    min_matched_difference = None
    rounded_gradient = np.round(gradient_norm, 6)
    for gradient_value in np.unique(rounded_gradient[geometry.protection_mask]):
        protected_same = saliency[geometry.protection_mask & (rounded_gradient == gradient_value)]
        outside_same = saliency[(~geometry.protection_mask) & (rounded_gradient == gradient_value)]
        if protected_same.size and outside_same.size:
            matched_bins += 1
            difference = float(protected_same.min() - outside_same.max())
            min_matched_difference = difference if min_matched_difference is None else min(min_matched_difference, difference)

    stats = {
        "formula": "S = clip(g_norm*(1 + boundary_gain*exp(-d/sigma)), 0..) + protection_priority*P",
        "parameters": {
            "boundary_sigma_px": config.boundary_sigma_px,
            "boundary_gain": config.boundary_gain,
            "protection_priority": config.protection_priority,
        },
        "protection_inside": inside_stats,
        "protection_outside": outside_stats,
        "gradient_normalized_inside": gradient_inside,
        "gradient_normalized_outside": gradient_outside,
        "strict_same_gradient_margin": strict_margin,
        "strict_dominance_guaranteed": bool(strict_margin > 0.0),
        "matched_gradient_bins": matched_bins,
        "minimum_matched_bin_difference": min_matched_difference,
    }
    return SaliencyResult(saliency=saliency, gradient=gradient,
                          gradient_normalized=gradient_norm,
                          boundary_weight=boundary_weight, seam_cost=seam_cost, stats=stats)
