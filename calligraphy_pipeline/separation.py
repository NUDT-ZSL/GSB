from __future__ import annotations

from typing import Any

import numpy as np

from .image_ops import gaussian_smooth
from .io_utils import clip_uint8


def compute_texture_response(removed_response: np.ndarray, period_px: float | None, analysis: dict[str, Any]) -> np.ndarray:
    sigma = float(analysis.get("texture_envelope_sigma_px", 4.5))
    if period_px:
        sigma = max(sigma, min(period_px / 3.0, 6.0))
    smoothed_power = gaussian_smooth(removed_response * removed_response, sigma)
    return np.sqrt(np.maximum(smoothed_power, 0.0))


def soft_segment(
    scan: np.ndarray,
    notch: dict[str, Any],
    texture: dict[str, Any],
    analysis: dict[str, Any],
) -> dict[str, Any]:
    restored = np.asarray(notch["restored_float"], dtype=np.float64)
    removed = np.asarray(notch["removed_response"], dtype=np.float64)
    period = texture.get("period_px") if texture.get("status") == "OK" else None
    texture_response = compute_texture_response(removed, period, analysis)

    paper_percentile = float(analysis.get("paper_reference_percentile", 98.0))
    ink_percentile = float(analysis.get("ink_saturation_percentile", 22.0))
    paper_level = float(np.percentile(restored, paper_percentile))
    ink_saturation = float(np.percentile(restored, ink_percentile))
    if paper_level - ink_saturation < 20.0:
        ink_saturation = max(0.0, paper_level - 120.0)

    darkness = np.clip((paper_level - restored) / max(paper_level - ink_saturation, 1e-6), 0.0, 1.0)
    texture_scale = float(np.percentile(texture_response, 95.0))
    texture_norm = np.clip(texture_response / max(texture_scale, 1e-6), 0.0, 1.0)

    dark_weight = float(analysis.get("dark_feature_weight", 0.86))
    texture_weight = float(analysis.get("texture_feature_weight", 0.14))
    mix_raw = np.clip(dark_weight * darkness + texture_weight * (1.0 - texture_norm), 0.0, 1.0)
    mix_sigma = float(analysis.get("mix_smooth_sigma_px", 0.65))
    mix = np.clip(gaussian_smooth(mix_raw, mix_sigma), 0.0, 1.0)

    mixing_u8 = clip_uint8(255.0 * mix)
    ink_layer = clip_uint8(255.0 * (1.0 - mix))
    paper_recovered = np.clip((1.0 - mix) * restored + mix * paper_level, 0.0, 255.0)
    paper_layer = clip_uint8(gaussian_smooth(paper_recovered, 0.45))

    return {
        "restored_float": restored,
        "mix": mix,
        "mix_u8": mixing_u8,
        "ink_layer": ink_layer,
        "paper_layer": paper_layer,
        "texture_response": texture_response,
        "darkness_feature": darkness,
        "texture_feature": texture_norm,
        "paper_level": paper_level,
        "ink_saturation": ink_saturation,
        "texture_scale": texture_scale,
    }
