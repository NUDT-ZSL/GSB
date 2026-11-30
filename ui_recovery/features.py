"""Aligned local appearance features for each candidate rectangle."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .candidates import Candidate, ImageContext
from .geometry import Box, clamp
from .imaging import color_distance, connected_components, dominant_color, rgb_to_hsv


@dataclass
class FeatureBundle:
    bbox: Box
    width: int
    height: int
    aspect: float
    area_fraction: float
    fill_color: np.ndarray
    fill_uniformity: float
    fill_saturation: float
    fill_luma: float
    fill_distance_bg: float
    ground_color: np.ndarray
    ink_ratio: float
    ink_contrast: float
    ink_bbox: tuple[float, float, float, float]
    ink_center_x: float
    ink_center_y: float
    central_ink_center_x: float
    central_ink_width_ratio: float
    content_width_ratio: float
    content_height_ratio: float
    left_ink_ratio: float
    middle_ink_ratio: float
    right_ink_ratio: float
    border_contrast: float
    neutral_border_contrast: float
    border_saturation: float
    border_accent_fraction: float
    border_width_px: float
    outer_contrast: float
    outer_accent_fraction: float
    focus_ring_contrast: float
    accent_fraction: float
    mark_fraction: float
    mark_bbox: tuple[float, float, float, float]
    chevron_score: float
    right_marker_count: int
    edge_density: float
    interior_gray_mean: float
    gray_p05: float
    gray_p95: float
    overlay_alpha: float
    overlay_color: np.ndarray
    restored: bool
    restored_fill_color: np.ndarray
    local_evidence: dict[str, Any] = field(default_factory=dict)


def _box_xywh(box: Box) -> tuple[float, float, float, float]:
    x1, y1, x2, y2 = box
    return float(x1), float(y1), float(x2 - x1), float(y2 - y1)


def _accent_fraction(hsv_pixels: np.ndarray, accent_rgb: np.ndarray, accent_hsv: np.ndarray) -> float:
    if hsv_pixels.size == 0:
        return 0.0
    saturation = hsv_pixels[:, 1]
    value = hsv_pixels[:, 2]
    accent_sat = float(accent_hsv[1])
    colored = (saturation >= max(0.28, accent_sat * 0.52)) & (value >= 0.16)
    if not np.any(colored):
        return 0.0
    # Hue difference is circular.
    hue_delta = np.abs(hsv_pixels[:, 0] - float(accent_hsv[0]))
    hue_delta = np.minimum(hue_delta, 1.0 - hue_delta)
    near_accent = colored & ((hue_delta <= 0.075) | (float(accent_hsv[1]) < 0.20))
    return float(np.mean(near_accent))


def _border_pixels_near_box(ctx: ImageContext, box: Box, width: int) -> np.ndarray:
    x1, y1, x2, y2 = box
    width = max(1, min(width, (x2 - x1) // 3, (y2 - y1) // 3))
    pieces = [
        ctx.rgb[y1 : y1 + width, x1:x2].reshape(-1, 3),
        ctx.rgb[y2 - width : y2, x1:x2].reshape(-1, 3),
        ctx.rgb[y1 + width : y2 - width, x1 : x1 + width].reshape(-1, 3),
        ctx.rgb[y1 + width : y2 - width, x2 - width : x2].reshape(-1, 3),
    ]
    if not pieces:
        return np.zeros((0, 3), dtype=np.uint8)
    return np.concatenate(pieces, axis=0)


def _outer_ring_pixels(ctx: ImageContext, box: Box, inner: int = 1, outer: int = 5) -> np.ndarray:
    x1, y1, x2, y2 = box
    ex1, ey1 = max(0, x1 - outer), max(0, y1 - outer)
    ex2, ey2 = min(ctx.width, x2 + outer), min(ctx.height, y2 + outer)
    ix1, iy1 = max(ex1, x1 - inner), max(ey1, y1 - inner)
    ix2, iy2 = min(ex2, x2 + inner), min(ey2, y2 + inner)
    pieces = [
        ctx.rgb[ey1:iy1, ex1:ex2].reshape(-1, 3),
        ctx.rgb[iy2:ey2, ex1:ex2].reshape(-1, 3),
        ctx.rgb[iy1:iy2, ex1:ix1].reshape(-1, 3),
        ctx.rgb[iy1:iy2, ix2:ex2].reshape(-1, 3),
    ]
    nonempty = [piece for piece in pieces if piece.size]
    if not nonempty:
        return np.zeros((0, 3), dtype=np.uint8)
    return np.concatenate(nonempty, axis=0)


def _scan_border_width(ctx: ImageContext, box: Box, accent_hsv: np.ndarray, fill_color: np.ndarray) -> float:
    """Measure the highlighted/border band along the four center scan lines."""
    x1, y1, x2, y2 = box
    cx, cy = (x1 + x2) // 2, (y1 + y2) // 2
    widths: list[int] = []
    stripe = 7
    for side in ("left", "right", "top", "bottom"):
        if side == "left":
            values = ctx.hsv[cy, max(0, x1 - 2) : min(ctx.width, x1 + stripe), :]
            colors = ctx.rgb[cy, max(0, x1 - 2) : min(ctx.width, x1 + stripe)]
        elif side == "right":
            values = ctx.hsv[cy, max(0, x2 - stripe) : min(ctx.width, x2 + 2), :]
            colors = ctx.rgb[cy, max(0, x2 - stripe) : min(ctx.width, x2 + 2)]
        elif side == "top":
            values = ctx.hsv[max(0, y1 - 2) : min(ctx.height, y1 + stripe), cx, :]
            colors = ctx.rgb[max(0, y1 - 2) : min(ctx.height, y1 + stripe), cx]
        else:
            values = ctx.hsv[max(0, y2 - stripe) : min(ctx.height, y2 + 2), cx, :]
            colors = ctx.rgb[max(0, y2 - stripe) : min(ctx.height, y2 + 2), cx]
        if values.size == 0:
            continue
        color_delta = color_distance(colors.reshape(1, -1, 3), fill_color).reshape(-1)
        hue_delta = np.abs(values[:, 0] - float(accent_hsv[0]))
        hue_delta = np.minimum(hue_delta, 1.0 - hue_delta)
        contrast_like = color_delta >= 24.0
        marked = contrast_like
        count = 0
        for flag in marked.tolist():
            if flag:
                count += 1
            elif count > 0:
                break
        widths.append(count)
    return float(np.median(widths)) if widths else 0.0


def _right_marker_score(
    ctx: ImageContext,
    box: Box,
    fill_color: np.ndarray,
    config: dict[str, Any],
) -> tuple[float, int]:
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    margin_x = max(2, int(round(w * 0.025)))
    margin_y = max(2, int(round(h * 0.15)))
    rx1 = x1 + int(round(w * (1.0 - float(config["classification"]["chevron_right_fraction"]))))
    crop = ctx.rgb[y1 + margin_y : y2 - margin_y, rx1 : x2 - margin_x]
    if crop.size == 0:
        return 0.0, 0
    distance = color_distance(crop, fill_color)
    ink = distance >= 22.0
    labels, components = connected_components(ink, connectivity=8)
    plausible: list[Any] = []
    ch, cw = ink.shape
    for component in components:
        bx1, by1, bx2, by2 = component.bbox
        bw, bh = bx2 - bx1, by2 - by1
        if component.area < 2:
            continue
        if bw <= max(3, cw * 0.72) and bh <= max(3, ch * 0.58) and bh >= 2:
            cy = (by1 + by2) / 2.0
            if ch * 0.20 <= cy <= ch * 0.80:
                plausible.append(component)
    if not plausible:
        return 0.0, 0
    count = len(plausible)
    best = max(plausible, key=lambda item: item.area)
    bx1, by1, bx2, by2 = best.bbox
    compact_area = best.area / float(max(1, cw * ch))
    aspect = (bx2 - bx1) / float(max(1, by2 - by1))
    shape_fit = clamp(1.0 - abs(aspect - 1.55) / 1.8)
    score = 0.62 if count <= 2 else 0.48
    score += 0.18 * shape_fit
    score += 0.15 * clamp(compact_area / 0.025)
    if count == 1:
        score += 0.08
    return clamp(score), count


def _estimate_overlay(
    ctx: ImageContext,
    box: Box,
    fill_color: np.ndarray,
    config: dict[str, Any],
) -> tuple[float, np.ndarray, np.ndarray, bool]:
    theme_values = config.get("theme", {}).get(ctx.theme, {})
    overlay_colors = theme_values.get("overlay_colors", [])
    best_alpha = 0.0
    best_color = np.asarray(ctx.background, dtype=np.float32)
    best_restored = np.asarray(fill_color, dtype=np.float32)
    background = np.asarray(ctx.background, dtype=np.float32)
    theme = config.get("theme", {}).get(ctx.theme, {})
    accent = np.asarray(theme.get("accent", [50, 120, 230]), dtype=np.float32)
    # Only surfaces with real chroma provide an unambiguous base for separating
    # an overlay from an intentionally neutral control surface. Neutral
    # controls are left unrestored rather than inventing an opacity value.
    fill_hsv = rgb_to_hsv(fill_color.reshape(1, 1, 3).astype(np.uint8))[0, 0]
    base_candidates: list[np.ndarray] = []
    if float(fill_hsv[1]) >= 0.16:
        base_candidates.append(accent)
    if float(np.linalg.norm(fill_color - background)) >= 25.0:
        base_candidates.append(background)
    for base in base_candidates:
        for raw_color in overlay_colors:
            if not isinstance(raw_color, (list, tuple)) or len(raw_color) != 3:
                continue
            overlay = np.asarray(raw_color, dtype=np.float32)
            direction = overlay - base
            denominator = float(np.dot(direction, direction))
            if denominator < 100.0:
                continue
            alpha = float(np.dot(fill_color - base, direction) / denominator)
            if not 0.10 <= alpha <= 0.82:
                continue
            predicted = base + alpha * direction
            residual = float(np.linalg.norm(fill_color - predicted))
            if residual > 20.0:
                continue
            # Neutral-surface restorations require a strong shift; otherwise a
            # slightly elevated dark/light surface is mistaken for a hover.
            if np.array_equal(base, background) and (
                alpha < 0.25 or float(np.linalg.norm(fill_color - background)) < 25.0
            ):
                continue
            if alpha > best_alpha:
                best_alpha = alpha
                best_color = overlay
                best_restored = base
    best_restored = np.clip(best_restored, 0.0, 255.0)
    return best_alpha, best_color.astype(np.float32), best_restored.astype(np.float32), best_alpha > 0.0


def overlay_color_or(background: np.ndarray, raw_colors: Any) -> np.ndarray:
    if isinstance(raw_colors, list) and raw_colors:
        first = raw_colors[0]
        if isinstance(first, (list, tuple)) and len(first) == 3:
            return np.asarray(first, dtype=np.float32)
    return np.asarray(background, dtype=np.float32)


def extract_features(
    ctx: ImageContext,
    candidate: Candidate,
    config: dict[str, Any],
) -> FeatureBundle:
    box = candidate.bbox
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    margin_x = max(2, int(round(w * 0.13)))
    margin_y = max(2, int(round(h * 0.13)))
    ix1, iy1 = min(x2 - 1, x1 + margin_x), min(y2 - 1, y1 + margin_y)
    ix2, iy2 = max(ix1 + 1, x2 - margin_x), max(iy1 + 1, y2 - margin_y)
    inner_rgb = ctx.rgb[iy1:iy2, ix1:ix2]
    inner_gray = ctx.gray[iy1:iy2, ix1:ix2]
    inner_hsv = ctx.hsv[iy1:iy2, ix1:ix2]
    ground_pixels = ctx.rgb[max(0, y1 - 7) : min(ctx.height, y1), max(0, x1 - 7) : min(ctx.width, x2 + 7)]
    if ground_pixels.size:
        ground_color, _ = dominant_color(ground_pixels)
    else:
        ground_color = np.asarray(ctx.background, dtype=np.float32)

    fill_color, fill_uniformity = dominant_color(inner_rgb, quantize=8)
    overlay_alpha, overlay_color, restored_fill, restored = _estimate_overlay(
        ctx, box, fill_color, config
    )
    color_for_analysis = restored_fill if restored else fill_color
    color_hsv = rgb_to_hsv(
        np.clip(np.round(color_for_analysis), 0, 255).astype(np.uint8).reshape(1, 1, 3)
    )[0, 0]
    fill_saturation = float(color_hsv[1])
    fill_luma = float(0.299 * color_for_analysis[0] + 0.587 * color_for_analysis[1] + 0.114 * color_for_analysis[2])
    fill_distance_bg = float(np.linalg.norm(color_for_analysis - ctx.background))

    difference = color_distance(inner_rgb, fill_color)
    noise = max(12.0, float(np.percentile(difference, 55)))
    ink_threshold = max(19.0, noise + 7.0)
    ink = difference >= ink_threshold
    ink_ratio = float(ink.mean()) if ink.size else 0.0
    if np.any(ink):
        ys, xs = np.nonzero(ink)
        lx, rx = int(xs.min()), int(xs.max()) + 1
        ty, by = int(ys.min()), int(ys.max()) + 1
        ink_bbox = (lx / float(max(1, ix2 - ix1)), ty / float(max(1, iy2 - iy1)),
                    (rx - lx) / float(max(1, ix2 - ix1)), (by - ty) / float(max(1, iy2 - iy1)))
        ink_center_x = (lx + rx) / 2.0 / float(max(1, ix2 - ix1))
        ink_center_y = (ty + by) / 2.0 / float(max(1, iy2 - iy1))
    else:
        ink_bbox = (0.0, 0.0, 0.0, 0.0)
        ink_center_x = 0.5
        ink_center_y = 0.5
    iw = max(1, ink.shape[1])
    left_ink = float(ink[:, : max(1, iw // 3)].mean()) if ink.size else 0.0
    middle_ink = float(ink[:, iw // 3 : max(iw // 3 + 1, 2 * iw // 3)].mean()) if ink.size else 0.0
    right_ink = float(ink[:, 2 * iw // 3 :].mean()) if ink.size else 0.0
    ink_contrast = max(0.0, float(np.percentile(inner_gray, 95) - np.percentile(inner_gray, 5)))
    central_ink_center_x = ink_center_x
    central_ink_width_ratio = ink_bbox[2]
    if ink.size and ink.shape[0] >= 4:
        band_a = int(ink.shape[0] * 0.28)
        band_b = max(band_a + 1, int(ink.shape[0] * 0.72))
        central_ink = ink[band_a:band_b]
        column_any = np.any(central_ink, axis=0)
        indices = np.flatnonzero(column_any)
        if indices.size:
            central_ink_center_x = float(indices.mean()) / max(1, central_ink.shape[1] - 1)
            central_ink_width_ratio = float(indices[-1] - indices[0] + 1) / max(1, central_ink.shape[1])

    border_width = max(3, int(round(min(w, h) * 0.075)))
    border_pixels = _border_pixels_near_box(ctx, box, border_width)
    if border_pixels.size:
        border_distances = np.linalg.norm(border_pixels.astype(np.float32) - ctx.background, axis=1)
        border_contrast = float(np.percentile(border_distances, 82))
        selected = border_pixels[border_distances >= np.percentile(border_distances, 68)]
        border_color = np.median(selected if selected.size else border_pixels, axis=0)
        border_hsv = rgb_to_hsv((selected if selected.size else border_pixels).reshape(1, -1, 3))[0]
        border_saturation = float(np.median(border_hsv[:, 1]))
        neutral_mask = border_hsv[:, 1] <= 0.24
        if np.any(neutral_mask):
            neutral_distances = np.linalg.norm(
                (selected if selected.size else border_pixels)[neutral_mask].astype(np.float32)
                - ctx.background,
                axis=1,
            )
            neutral_border_contrast = float(np.percentile(neutral_distances, 82))
        else:
            neutral_border_contrast = 0.0
    else:
        border_color = np.asarray(ctx.background, dtype=np.float32)
        border_contrast = 0.0
        border_saturation = 0.0
        neutral_border_contrast = 0.0
    theme = config.get("theme", {}).get(ctx.theme, {})
    accent_rgb = np.asarray(theme.get("accent", [50, 120, 230]), dtype=np.float32)
    accent_hsv = rgb_to_hsv(accent_rgb.astype(np.uint8).reshape(1, 1, 3))[0, 0]
    accent_fraction = _accent_fraction(inner_hsv.reshape(-1, 3), accent_rgb, accent_hsv)
    border_accent = _accent_fraction(rgb_to_hsv(border_pixels.reshape(1, -1, 3))[0], accent_rgb, accent_hsv)
    outer_pixels = _outer_ring_pixels(ctx, box, 1, 5)
    if outer_pixels.size:
        outer_hsv = rgb_to_hsv(outer_pixels.reshape(1, -1, 3))[0]
        outer_accent = _accent_fraction(outer_hsv, accent_rgb, accent_hsv)
        outer_contrast = float(
            np.median(np.linalg.norm(outer_pixels.astype(np.float32) - ctx.background, axis=1))
        )
    else:
        outer_accent = 0.0
        outer_contrast = 0.0
    focus_ring_contrast = max(border_contrast, outer_contrast)
    border_width_px = _scan_border_width(ctx, box, accent_hsv, fill_color)

    # Mark evidence is deliberately local: central 64% of a square control.
    mark_fraction = 0.0
    mark_bbox = (0.0, 0.0, 0.0, 0.0)
    inner_h, inner_w = inner_rgb.shape[:2]
    if inner_h >= 4 and inner_w >= 4:
        mx1, mx2 = int(inner_w * 0.18), int(inner_w * 0.82)
        my1, my2 = int(inner_h * 0.18), int(inner_h * 0.82)
        central = inner_rgb[my1:my2, mx1:mx2]
        central_hsv = inner_hsv[my1:my2, mx1:mx2]
        if central.size:
            central_dist = color_distance(central, fill_color)
            strong = central_dist >= max(24.0, ink_threshold)
            accent_like = (
                (central_hsv[:, :, 1] >= max(0.28, float(accent_hsv[1]) * 0.50))
                & (central_hsv[:, :, 2] >= 0.15)
            )
            mark_mask = strong | accent_like
            mark_fraction = float(mark_mask.mean())
            if np.any(mark_mask):
                ys, xs = np.nonzero(mark_mask)
                mark_bbox = (
                    float(xs.min()) / max(1, central.shape[1]),
                    float(ys.min()) / max(1, central.shape[0]),
                    float(xs.max() - xs.min() + 1) / max(1, central.shape[1]),
                    float(ys.max() - ys.min() + 1) / max(1, central.shape[0]),
                )

    chevron_score, marker_count = _right_marker_score(ctx, box, fill_color, config)
    edge_density = float((ctx.gradient[iy1:iy2, ix1:ix2] >= ctx.threshold).mean())
    evidence = {
        "fill": {
            "source": "interior_dominant_color",
            "value": [round(float(value), 3) for value in color_for_analysis],
            "uniformity": round(fill_uniformity, 5),
        },
        "ink": {
            "source": "interior_gray_p95_minus_p05",
            "value": round(ink_contrast, 4),
            "ratio": round(ink_ratio, 5),
        },
        "border": {
            "source": "near_border_gradient_color",
            "contrast": round(border_contrast, 4),
            "saturation": round(border_saturation, 5),
            "highlight_band_px": round(border_width_px, 3),
            "accent_fraction": round(border_accent, 5),
        },
        "outer_ring": {
            "source": "two_to_five_px_outer_ring",
            "contrast": round(outer_contrast, 4),
            "accent_fraction": round(outer_accent, 5),
        },
        "mark": {
            "source": "central_marker_area_ratio",
            "value": round(mark_fraction, 5),
            "bbox": [round(value, 4) for value in mark_bbox],
        },
        "overlay": {
            "source": "background_to_overlay_color_projection",
            "estimated_alpha": round(overlay_alpha, 5),
            "color": [round(float(value), 2) for value in overlay_color],
            "restored": restored,
        },
    }
    return FeatureBundle(
        bbox=box,
        width=w,
        height=h,
        aspect=w / float(max(1, h)),
        area_fraction=(w * h) / float(max(1, ctx.width * ctx.height)),
        fill_color=fill_color,
        fill_uniformity=fill_uniformity,
        fill_saturation=fill_saturation,
        fill_luma=fill_luma,
        fill_distance_bg=fill_distance_bg,
        ground_color=ground_color,
        ink_ratio=ink_ratio,
        ink_contrast=ink_contrast,
        ink_bbox=ink_bbox,
        ink_center_x=ink_center_x,
        ink_center_y=ink_center_y,
        central_ink_center_x=central_ink_center_x,
        central_ink_width_ratio=central_ink_width_ratio,
        content_width_ratio=ink_bbox[2],
        content_height_ratio=ink_bbox[3],
        left_ink_ratio=left_ink,
        middle_ink_ratio=middle_ink,
        right_ink_ratio=right_ink,
        border_contrast=border_contrast,
        neutral_border_contrast=neutral_border_contrast,
        border_saturation=border_saturation,
        border_accent_fraction=border_accent,
        border_width_px=border_width_px,
        outer_contrast=outer_contrast,
        outer_accent_fraction=outer_accent,
        focus_ring_contrast=focus_ring_contrast,
        accent_fraction=accent_fraction,
        mark_fraction=mark_fraction,
        mark_bbox=mark_bbox,
        chevron_score=chevron_score,
        right_marker_count=marker_count,
        edge_density=edge_density,
        interior_gray_mean=float(np.mean(inner_gray)) if inner_gray.size else 0.0,
        gray_p05=float(np.percentile(inner_gray, 5)) if inner_gray.size else 0.0,
        gray_p95=float(np.percentile(inner_gray, 95)) if inner_gray.size else 0.0,
        overlay_alpha=overlay_alpha,
        overlay_color=overlay_color,
        restored=restored,
        restored_fill_color=restored_fill,
        local_evidence=evidence,
    )


def refine_neutral_overlays(
    features_list: list[FeatureBundle],
    theme: str,
    config: dict[str, Any],
) -> None:
    """Use the repeated neutral surface in an image to uncover input overlays."""
    neutral = [
        features
        for features in features_list
        if features.fill_saturation <= 0.24
        and features.fill_uniformity >= 0.70
        and not features.restored
    ]
    if len(neutral) < 3:
        return
    buckets: dict[tuple[int, int, int], list[np.ndarray]] = {}
    for features in neutral:
        color = features.fill_color
        key = (int(round(color[0] / 8)) * 8, int(round(color[1] / 8)) * 8, int(round(color[2] / 8)) * 8)
        buckets.setdefault(key, []).append(color)
    common_key, common_values = max(buckets.items(), key=lambda item: len(item[1]))
    if len(common_values) < max(2, len(neutral) // 3):
        return
    common_surface = np.median(np.stack(common_values, axis=0), axis=0).astype(np.float32)
    theme_values = config.get("theme", {}).get(theme, {})
    overlay_colors = theme_values.get("overlay_colors", [])
    for features in neutral:
        observed = features.fill_color
        observed_distance = float(np.linalg.norm(observed - common_surface))
        if observed_distance < 7.0:
            continue
        best: tuple[float, np.ndarray, float] | None = None
        for raw_color in overlay_colors:
            if not isinstance(raw_color, (list, tuple)) or len(raw_color) != 3:
                continue
            overlay = np.asarray(raw_color, dtype=np.float32)
            direction = overlay - common_surface
            denominator = float(np.dot(direction, direction))
            if denominator < 100.0:
                continue
            alpha = float(np.dot(observed - common_surface, direction) / denominator)
            if not 0.10 <= alpha <= 0.76:
                continue
            predicted = common_surface + alpha * direction
            residual = float(np.linalg.norm(observed - predicted))
            if residual > 12.0:
                continue
            if best is None or residual < best[2]:
                best = (alpha, overlay, residual)
        if best is None:
            continue
        alpha, overlay, _ = best
        restored_hsv = rgb_to_hsv(
            np.clip(np.round(common_surface), 0, 255).astype(np.uint8).reshape(1, 1, 3)
        )[0, 0]
        features.overlay_alpha = alpha
        features.overlay_color = overlay
        features.restored = True
        features.restored_fill_color = common_surface
        features.fill_saturation = float(restored_hsv[1])
        features.fill_luma = float(
            0.299 * common_surface[0] + 0.587 * common_surface[1] + 0.114 * common_surface[2]
        )
        features.fill_distance_bg = float(
            np.linalg.norm(common_surface - np.asarray(features.ground_color, dtype=np.float32))
        )
        features.local_evidence["overlay"] = {
            "source": "repeated_neutral_surface_to_overlay_color_projection",
            "estimated_alpha": round(alpha, 5),
            "color": [round(float(value), 2) for value in overlay],
            "restored": True,
        }
        features.local_evidence["fill"] = {
            "source": "restored_interior_dominant_color",
            "value": [round(float(value), 3) for value in common_surface],
            "uniformity": round(features.fill_uniformity, 5),
        }
