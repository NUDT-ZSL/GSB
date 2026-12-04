from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .color import lab_to_rgb, rgb_to_lab
from .errors import ParameterError
from .params import MappingParams


@dataclass(frozen=True)
class QuantizationResult:
    enhanced_rgb: np.ndarray
    quantized_rgb: np.ndarray
    level_map: np.ndarray
    level_counts: np.ndarray
    boundaries: np.ndarray
    stretched_lightness: np.ndarray
    lower_bound: np.ndarray
    upper_bound: np.ndarray
    level_center: np.ndarray
    emphasis: float
    levels: int


def quantization_boundaries(levels: int) -> np.ndarray:
    if isinstance(levels, bool) or not isinstance(levels, int) or levels <= 0:
        raise ParameterError(
            "Quantization levels must be a positive integer; zero is invalid.",
            parameter="levels",
        )
    return np.linspace(0.0, 100.0, levels + 1, dtype=np.float64)


def quantize_damage(
    fused_rgb: np.ndarray,
    damage_mask: np.ndarray,
    params: MappingParams,
) -> QuantizationResult:
    params.validate()
    fused = np.asarray(fused_rgb, dtype=np.uint8)
    mask = np.asarray(damage_mask, dtype=np.uint8)
    if fused.ndim != 3 or fused.shape[2] != 3:
        raise ValueError("fused_rgb must be HxWx3.")
    if mask.shape != fused.shape[:2]:
        raise ValueError("damage_mask must align with fused_rgb.")
    if np.any(mask > 3):
        raise ValueError("damage_mask values must be in 0..3.")

    boundaries = quantization_boundaries(params.levels)
    level_width = 100.0 / params.levels
    enhanced = fused.copy()
    quantized = fused.copy()
    level_map = np.full(mask.shape, -1, dtype=np.int16)
    stretched_lightness = np.full(mask.shape, -1.0, dtype=np.float64)
    lower_bound = np.full(mask.shape, -1.0, dtype=np.float64)
    upper_bound = np.full(mask.shape, -1.0, dtype=np.float64)
    level_center = np.full(mask.shape, -1.0, dtype=np.float64)

    damage_coordinates = mask > 0
    damage_lab = rgb_to_lab(fused[damage_coordinates])
    stretched_l = np.clip(
        params.emphasis * (damage_lab[:, 0] - 50.0) + 50.0,
        0.0,
        100.0,
    )
    enhanced_lab = damage_lab.copy()
    enhanced_lab[:, 0] = stretched_l
    enhanced[damage_coordinates] = lab_to_rgb(enhanced_lab)

    level_index = np.searchsorted(boundaries[1:], stretched_l, side="right")
    level_index = np.clip(level_index, 0, params.levels - 1).astype(np.int16)
    centers = (level_index.astype(np.float64) + 0.5) * level_width
    quantized_lab = damage_lab.copy()
    quantized_lab[:, 0] = centers
    quantized[damage_coordinates] = lab_to_rgb(quantized_lab)

    level_map[damage_coordinates] = level_index
    stretched_lightness[damage_coordinates] = stretched_l
    lower_bound[damage_coordinates] = boundaries[level_index]
    upper_bound[damage_coordinates] = boundaries[level_index + 1]
    level_center[damage_coordinates] = centers
    level_counts = np.bincount(level_index.ravel(), minlength=params.levels).astype(np.int64)

    return QuantizationResult(
        enhanced_rgb=enhanced,
        quantized_rgb=quantized,
        level_map=level_map,
        level_counts=level_counts,
        boundaries=boundaries,
        stretched_lightness=stretched_lightness,
        lower_bound=lower_bound,
        upper_bound=upper_bound,
        level_center=level_center,
        emphasis=params.emphasis,
        levels=params.levels,
    )
