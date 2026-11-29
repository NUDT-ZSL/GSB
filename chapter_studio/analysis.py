from __future__ import annotations

from typing import Any

import numpy as np

from .compositor import (
    CompositeResult,
    composite_layer_subset,
    composite_premultiplied,
    composite_unpremultiplied_naive,
)
from .model import BLEND_MODE_LABELS, ChapterProject
from .utils import (
    connected_components,
    contrast_ratio,
    crop_bbox,
    euclidean_distance_transform,
    relative_luminance,
    summarize_values,
    weighted_luminance,
)


HALO_ALLOWED_RADIUS_PX = 2
HALO_STRENGTH_THRESHOLD = 0.020
SPILL_RGB_THRESHOLD = 1.0 / 255.0
SPILL_ALPHA_THRESHOLD = 1.0e-6
ORDER_COLOR_TOLERANCE = 0.010
ORDER_LUMINANCE_TOLERANCE = 0.006
TEXT_CONTRAST_THRESHOLD = 4.5
TEXT_ATTRIBUTION_LABELS = {
    "none": "无需归因",
    "background_too_bright": "背景过亮",
    "glow_overlay": "光晕叠加",
    "layer_opacity_mismatch": "图层不透明度不当",
}


def _band_level(distances: np.ndarray, strengths: np.ndarray) -> np.ndarray:
    distance_level = np.where(
        distances > 10.0, 3, np.where(distances > 4.0, 2, 1)
    )
    strength_level = np.where(
        strengths >= 0.20, 3, np.where(strengths >= 0.080, 2, 1)
    )
    return np.maximum(distance_level, strength_level).astype(np.int8)


def _distribution(values: np.ndarray) -> dict[str, float]:
    if values.size == 0:
        return {"p10": 0.0, "p50": 0.0, "p90": 0.0}
    return {
        "p10": round(float(np.percentile(values, 10)), 6),
        "p50": round(float(np.percentile(values, 50)), 6),
        "p90": round(float(np.percentile(values, 90)), 6),
    }


def analyze_halo_overflow(
    project: ChapterProject, result: CompositeResult
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    additive_indices = [
        index
        for index, mode in enumerate(result.layer_modes)
        if mode == "add"
    ]
    if not additive_indices:
        empty = np.zeros(project.shape, dtype=np.float32)
        return (
            {
                "enabled": False,
                "reason": "No additive layer in project.",
                "allowed_radius_px": HALO_ALLOWED_RADIUS_PX,
                "strength_threshold": HALO_STRENGTH_THRESHOLD,
                "violation_pixel_count": 0,
                "bands": [],
            },
            {
                "mask": np.zeros(project.shape, dtype=bool),
                "distance": empty,
                "strength": empty,
                "severity": np.zeros(project.shape, dtype=np.int8),
                "band_id": np.zeros(project.shape, dtype=np.int32),
            },
        )

    assert result.contributions is not None
    additive_contribution = np.maximum(
        result.contributions[additive_indices, :, :, :3].sum(axis=0), 0.0
    )
    strength = additive_contribution.max(axis=2)
    before_add = composite_layer_subset(
        project, stop_before=additive_indices[0]
    )
    through_add = composite_layer_subset(
        project, stop_before=additive_indices[-1] + 1
    )
    visible_channel_delta = (
        through_add.rgba[:, :, :3] - before_add.rgba[:, :, :3]
    )
    visible_strength = np.maximum(visible_channel_delta, 0.0).max(axis=2)
    outline_distance = euclidean_distance_transform(project.foreground_outline)
    outside_band = (~project.foreground_mask) & (
        outline_distance > HALO_ALLOWED_RADIUS_PX
    )
    violation_mask = outside_band & (strength >= HALO_STRENGTH_THRESHOLD)
    severity = _band_level(outline_distance, strength)
    severity[~violation_mask] = 0

    labels, components = connected_components(violation_mask, min_area=2)
    bands: list[dict[str, Any]] = []
    for component in components:
        label_id = component["label"]
        band_mask = labels == label_id
        band_strengths = strength[band_mask]
        band_distances = outline_distance[band_mask]
        band_levels = severity[band_mask]
        level_counts = {
            f"level_{level}": int(np.count_nonzero(band_levels == level))
            for level in (1, 2, 3)
        }
        bbox = component["bbox"]
        bands.append(
            {
                "band_id": label_id,
                "pixel_count": component["pixel_count"],
                "bbox": bbox,
                "center": component["center"],
                "max_level": int(band_levels.max()),
                "level_counts": level_counts,
                "max_distance_px": round(float(band_distances.max()), 4),
                "mean_distance_px": round(float(band_distances.mean()), 4),
                "max_strength": round(float(band_strengths.max()), 6),
                "mean_strength": round(float(band_strengths.mean()), 6),
                "max_visible_channel_delta": round(
                    float(visible_strength[band_mask].max()), 6
                ),
                "distance_band": (
                    "near"
                    if band_distances.max() <= 4.0
                    else "mid"
                    if band_distances.max() <= 10.0
                    else "far"
                ),
                "strength_band": (
                    "mild"
                    if band_strengths.max() < 0.080
                    else "medium"
                    if band_strengths.max() < 0.200
                    else "strong"
                ),
            }
        )

    flat_indices = np.flatnonzero(violation_mask)
    hotspot_order = flat_indices[
        np.argsort(
            strength.ravel()[flat_indices]
            * (1.0 + outline_distance.ravel()[flat_indices]),
            kind="stable",
        )[::-1]
    ][:24]
    hotspots = []
    for index in hotspot_order:
        y, x = divmod(int(index), project.width)
        hotspots.append(
            {
                "x": x,
                "y": y,
                "distance_px": round(float(outline_distance[y, x]), 4),
                "strength": round(float(strength[y, x]), 6),
                "visible_channel_delta": round(
                    float(visible_strength[y, x]), 6
                ),
                "level": int(severity[y, x]),
                "band_id": int(labels[y, x]),
            }
        )

    by_level = {
        f"level_{level}": int(np.count_nonzero(severity == level))
        for level in (1, 2, 3)
    }
    levels = {}
    for level in (1, 2, 3):
        level_mask = severity == level
        level_labels, level_components = connected_components(
            level_mask, min_area=2
        )
        level_bands = []
        for component in level_components:
            label_id = component["label"]
            level_band_mask = level_labels == label_id
            level_bands.append(
                {
                    "level": level,
                    "level_band_id": label_id,
                    "pixel_count": component["pixel_count"],
                    "bbox": component["bbox"],
                    "center": component["center"],
                    "max_distance_px": round(
                        float(outline_distance[level_band_mask].max()), 4
                    ),
                    "max_strength": round(
                        float(strength[level_band_mask].max()), 6
                    ),
                }
            )
        levels[f"level_{level}"] = {
            "pixel_count": int(level_mask.sum()),
            "band_count": len(level_bands),
            "bands": level_bands,
        }
    report = {
        "enabled": True,
        "additive_layer_ids": [result.layer_ids[i] for i in additive_indices],
        "allowed_radius_px": HALO_ALLOWED_RADIUS_PX,
        "strength_threshold": HALO_STRENGTH_THRESHOLD,
        "classification": {
            "distance_levels_px": {"1": "<=4", "2": "4..10", "3": ">10"},
            "strength_levels": {
                "1": f"<{0.080:.3f}",
                "2": f"{0.080:.3f}..<{0.200:.3f}",
                "3": f">={0.200:.3f}",
            },
            "pixel_level": "max(distance_level, strength_level)",
        },
        "violation_pixel_count": int(violation_mask.sum()),
        "by_level": by_level,
        "levels": levels,
        "distance": summarize_values(outline_distance[violation_mask]),
        "strength": summarize_values(strength[violation_mask]),
        "visible_channel_delta": summarize_values(
            visible_strength[violation_mask]
        ),
        "band_count": len(bands),
        "bands": bands,
        "hotspots": hotspots,
        "allowed_band_definition": (
            "Pixels inside the truth foreground or within the Euclidean "
            "dilation radius are allowed; violations must be outside both."
        ),
    }
    arrays = {
        "mask": violation_mask,
        "distance": outline_distance.astype(np.float32),
        "strength": strength.astype(np.float32),
        "visible_strength": visible_strength.astype(np.float32),
        "severity": severity,
        "band_id": labels.astype(np.int32),
    }
    return report, arrays


def _edge_owner_indices(
    project: ChapterProject, candidate_mask: np.ndarray
) -> np.ndarray:
    owner = np.full(project.shape, -1, dtype=np.int32)
    best_score = np.zeros(project.shape, dtype=np.float32)
    eligible = {"character", "interactive_object"}
    for index, layer in enumerate(project.layers):
        if layer.category not in eligible:
            continue
        effective_alpha = layer.pixels[:, :, 3] * layer.opacity
        edge_score = effective_alpha * (1.0 - effective_alpha)
        better = candidate_mask & (edge_score > best_score)
        owner[better] = index
        best_score[better] = edge_score[better]
    return owner


def analyze_edge_spill(
    project: ChapterProject, premultiplied_result: CompositeResult
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    straight_result = composite_unpremultiplied_naive(project)
    rgb_delta = np.abs(
        straight_result.rgba[:, :, :3] - premultiplied_result.rgba[:, :, :3]
    )
    max_rgb_delta = rgb_delta.max(axis=2)
    alpha_delta = np.abs(
        straight_result.rgba[:, :, 3] - premultiplied_result.rgba[:, :, 3]
    )
    edge_support = np.zeros(project.shape, dtype=bool)
    edge_layer_ids: list[str] = []
    for layer in project.layers:
        if layer.category not in {"character", "interactive_object"}:
            continue
        alpha = layer.pixels[:, :, 3] * layer.opacity
        edge_support |= (alpha > 0.01) & (alpha < 0.995)
        edge_layer_ids.append(layer.layer_id)
    spill_mask = edge_support & (
        (max_rgb_delta > SPILL_RGB_THRESHOLD)
        | (alpha_delta > SPILL_ALPHA_THRESHOLD)
    )
    owner = _edge_owner_indices(project, spill_mask)
    labels, components = connected_components(spill_mask, min_area=2)

    bands = []
    for component in components:
        label_id = component["label"]
        band_mask = labels == label_id
        owner_values = owner[band_mask]
        owner_values = owner_values[owner_values >= 0]
        if owner_values.size:
            owner_index = int(np.bincount(owner_values).argmax())
            owner_layer = project.layers[owner_index]
            owner_info = {
                "layer_index": owner_index,
                "layer_id": owner_layer.layer_id,
                "layer_name": owner_layer.name,
                "blend_mode": owner_layer.blend_mode,
                "opacity": owner_layer.opacity,
            }
        else:
            owner_info = {
                "layer_index": None,
                "layer_id": None,
                "layer_name": None,
                "blend_mode": None,
                "opacity": None,
            }
        bands.append(
            {
                "band_id": label_id,
                "pixel_count": component["pixel_count"],
                "bbox": component["bbox"],
                "center": component["center"],
                "owner": owner_info,
                "max_channel_delta": round(float(max_rgb_delta[band_mask].max()), 6),
                "mean_channel_delta": round(float(max_rgb_delta[band_mask].mean()), 6),
                "max_alpha_delta": round(float(alpha_delta[band_mask].max()), 8),
            }
        )
    bands.sort(
        key=lambda item: (-item["max_channel_delta"], item["band_id"])
    )
    report = {
        "premultiplied_output": "composite.png",
        "reference_pipeline": "straight-alpha RGB interpolation without association",
        "scan_scope": "semi-transparent character/object edge support only",
        "edge_layer_ids": edge_layer_ids,
        "rgb_threshold": SPILL_RGB_THRESHOLD,
        "alpha_threshold": SPILL_ALPHA_THRESHOLD,
        "candidate_edge_pixel_count": int(edge_support.sum()),
        "spill_pixel_count": int(spill_mask.sum()),
        "global_max_channel_delta": round(float(max_rgb_delta.max()), 6),
        "global_max_alpha_delta": round(float(alpha_delta.max()), 8),
        "alpha_consistent": bool(alpha_delta.max() <= SPILL_ALPHA_THRESHOLD),
        "band_count": len(bands),
        "bands": bands,
    }
    arrays = {
        "mask": spill_mask,
        "edge_support": edge_support,
        "rgb_delta": max_rgb_delta.astype(np.float32),
        "alpha_delta": alpha_delta.astype(np.float32),
        "band_id": labels.astype(np.int32),
        "owner_layer_index": owner,
    }
    return report, arrays


def analyze_text_contrast(
    project: ChapterProject, result: CompositeResult
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    text_index = project.layer_index("text_layout")
    text_layer = project.layers[text_index]
    before_text = composite_layer_subset(project, stop_before=text_index)
    final_luminance = relative_luminance(result.rgba[:, :, :3])
    background_luminance = relative_luminance(before_text.rgba[:, :, :3])
    text_alpha = text_layer.pixels[:, :, 3] * text_layer.opacity

    assert result.contributions is not None
    region_reports = []
    low_contrast_count = 0
    region_mask_arrays: dict[str, np.ndarray] = {}
    for region in project.text_regions:
        x, y, width, height = region.rect
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(project.width, x + width)
        y1 = min(project.height, y + height)
        region_slice = (slice(y0, y1), slice(x0, x1))
        alpha_crop = text_alpha[region_slice]
        text_mask = alpha_crop >= 0.12
        background_mask = alpha_crop <= 0.04
        if np.count_nonzero(text_mask) < 8:
            text_mask = alpha_crop > 0.0
        if not np.any(background_mask):
            background_mask = ~text_mask
        text_weights = np.maximum(alpha_crop[text_mask], 1.0e-4)
        text_luminance = weighted_luminance(
            result.rgba[region_slice][:, :, :3][text_mask],
            text_weights,
        )
        background_sample_luminance = weighted_luminance(
            before_text.rgba[region_slice][:, :, :3][background_mask],
            np.ones(int(np.count_nonzero(background_mask)), dtype=np.float32),
        )
        ratio = contrast_ratio(text_luminance, background_sample_luminance)
        readable = ratio >= TEXT_CONTRAST_THRESHOLD
        if not readable:
            low_contrast_count += 1

        layer_strength = []
        for index, layer in enumerate(project.layers[:text_index]):
            contribution = result.contributions[index, region_slice[0], region_slice[1], :3]
            strength = float(
                (
                    np.abs(contribution).mean(axis=2)[text_mask]
                    * text_weights
                ).sum()
            )
            layer_strength.append((index, layer, strength))
        total_strength = sum(item[2] for item in layer_strength)
        related_layers = []
        for index, layer, strength in sorted(
            layer_strength, key=lambda item: (-item[2], item[0])
        )[:4]:
            share = strength / total_strength if total_strength > 0.0 else 0.0
            related_layers.append(
                {
                    "layer_index": index,
                    "layer_id": layer.layer_id,
                    "blend_mode": layer.blend_mode,
                    "blend_mode_label": BLEND_MODE_LABELS[layer.blend_mode],
                    "opacity": layer.opacity,
                    "contribution_share": round(share, 6),
                }
            )
        additive_share = sum(
            item["contribution_share"]
            for item in related_layers
            if item["blend_mode"] == "add"
        )
        if readable:
            attribution = {
                "category": "none",
                "category_label": TEXT_ATTRIBUTION_LABELS["none"],
                "reason": "Contrast meets threshold.",
                "evidence": {
                    "background_luminance": round(background_sample_luminance, 6),
                    "text_luminance": round(text_luminance, 6),
                    "additive_contribution_share": round(additive_share, 6),
                },
            }
        elif additive_share >= 0.22:
            attribution = {
                "category": "glow_overlay",
                "category_label": TEXT_ATTRIBUTION_LABELS["glow_overlay"],
                "reason": "Additive glow dominates the local text backdrop.",
                "evidence": {
                    "background_luminance": round(background_sample_luminance, 6),
                    "text_luminance": round(text_luminance, 6),
                    "additive_contribution_share": round(additive_share, 6),
                },
            }
        elif background_sample_luminance >= 0.34:
            attribution = {
                "category": "background_too_bright",
                "category_label": TEXT_ATTRIBUTION_LABELS[
                    "background_too_bright"
                ],
                "reason": "Local background luminance is too high for the text color.",
                "evidence": {
                    "background_luminance": round(background_sample_luminance, 6),
                    "threshold": 0.34,
                    "additive_contribution_share": round(additive_share, 6),
                },
            }
        else:
            dominant = related_layers[0] if related_layers else None
            attribution = {
                "category": "layer_opacity_mismatch",
                "category_label": TEXT_ATTRIBUTION_LABELS[
                    "layer_opacity_mismatch"
                ],
                "reason": (
                    "The text/backdrop separation is insufficient and no single "
                    "brightness or glow condition dominates."
                ),
                "evidence": {
                    "background_luminance": round(background_sample_luminance, 6),
                    "text_luminance": round(text_luminance, 6),
                    "text_layer_opacity": text_layer.opacity,
                    "dominant_layer": dominant,
                    "additive_contribution_share": round(additive_share, 6),
                },
            }
        text_pixel_count = int(np.count_nonzero(text_mask))
        region_reports.append(
            {
                "region_id": region.region_id,
                "label": region.label,
                "rect": region.public_dict()["rect"],
                "text_pixel_count": text_pixel_count,
                "background_pixel_count": int(np.count_nonzero(background_mask)),
                "text_luminance": round(text_luminance, 6),
                "background_luminance": round(background_sample_luminance, 6),
                "weighted_luminance_delta": round(
                    abs(text_luminance - background_sample_luminance), 6
                ),
                "contrast_ratio": round(ratio, 4),
                "readable": bool(readable),
                "threshold": TEXT_CONTRAST_THRESHOLD,
                "attribution": attribution,
                "related_layers": related_layers,
            }
        )
        region_mask = np.zeros(project.shape, dtype=bool)
        region_mask[region_slice] = text_mask
        region_mask_arrays[region.region_id] = region_mask

    report = {
        "method": (
            "WCAG relative luminance; text pixels weighted by text alpha, "
            "backdrop sampled from the composite before the typography layer."
        ),
        "threshold": TEXT_CONTRAST_THRESHOLD,
        "region_count": len(region_reports),
        "unreadable_region_count": low_contrast_count,
        "regions": region_reports,
    }
    return report, region_mask_arrays


def _swap_multiply_screen(
    project: ChapterProject,
) -> tuple[ChapterProject, int, int]:
    multiply_index = next(
        index
        for index, layer in enumerate(project.layers)
        if layer.blend_mode == "multiply"
    )
    screen_index = next(
        index
        for index, layer in enumerate(project.layers)
        if layer.blend_mode == "screen"
    )
    swapped = project.copy()
    swapped.layers[multiply_index], swapped.layers[screen_index] = (
        swapped.layers[screen_index],
        swapped.layers[multiply_index],
    )
    swapped.metadata = dict(project.metadata)
    swapped.metadata["layer_order"] = "screen_then_multiply"
    return swapped, multiply_index, screen_index


def analyze_order_sensitivity(
    project: ChapterProject, base_result: CompositeResult
) -> tuple[dict[str, Any], dict[str, np.ndarray]]:
    try:
        swapped_project, multiply_index, screen_index = _swap_multiply_screen(project)
    except StopIteration:
        empty_mask = np.zeros(project.shape, dtype=bool)
        return (
            {
                "enabled": False,
                "reason": "Both multiply and screen layers are required.",
                "regions": [],
            },
            {
                "mask": empty_mask,
                "color_delta": np.zeros(project.shape, dtype=np.float32),
                "luminance_delta": np.zeros(project.shape, dtype=np.float32),
                "band_id": np.zeros(project.shape, dtype=np.int32),
            },
        )
    swapped_result = composite_premultiplied(swapped_project, capture_ledger=False)
    color_delta = np.abs(
        swapped_result.rgba[:, :, :3] - base_result.rgba[:, :, :3]
    ).max(axis=2)
    base_luminance = relative_luminance(base_result.rgba[:, :, :3])
    swapped_luminance = relative_luminance(swapped_result.rgba[:, :, :3])
    signed_luminance_delta = swapped_luminance - base_luminance
    luminance_delta = np.abs(signed_luminance_delta)
    base_chroma = base_result.rgba[:, :, :3].max(axis=2) - base_result.rgba[
        :, :, :3
    ].min(axis=2)
    swapped_chroma = swapped_result.rgba[:, :, :3].max(axis=2) - swapped_result.rgba[
        :, :, :3
    ].min(axis=2)
    signed_chroma_delta = swapped_chroma - base_chroma
    sensitive_mask = (color_delta > ORDER_COLOR_TOLERANCE) | (
        luminance_delta > ORDER_LUMINANCE_TOLERANCE
    )
    labels, components = connected_components(sensitive_mask, min_area=6)
    regions = []
    for component in components:
        label_id = component["label"]
        band_mask = labels == label_id
        lum_change = float(signed_luminance_delta[band_mask].mean())
        chroma_change = float(signed_chroma_delta[band_mask].mean())
        luminance_is_dominant = abs(lum_change) >= abs(chroma_change) * 0.60
        if luminance_is_dominant and lum_change > 1.0e-5:
            direction = "screen_first_brighter"
            direction_label = "滤色前置后整体变亮"
        elif luminance_is_dominant and lum_change < -1.0e-5:
            direction = "screen_first_darker"
            direction_label = "滤色前置后整体变暗"
        elif chroma_change > 1.0e-5:
            direction = "screen_first_more_chromatic"
            direction_label = "滤色前置后色度升高"
        elif chroma_change < -1.0e-5:
            direction = "screen_first_less_chromatic"
            direction_label = "滤色前置后色度降低"
        else:
            direction = "mixed"
            direction_label = "亮度与色度方向混合"
        regions.append(
            {
                "region_id": label_id,
                "pixel_count": component["pixel_count"],
                "bbox": component["bbox"],
                "center": component["center"],
                "mean_color_delta": round(float(color_delta[band_mask].mean()), 6),
                "max_color_delta": round(float(color_delta[band_mask].max()), 6),
                "base_mean_luminance": round(float(base_luminance[band_mask].mean()), 6),
                "swapped_mean_luminance": round(
                    float(swapped_luminance[band_mask].mean()), 6
                ),
                "base_luminance_distribution": _distribution(
                    base_luminance[band_mask]
                ),
                "swapped_luminance_distribution": _distribution(
                    swapped_luminance[band_mask]
                ),
                "mean_luminance_delta": round(lum_change, 6),
                "base_mean_chroma": round(float(base_chroma[band_mask].mean()), 6),
                "swapped_mean_chroma": round(
                    float(swapped_chroma[band_mask].mean()), 6
                ),
                "base_chroma_distribution": _distribution(
                    base_chroma[band_mask]
                ),
                "swapped_chroma_distribution": _distribution(
                    swapped_chroma[band_mask]
                ),
                "mean_chroma_delta": round(chroma_change, 6),
                "direction": direction,
                "direction_label": direction_label,
            }
        )
    regions.sort(key=lambda item: (-item["pixel_count"], item["region_id"]))
    report = {
        "enabled": True,
        "baseline_order": "multiply_then_screen",
        "swapped_order": "screen_then_multiply",
        "multiply_layer": {
            "index": multiply_index,
            "layer_id": project.layers[multiply_index].layer_id,
        },
        "screen_layer": {
            "index": screen_index,
            "layer_id": project.layers[screen_index].layer_id,
        },
        "color_tolerance": ORDER_COLOR_TOLERANCE,
        "luminance_tolerance": ORDER_LUMINANCE_TOLERANCE,
        "sensitive_pixel_count": int(sensitive_mask.sum()),
        "region_count": len(regions),
        "regions": regions,
        "metrics": {
            "global_mean_luminance_delta": round(
                float(signed_luminance_delta.mean()), 6
            ),
            "global_mean_chroma_delta": round(
                float(signed_chroma_delta.mean()), 6
            ),
            "global_max_color_delta": round(float(color_delta.max()), 6),
        },
    }
    arrays = {
        "mask": sensitive_mask,
        "color_delta": color_delta.astype(np.float32),
        "luminance_delta": signed_luminance_delta.astype(np.float32),
        "chroma_delta": signed_chroma_delta.astype(np.float32),
        "band_id": labels.astype(np.int32),
        "swapped_rgba": swapped_result.rgba.astype(np.float32),
    }
    return report, arrays


def run_analyses(
    project: ChapterProject, result: CompositeResult
) -> dict[str, Any]:
    halo_report, halo_arrays = analyze_halo_overflow(project, result)
    spill_report, spill_arrays = analyze_edge_spill(project, result)
    text_report, text_arrays = analyze_text_contrast(project, result)
    order_report, order_arrays = analyze_order_sensitivity(project, result)
    return {
        "halo": {"report": halo_report, "arrays": halo_arrays},
        "spill": {"report": spill_report, "arrays": spill_arrays},
        "text": {"report": text_report, "arrays": text_arrays},
        "order": {"report": order_report, "arrays": order_arrays},
    }

