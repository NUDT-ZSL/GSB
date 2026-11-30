"""Candidate region generation, de-duplication and adhesion splitting."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .geometry import Box, center, clamp, iou, overlap_1d
from .imaging import (
    Component,
    box_blur,
    color_distance,
    connected_components,
    dilate,
    estimate_background,
    rgb_to_gray,
    rgb_to_hsv,
    sobel_gradient,
)


@dataclass
class ImageContext:
    rgb: np.ndarray
    alpha: np.ndarray
    gray: np.ndarray
    hsv: np.ndarray
    background: np.ndarray
    background_gray: float
    theme: str
    gx: np.ndarray
    gy: np.ndarray
    gradient: np.ndarray
    edge_mask: np.ndarray
    threshold: float
    height: int
    width: int


@dataclass
class Candidate:
    bbox: Box
    source: str
    region_quality: float
    border_coverage: float
    interior_contrast: float
    fill_ratio: float
    adjacency_split: bool = False
    split_parent: Box | None = None
    split_area_coverage: float = 1.0
    notes: list[str] = field(default_factory=list)

    @property
    def xywh(self) -> list[float]:
        x1, y1, x2, y2 = self.bbox
        return [float(x1), float(y1), float(x2 - x1), float(y2 - y1)]


def build_image_context(rgb: np.ndarray, alpha: np.ndarray, config: dict[str, Any]) -> ImageContext:
    height, width = rgb.shape[:2]
    background, background_gray = estimate_background(rgb, alpha)
    gray = rgb_to_gray(rgb)
    hsv = rgb_to_hsv(rgb)
    blurred = box_blur(gray, 1)
    gx, gy, gradient = sobel_gradient(blurred)
    foreground_alpha = alpha > 16
    gradient_values = gradient[foreground_alpha] if np.any(foreground_alpha) else gradient.reshape(-1)
    percentile = float(config["thresholds"]["edge_percentile"])
    threshold = max(
        float(config["thresholds"]["edge_floor"]),
        float(np.percentile(gradient_values, percentile)) if gradient_values.size else 0.0,
    )
    edge_mask = (gradient >= threshold) & foreground_alpha
    theme = infer_theme(background_gray, rgb, config)
    return ImageContext(
        rgb=rgb,
        alpha=alpha,
        gray=gray,
        hsv=hsv,
        background=background,
        background_gray=background_gray,
        theme=theme,
        gx=gx,
        gy=gy,
        gradient=gradient,
        edge_mask=edge_mask,
        threshold=threshold,
        height=height,
        width=width,
    )


def infer_theme(background_gray: float, rgb: np.ndarray, config: dict[str, Any]) -> str:
    configured = config.get("theme", {})
    distances: dict[str, float] = {}
    for name, values in configured.items():
        if not isinstance(values, dict):
            continue
        expected = values.get("background")
        if isinstance(expected, (list, tuple)) and len(expected) == 3:
            expected_gray = 0.299 * expected[0] + 0.587 * expected[1] + 0.114 * expected[2]
            distances[name] = abs(background_gray - expected_gray)
    if distances:
        nearest = min(distances, key=distances.get)
        if distances[nearest] <= 65 or len(distances) == 1:
            return nearest
    return "dark" if background_gray < 105.0 else "light"


def _side_coverages(edge_mask: np.ndarray, box: Box, band: int) -> list[float]:
    h, w = edge_mask.shape
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    if bw < 2 or bh < 2:
        return [0.0, 0.0, 0.0, 0.0]
    band = max(1, min(band, bw // 3, bh // 3))
    top = edge_mask[y1 : y1 + band, x1:x2]
    bottom = edge_mask[max(y1, y2 - band) : y2, x1:x2]
    left = edge_mask[y1:y2, x1 : x1 + band]
    right = edge_mask[y1:y2, max(x1, x2 - band) : x2]
    coverage = [
        np.any(top, axis=0).mean() if top.size else 0.0,
        np.any(bottom, axis=0).mean() if bottom.size else 0.0,
        np.any(left, axis=1).mean() if left.size else 0.0,
        np.any(right, axis=1).mean() if right.size else 0.0,
    ]
    return [float(value) for value in coverage]


def _edge_side_coverage(edge_mask: np.ndarray, box: Box, band: int) -> float:
    coverage = _side_coverages(edge_mask, box, band)
    # A complete outline should have all four sides. Taking a mean with a
    # minimum component prevents a single long line from being accepted.
    ordered = sorted(coverage)
    return 0.7 * float(np.mean(ordered)) + 0.3 * ordered[1]


def _refine_box_to_edges(ctx: ImageContext, box: Box) -> Box:
    """Snap a color-surface proposal to the strongest nearby border lines."""
    x1, y1, x2, y2 = box
    w, h = x2 - x1, y2 - y1
    if w < 8 or h < 8:
        return box
    search_x = max(3, min(14, int(round(w * 0.075))))
    search_y = max(3, min(14, int(round(h * 0.13))))
    yy1 = y1 + max(1, int(h * 0.18))
    yy2 = y2 - max(1, int(h * 0.18))
    xx1 = x1 + max(1, int(w * 0.18))
    xx2 = x2 - max(1, int(w * 0.18))
    strong = (ctx.gradient >= ctx.threshold).astype(np.float32)
    if yy2 <= yy1 or xx2 <= xx1:
        return box
    column_score = strong[yy1:yy2, x1:x2].mean(axis=0)
    row_score = strong[y1:y2, xx1:xx2].mean(axis=1)
    left_candidates = column_score[: min(search_x, column_score.size)]
    right_candidates = column_score[max(0, column_score.size - search_x) :]
    top_candidates = row_score[: min(search_y, row_score.size)]
    bottom_candidates = row_score[max(0, row_score.size - search_y) :]
    if not left_candidates.size or not top_candidates.size:
        return box
    left_offset = int(np.argmax(left_candidates))
    right_offset = int(np.argmax(right_candidates))
    top_offset = int(np.argmax(top_candidates))
    bottom_offset = int(np.argmax(bottom_candidates))
    if float(left_candidates[left_offset]) < 0.12 or float(right_candidates[right_offset]) < 0.12:
        return box
    if float(top_candidates[top_offset]) < 0.12 or float(bottom_candidates[bottom_offset]) < 0.12:
        return box
    nx1 = x1 + left_offset
    nx2 = x2 - right_candidates.size + right_offset + 1
    ny1 = y1 + top_offset
    ny2 = y2 - bottom_candidates.size + bottom_offset + 1
    if nx2 - nx1 < max(6, int(w * 0.50)) or ny2 - ny1 < max(6, int(h * 0.50)):
        return box
    return nx1, ny1, nx2, ny2


def _interior_contrast(ctx: ImageContext, box: Box) -> float:
    x1, y1, x2, y2 = box
    h, w = ctx.height, ctx.width
    margin_x = max(2, int(round((x2 - x1) * 0.14)))
    margin_y = max(2, int(round((y2 - y1) * 0.14)))
    ix1, iy1 = min(x2 - 1, x1 + margin_x), min(y2 - 1, y1 + margin_y)
    ix2, iy2 = max(ix1 + 1, x2 - margin_x), max(iy1 + 1, y2 - margin_y)
    inner = ctx.rgb[iy1:iy2, ix1:ix2]
    if inner.size == 0:
        return 0.0
    local_median = np.median(inner.reshape(-1, 3), axis=0)
    return float(np.median(color_distance(inner, local_median)))


def _candidate_from_component(
    ctx: ImageContext,
    component: Component,
    source: str,
    config: dict[str, Any],
) -> Candidate | None:
    refined_box = _refine_box_to_edges(ctx, component.bbox)
    x1, y1, x2, y2 = refined_box
    bw, bh = x2 - x1, y2 - y1
    width, height = ctx.width, ctx.height
    min_w = max(7, int(round(width * float(config["thresholds"]["min_relative_width"]))))
    min_h = max(6, int(round(height * float(config["thresholds"]["min_relative_height"]))))
    max_area = width * height * float(config["thresholds"]["max_candidate_area_fraction"])
    if bw < min_w or bh < min_h or bw * bh > max_area:
        return None
    aspect = bw / float(max(1, bh))
    if aspect < 0.50 or aspect > 16.0:
        return None
    border_band = max(2, int(round(min(bw, bh) * float(config["thresholds"]["border_band_ratio"]))))
    border_coverage = _edge_side_coverage(ctx.edge_mask, refined_box, border_band)
    interior_contrast = _interior_contrast(ctx, refined_box)
    if source.startswith("edge"):
        if border_coverage < float(config["thresholds"]["border_coverage_min"]):
            return None
    else:
        # A color component is useful only when it is a reasonably solid
        # surface. Individual letters and thin decorative lines fail here.
        if component.fill_ratio < 0.58 and border_coverage < 0.24:
            return None
        if component.area < width * height * 0.00006:
            return None
    shape_quality = clamp(1.0 - max(0.0, abs(np.log(max(aspect, 0.01) / 2.2)) / 4.0))
    quality = (
        0.50 * clamp(border_coverage / 0.70)
        + 0.28 * clamp(component.fill_ratio / 0.90)
        + 0.12 * shape_quality
        + 0.10 * clamp(interior_contrast / 42.0)
    )
    source_bonus = 0.03 if source == "edge_raw" else 0.015
    return Candidate(
        bbox=refined_box,
        source=source,
        region_quality=clamp(quality + source_bonus),
        border_coverage=float(border_coverage),
        interior_contrast=float(interior_contrast),
        fill_ratio=float(component.fill_ratio),
    )


def _contrast_mask(ctx: ImageContext, config: dict[str, Any]) -> np.ndarray:
    distance = color_distance(ctx.rgb, ctx.background)
    floor = float(config["thresholds"]["contrast_floor"])
    # Keep controls whose fill is close to the page but whose border/text
    # still creates local contrast.
    local = np.abs(ctx.gray - box_blur(ctx.gray, 3))
    threshold = max(floor, float(np.percentile(distance, 55)) * 0.38)
    return (distance >= threshold) | (local >= max(8.0, floor * 0.70))


def propose_candidates(ctx: ImageContext, config: dict[str, Any]) -> list[Candidate]:
    proposals: list[Candidate] = []

    # Raw edge components retain exact rectangle borders. A one-pixel
    # dilation bridges antialiased rounded corners without joining normal
    # controls, which are separated by several pixels.
    _, edge_components = connected_components(ctx.edge_mask, connectivity=8)
    for component in edge_components:
        candidate = _candidate_from_component(ctx, component, "edge_raw", config)
        if candidate is not None:
            proposals.append(candidate)
    bridged = dilate(ctx.edge_mask, 1, connectivity=8)
    _, bridged_components = connected_components(bridged, connectivity=8)
    for component in bridged_components:
        x1, y1, x2, y2 = component.bbox
        refined = (max(0, x1 + 1), max(0, y1 + 1), min(ctx.width, x2 - 1), min(ctx.height, y2 - 1))
        if refined[2] <= refined[0] or refined[3] <= refined[1]:
            refined = component.bbox
        component = Component(component.label, component.area, refined, component.fill_ratio)
        candidate = _candidate_from_component(ctx, component, "edge_bridged", config)
        if candidate is not None:
            proposals.append(candidate)

    _, color_components = connected_components(_contrast_mask(ctx, config), connectivity=4)
    for component in color_components:
        candidate = _candidate_from_component(ctx, component, "color_surface", config)
        if candidate is not None:
            proposals.append(candidate)

    proposals.extend(_border_pair_candidates(ctx, config))
    merged = _merge_candidates(proposals, config)
    split = _split_adhesions(ctx, merged, config)
    return _remove_nested_text(split, config)


def _border_pair_candidates(ctx: ImageContext, config: dict[str, Any]) -> list[Candidate]:
    """Pair long horizontal border runs when rounded corners break the graph."""
    h, w = ctx.height, ctx.width
    min_w = max(9, int(round(w * float(config["thresholds"]["min_relative_width"]))))
    _, components = connected_components(ctx.edge_mask, connectivity=8)
    horizontal: list[Box] = []
    vertical: list[Box] = []
    for component in components:
        x1, y1, x2, y2 = component.bbox
        bw, bh = x2 - x1, y2 - y1
        if bw >= min_w and bh <= max(5, int(round(h * 0.009))):
            horizontal.append(component.bbox)
        if bh >= min_w and bw <= max(5, int(round(w * 0.009))):
            vertical.append(component.bbox)
    results: list[Candidate] = []
    for top in horizontal:
        for bottom in horizontal:
            if bottom[1] <= top[3] + 3:
                continue
            overlap = overlap_1d(top[0], top[2], bottom[0], bottom[2])
            width = min(top[2] - top[0], bottom[2] - bottom[0])
            if width <= 0 or overlap / width < 0.72:
                continue
            box = (min(top[0], bottom[0]), top[1], max(top[2], bottom[2]), bottom[3])
            bw, bh = box[2] - box[0], box[3] - box[1]
            if bw < min_w or bh < max(6, int(round(h * 0.01))):
                continue
            if bw * bh > w * h * float(config["thresholds"]["max_candidate_area_fraction"]):
                continue
            border = _edge_side_coverage(ctx.edge_mask, box, max(2, int(round(min(bw, bh) * 0.05))))
            if border < 0.24:
                continue
            contrast = _interior_contrast(ctx, box)
            quality = clamp(0.55 * border / 0.75 + 0.25 + 0.20 * min(contrast / 40.0, 1.0))
            results.append(
                Candidate(
                    bbox=box,
                    source="border_pair",
                    region_quality=quality,
                    border_coverage=border,
                    interior_contrast=contrast,
                    fill_ratio=0.0,
                )
            )
    return results


def _merge_candidates(proposals: list[Candidate], config: dict[str, Any]) -> list[Candidate]:
    if not proposals:
        return []
    threshold = float(config["thresholds"]["candidate_iou_merge"])
    ordered = sorted(
        proposals,
        key=lambda candidate: (
            candidate.region_quality,
            candidate.border_coverage,
            candidate.bbox[2] - candidate.bbox[0],
        ),
        reverse=True,
    )
    kept: list[Candidate] = []
    for candidate in ordered:
        duplicate_index: int | None = None
        for index, existing in enumerate(kept):
            if iou(candidate.xywh, existing.xywh) >= threshold:
                duplicate_index = index
                break
            # Nearly identical boxes can differ by a pixel on each side.
            ca, cb = center(candidate.bbox), center(existing.bbox)
            distance = abs(ca[0] - cb[0]) + abs(ca[1] - cb[1])
            size_delta = abs((candidate.bbox[2] - candidate.bbox[0]) - (existing.bbox[2] - existing.bbox[0]))
            size_delta += abs((candidate.bbox[3] - candidate.bbox[1]) - (existing.bbox[3] - existing.bbox[1]))
            if distance <= 2.0 and size_delta <= 5:
                duplicate_index = index
                break
        if duplicate_index is None:
            kept.append(candidate)
        else:
            existing = kept[duplicate_index]
            if candidate.region_quality > existing.region_quality:
                candidate.notes.extend(existing.notes)
                kept[duplicate_index] = candidate
    return kept


def _seam_profile(ctx: ImageContext, box: Box, axis: str) -> np.ndarray:
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    if bw < 6 or bh < 6:
        return np.zeros(0, dtype=np.float32)
    if axis == "vertical":
        # Exclude rounded outer corners but retain most of the inner edge.
        yy1 = y1 + max(1, int(bh * 0.08))
        yy2 = y2 - max(1, int(bh * 0.08))
        crop = ctx.gradient[yy1:yy2, x1:x2]
        strong = (crop >= ctx.threshold).astype(np.float32)
        profile = strong.mean(axis=0)
        color_crop = ctx.rgb[yy1:yy2, x1:x2].astype(np.float32)
        if color_crop.shape[1] > 2:
            color_gradient = np.mean(np.abs(np.diff(color_crop, axis=1)), axis=(0, 2))
            color_profile = color_gradient / 55.0
            color_profile = np.pad(color_profile, (0, max(0, profile.size - color_profile.size)), mode="edge")
            profile = np.maximum(profile, np.clip(color_profile, 0.0, 1.0))
    else:
        xx1 = x1 + max(1, int(bw * 0.08))
        xx2 = x2 - max(1, int(bw * 0.08))
        crop = ctx.gradient[y1:y2, xx1:xx2]
        strong = (crop >= ctx.threshold).astype(np.float32)
        profile = strong.mean(axis=1)
        color_crop = ctx.rgb[y1:y2, xx1:xx2].astype(np.float32)
        if color_crop.shape[0] > 2:
            color_gradient = np.mean(np.abs(np.diff(color_crop, axis=0)), axis=(1, 2))
            color_profile = color_gradient / 55.0
            color_profile = np.pad(color_profile, (0, max(0, profile.size - color_profile.size)), mode="edge")
            profile = np.maximum(profile, np.clip(color_profile, 0.0, 1.0))
    if profile.size >= 5:
        profile = np.convolve(profile, np.array([0.20, 0.60, 0.20], dtype=np.float32), mode="same")
    return profile.astype(np.float32)


def _child_quality(ctx: ImageContext, box: Box, config: dict[str, Any]) -> float:
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    width, height = ctx.width, ctx.height
    if bw < max(6, int(width * 0.006)) or bh < max(6, int(height * 0.008)):
        return 0.0
    if bw / float(max(1, bh)) > 16.0:
        return 0.0
    band = max(2, int(round(min(bw, bh) * float(config["thresholds"]["border_band_ratio"]))))
    side_coverage = _side_coverages(ctx.edge_mask, box, band)
    if min(side_coverage) < 0.18:
        return 0.0
    border = _edge_side_coverage(ctx.edge_mask, box, band)
    contrast = _interior_contrast(ctx, box)
    return 0.66 * clamp(border / 0.62) + 0.34 * clamp(contrast / 40.0)


def _split_adhesions(ctx: ImageContext, candidates: list[Candidate], config: dict[str, Any]) -> list[Candidate]:
    output: list[Candidate] = []
    minimum_line = float(config["thresholds"]["adhesion_min_line_ratio"])
    min_coverage = float(config["thresholds"]["adhesion_area_coverage"])
    min_width = max(7, int(round(ctx.width * float(config["thresholds"]["min_relative_width"]))))
    min_height = max(7, int(round(ctx.height * float(config["thresholds"]["min_relative_height"]))))
    queue = list(candidates)
    attempts = 0
    while queue:
        candidate = queue.pop(0)
        attempts += 1
        if attempts > max(60, len(candidates) * 4):
            output.append(candidate)
            continue
        x1, y1, x2, y2 = candidate.bbox
        bw, bh = x2 - x1, y2 - y1
        aspect_now = bw / float(max(1, bh))
        if candidate.adjacency_split and aspect_now < 6.0:
            output.append(candidate)
            continue
        if bw < min_width * 1.6 or bh < min_height * 1.35:
            output.append(candidate)
            continue
        split_result: tuple[Box, Box, float] | None = None
        aspect = aspect_now
        if aspect >= 1.05:
            profile = _seam_profile(ctx, candidate.bbox, "vertical")
            split_result = _choose_split(
                ctx,
                candidate.bbox,
                profile,
                axis="vertical",
                minimum_line=minimum_line,
                config=config,
            )
        if split_result is None and aspect <= 0.95:
            profile = _seam_profile(ctx, candidate.bbox, "horizontal")
            split_result = _choose_split(
                ctx,
                candidate.bbox,
                profile,
                axis="horizontal",
                minimum_line=minimum_line,
                config=config,
            )
        if split_result is None:
            output.append(candidate)
            continue
        first, second, coverage = split_result
        if coverage < min_coverage:
            output.append(candidate)
            continue
        for child_box in (first, second):
            child_box = _refine_box_to_edges(ctx, child_box)
            child_quality = _child_quality(ctx, child_box, config)
            child = Candidate(
                bbox=child_box,
                source=f"{candidate.source}_split",
                region_quality=clamp(0.65 * child_quality + 0.35 * candidate.region_quality),
                border_coverage=_edge_side_coverage(
                    ctx.edge_mask,
                    child_box,
                    max(2, int(round(min(child_box[2] - child_box[0], child_box[3] - child_box[1]) * 0.045))),
                ),
                interior_contrast=_interior_contrast(ctx, child_box),
                fill_ratio=candidate.fill_ratio,
                adjacency_split=True,
                split_parent=candidate.bbox,
                split_area_coverage=coverage,
                notes=list(candidate.notes) + ["adhesion_split"],
            )
            queue.append(child)
    return _merge_candidates(output, config)


def _choose_split(
    ctx: ImageContext,
    box: Box,
    profile: np.ndarray,
    *,
    axis: str,
    minimum_line: float,
    config: dict[str, Any],
) -> tuple[Box, Box, float] | None:
    if profile.size < 8:
        return None
    x1, y1, x2, y2 = box
    bw, bh = x2 - x1, y2 - y1
    length = bw if axis == "vertical" else bh
    margin = max(7, int(round(length * 0.10)))
    min_child = max(7, int(round(ctx.width * 0.006)))
    if length - 2 * margin <= min_child:
        return None
    inner = profile[margin : length - margin]
    if inner.size == 0:
        return None
    candidates: list[tuple[float, int]] = []
    for index in range(1, inner.size - 1):
        value = float(inner[index])
        if value < minimum_line:
            continue
        if value < inner[index - 1] or value < inner[index + 1]:
            continue
        candidates.append((value, index + margin))
    for score, offset in sorted(candidates, reverse=True)[:6]:
        if axis == "vertical":
            first = (x1, y1, x1 + offset, y2)
            second = (x1 + offset, y1, x2, y2)
        else:
            first = (x1, y1, x2, y1 + offset)
            second = (x1, y1 + offset, x2, y2)
        if (first[2] - first[0]) < min_child or (second[2] - second[0]) < min_child:
            continue
        if (first[3] - first[1]) < max(6, int(ctx.height * 0.006)):
            continue
        quality_first = _child_quality(ctx, first, config)
        quality_second = _child_quality(ctx, second, config)
        if quality_first < 0.22 or quality_second < 0.22:
            continue
        # Splitting at a weak seam often cuts a label or an icon in half.
        if score < minimum_line + 0.08 and min(quality_first, quality_second) < 0.40:
            continue
        child_area = (first[2] - first[0]) * (first[3] - first[1])
        child_area += (second[2] - second[0]) * (second[3] - second[1])
        original_area = max(1, bw * bh)
        coverage = clamp(child_area / float(original_area))
        return first, second, coverage
    return None


def _remove_nested_text(candidates: list[Candidate], config: dict[str, Any]) -> list[Candidate]:
    """Remove small glyph/icon proposals contained by a real control box."""
    ordered = sorted(
        candidates,
        key=lambda item: (item.bbox[2] - item.bbox[0]) * (item.bbox[3] - item.bbox[1]),
        reverse=True,
    )
    kept: list[Candidate] = []
    for candidate in ordered:
        cx1, cy1, cx2, cy2 = candidate.bbox
        c_area = max(1, (cx2 - cx1) * (cy2 - cy1))
        contained = False
        for parent in kept:
            px1, py1, px2, py2 = parent.bbox
            p_area = max(1, (px2 - px1) * (py2 - py1))
            intersection = overlap_1d(cx1, cx2, px1, px2) * overlap_1d(cy1, cy2, py1, py2)
            if intersection / c_area > 0.82 and c_area / p_area < 0.42:
                contained = True
                break
        if not contained:
            kept.append(candidate)
    return sorted(kept, key=lambda item: (item.bbox[1], item.bbox[0]))
