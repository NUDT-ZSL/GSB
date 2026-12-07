"""Surface texture descriptors for dry crack, wet reflection and collapse states."""

from __future__ import annotations

from typing import Any

import numpy as np

from .imageops import (
    binary_close,
    box_blur,
    connected_components,
    dilate,
    erode,
    fill_holes,
    remove_small_components,
    rgb_to_gray,
    rgb_to_hsv,
)


def _clip01(value: float) -> float:
    return float(min(1.0, max(0.0, value)))


def _surface_region(image: np.ndarray, change_mask: np.ndarray) -> np.ndarray:
    image_float = image.astype(np.float32)
    red, green, blue = image_float[..., 0], image_float[..., 1], image_float[..., 2]
    dough_like = (red > 105.0) & (red > green + 10.0) & (green > blue + 14.0)
    region = binary_close(dough_like, 7)
    region = remove_small_components(region, 80)
    region |= change_mask
    region = binary_close(fill_holes(region), 5)
    region = erode(region, 7)
    if int(region.sum()) < 30:
        region = change_mask.copy()
    return region


def _edge_fragmentation(edge_mask: np.ndarray) -> tuple[float, int, float]:
    total = int(edge_mask.sum())
    if total == 0:
        return 0.0, 0, 0.0
    filtered = remove_small_components(edge_mask, 4)
    total = int(filtered.sum())
    if total == 0:
        return 0.0, 0, 0.0
    components = connected_components(filtered)
    largest = max((int(component.sum()) for component in components), default=0)
    fragmentation = 1.0 - largest / total
    return float(fragmentation), len(components), largest / total


def extract_surface_features(
    image: np.ndarray,
    change_mask: np.ndarray,
    previous_collapse_hint: float = 0.0,
) -> tuple[dict[str, Any], np.ndarray]:
    """Return a numeric state vector and the region used for texture analysis."""

    gray = rgb_to_gray(image)
    region = _surface_region(image, change_mask)
    region_pixels = max(1, int(region.sum()))
    _, saturation, value = rgb_to_hsv(image)
    reflection_mask = region & (value >= 0.78) & (saturation <= 0.16)
    dry_region = region & ~dilate(reflection_mask, 5)
    dry_region_pixels = max(1, int(dry_region.sum()))
    if int(dry_region.sum()) < 20:
        dry_region = region
        dry_region_pixels = region_pixels

    smoothed = box_blur(gray, 7)
    high_pass = np.abs(gray - smoothed)

    gradient_y, gradient_x = np.gradient(gray)
    gradient_magnitude = np.hypot(gradient_x, gradient_y)
    edge_mask = dry_region & (gradient_magnitude >= 34.0)
    fragmentation, edge_components, largest_edge_ratio = _edge_fragmentation(edge_mask)

    local_gray = gray[dry_region]
    local_mean = float(local_gray.mean()) if local_gray.size else 0.0
    dark_pixels = dry_region & (gray < local_mean - 30.0)
    dark_fraction = float(dark_pixels.sum()) / dry_region_pixels
    crack_contrast = (
        float(np.maximum(local_mean - local_gray, 0.0).mean()) if local_gray.size else 0.0
    )
    roughness = _clip01(
        float(high_pass[dry_region].mean()) / 27.0 if dry_region_pixels else 0.0
    )
    wrinkle_energy = _clip01(
        float(np.abs(gray[dry_region] - box_blur(gray, 19)[dry_region]).mean()) / 22.0
        if dry_region_pixels
        else 0.0
    )

    refl_pixels = region & (value >= 0.78) & (saturation <= 0.16)
    reflection_fraction = float(refl_pixels.sum()) / region_pixels
    reflection_components = len(connected_components(refl_pixels)) if refl_pixels.any() else 0

    weights = gradient_magnitude[dry_region]
    gx = gradient_x[dry_region]
    gy = gradient_y[dry_region]
    if weights.size and float(weights.sum()) > 1e-6:
        weighted = np.maximum(weights, 8.0)
        jxx = float((gx * gx * weighted).sum())
        jyy = float((gy * gy * weighted).sum())
        jxy = float((gx * gy * weighted).sum())
        trace = jxx + jyy
        coherence = 0.0 if trace <= 1e-9 else _clip01(
            float(np.sqrt((jxx - jyy) ** 2 + 4.0 * jxy * jxy) / trace)
        )
        dominant_direction_deg = float(
            np.degrees(0.5 * np.arctan2(2.0 * jxy, jxx - jyy))
        )
    else:
        coherence = 0.0
        dominant_direction_deg = 0.0

    dry_crack_score = _clip01(
        0.46 * roughness
        + 0.28 * fragmentation
        + 0.14 * _clip01(dark_fraction / 0.10)
        + 0.12 * _clip01(crack_contrast / 42.0)
    )
    wet_reflection_score = _clip01(
        0.73 * _clip01(reflection_fraction / 0.15)
        + 0.17 * (1.0 - coherence)
        + 0.10 * (1.0 - roughness)
    )
    collapse_score = _clip01(
        0.62 * wrinkle_energy
        + 0.13 * (1.0 - coherence)
        + 0.25 * previous_collapse_hint
    )

    cooccurrence = dry_crack_score >= 0.32 and wet_reflection_score >= 0.32
    if cooccurrence:
        if coherence >= 0.48 and dominant_direction_deg:
            primary_state = "dry_crack"
            direction_reason = (
                "干裂与反光同时出现；高梯度结构方向一致性较高，判为干裂"
            )
        else:
            primary_state = "wet_reflection"
            direction_reason = (
                "干裂与反光同时出现；纹理方向一致性不足，亮斑更符合湿润反光"
            )
    else:
        candidates = {
            "dry_crack": dry_crack_score,
            "wet_reflection": wet_reflection_score,
            "collapse": collapse_score,
        }
        best_state, best_score = max(candidates.items(), key=lambda item: item[1])
        primary_state = best_state if best_score >= 0.48 else "stable"
        direction_reason = "未同时出现干裂与反光"

    vector = {
        "surface_region_pixels": region_pixels,
        "texture_roughness": round(roughness, 6),
        "edge_fragmentation": round(fragmentation, 6),
        "edge_component_count": edge_components,
        "largest_edge_component_ratio": round(largest_edge_ratio, 6),
        "dark_crack_fraction": round(dark_fraction, 6),
        "crack_contrast": round(crack_contrast, 3),
        "reflection_fraction": round(reflection_fraction, 6),
        "reflection_component_count": reflection_components,
        "wrinkle_energy": round(wrinkle_energy, 6),
        "texture_direction_coherence": round(coherence, 6),
        "dominant_texture_direction_deg": round(dominant_direction_deg, 3),
        "dry_crack_score": round(dry_crack_score, 6),
        "wet_reflection_score": round(wet_reflection_score, 6),
        "collapse_score": round(collapse_score, 6),
        "crack_reflection_cooccurrence": cooccurrence,
        "direction_decision_reason": direction_reason,
        "primary_surface_state": primary_state,
    }
    return vector, region
