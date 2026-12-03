"""Candidate block aggregation, directional merge, filtering and grading."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class Region:
    region_id: str
    block_coords: tuple[tuple[int, int], ...]
    block_bbox: tuple[int, int, int, int]
    pixel_bbox: tuple[int, int, int, int]
    area_blocks: int
    area_px: int
    width_px: int
    height_px: int
    aspect_ratio: float
    mean_score: float
    max_score: float
    meter_start: float
    meter_end: float
    confidence: float
    grade: str
    grade_code: str
    filter_reason: str


def connected_components(mask: np.ndarray) -> list[list[tuple[int, int]]]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components: list[list[tuple[int, int]]] = []
    for row in range(height):
        for col in range(width):
            if not mask[row, col] or visited[row, col]:
                continue
            stack = [(row, col)]
            visited[row, col] = True
            coords: list[tuple[int, int]] = []
            while stack:
                current_row, current_col = stack.pop()
                coords.append((current_row, current_col))
                for dr, dc in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    nr = current_row + dr
                    nc = current_col + dc
                    if (
                        0 <= nr < height
                        and 0 <= nc < width
                        and mask[nr, nc]
                        and not visited[nr, nc]
                    ):
                        visited[nr, nc] = True
                        stack.append((nr, nc))
            components.append(coords)
    return components


def _component_interval(
    coords: list[tuple[int, int]], ux: float, uy: float
) -> tuple[float, float]:
    rows = [coord[0] for coord in coords]
    cols = [coord[1] for coord in coords]
    r0, r1 = min(rows), max(rows) + 1
    c0, c1 = min(cols), max(cols) + 1
    projections = [
        c0 * ux + r0 * uy,
        c1 * ux + r0 * uy,
        c0 * ux + r1 * uy,
        c1 * ux + r1 * uy,
    ]
    return min(projections), max(projections)


def _positive_gap(a: tuple[float, float], b: tuple[float, float]) -> float:
    return max(0.0, max(a[0], b[0]) - min(a[1], b[1]))


def merge_components(
    components: list[list[tuple[int, int]]],
    angle: float,
    block_h: int,
    block_w: int,
    config: dict[str, Any],
) -> list[list[tuple[int, int]]]:
    if len(components) <= 1:
        return components
    ux, uy = float(np.cos(angle)), float(np.sin(angle))
    vx, vy = -uy, ux
    along_block = abs(block_h * uy) + abs(block_w * ux)
    perp_block = abs(block_h * vy) + abs(block_w * vx)
    along_limit = (
        float(config["detection"]["merge_along_gap_blocks"]) * along_block + 1e-9
    )
    perp_limit = (
        float(config["detection"]["merge_perp_gap_blocks"]) * perp_block + 1e-9
    )
    count = len(components)
    parent = list(range(count))

    def find(node: int) -> int:
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    def union(first: int, second: int) -> None:
        root_first = find(first)
        root_second = find(second)
        if root_first != root_second:
            parent[max(root_first, root_second)] = min(root_first, root_second)

    intervals = []
    bboxes = []
    for component in components:
        rows = [coord[0] for coord in component]
        cols = [coord[1] for coord in component]
        bboxes.append((min(rows), min(cols), max(rows) + 1, max(cols) + 1))
        intervals.append(
            (
                _component_interval(component, ux, uy),
                _component_interval(component, vx, vy),
            )
        )
    physical_gap_limit = float(
        config["detection"]["merge_along_gap_blocks"]
        + config["detection"]["merge_perp_gap_blocks"]
        + 1
    )
    for first in range(count):
        for second in range(first + 1, count):
            along_first, perp_first = intervals[first]
            along_second, perp_second = intervals[second]
            first_r0, first_c0, first_r1, first_c1 = bboxes[first]
            second_r0, second_c0, second_r1, second_c1 = bboxes[second]
            row_gap = max(
                0, max(first_r0, second_r0) - min(first_r1, second_r1)
            )
            col_gap = max(
                0, max(first_c0, second_c0) - min(first_c1, second_c1)
            )
            if (
                max(row_gap, col_gap) <= physical_gap_limit
                and _positive_gap(along_first, along_second) <= along_limit
                and _positive_gap(perp_first, perp_second) <= perp_limit
            ):
                union(first, second)

    groups: dict[int, list[tuple[int, int]]] = {}
    for index, component in enumerate(components):
        root = find(index)
        groups.setdefault(root, []).extend(component)
    return [sorted(groups[root]) for root in sorted(groups)]


def _region_mask(
    coords: list[tuple[int, int]],
    image_h: int,
    image_w: int,
    block_h: int,
    block_w: int,
    scores: np.ndarray,
) -> tuple[np.ndarray, tuple[int, int, int, int], float, float]:
    mask = np.zeros((image_h, image_w), dtype=bool)
    rows = [coord[0] for coord in coords]
    cols = [coord[1] for coord in coords]
    r0, r1 = min(rows), max(rows) + 1
    c0, c1 = min(cols), max(cols) + 1
    y0 = max(0, r0 * block_h)
    y1 = min(image_h, r1 * block_h)
    x0 = max(0, c0 * block_w)
    x1 = min(image_w, c1 * block_w)
    for row, col in coords:
        ys = max(0, row * block_h)
        ye = min(image_h, (row + 1) * block_h)
        xs = max(0, col * block_w)
        xe = min(image_w, (col + 1) * block_w)
        mask[ys:ye, xs:xe] = True
    values = np.asarray([scores[row, col] for row, col in coords], dtype=np.float64)
    return mask, (x0, y0, x1, y1), float(np.mean(values)), float(np.max(values))


def aggregate_regions(
    candidate_mask: np.ndarray,
    score_map: np.ndarray,
    texture_angle: float,
    image_h: int,
    image_w: int,
    block_h: int,
    block_w: int,
    start_meter: float,
    pixels_per_meter: float,
    config: dict[str, Any],
) -> tuple[list[Region], np.ndarray, list[dict[str, Any]]]:
    components = connected_components(candidate_mask)
    merged = merge_components(components, texture_angle, block_h, block_w, config)
    detection = config["detection"]
    residual_threshold = float(detection["residual_threshold"])
    min_area = int(detection["min_region_area_px"])
    max_area = float(detection["max_region_area_fraction"]) * image_h * image_w
    regions: list[Region] = []
    discarded: list[dict[str, Any]] = []
    masks: list[np.ndarray] = []

    for coords in merged:
        mask, bbox, mean_score, max_score = _region_mask(
            coords, image_h, image_w, block_h, block_w, score_map
        )
        x0, y0, x1, y1 = bbox
        width_px = x1 - x0
        height_px = y1 - y0
        area_px = int(np.count_nonzero(mask))
        aspect = max(width_px, height_px) / max(1, min(width_px, height_px))
        reason = ""
        if area_px < min_area:
            reason = "area_below_min"
        elif area_px > max_area:
            reason = "area_above_max"
        elif aspect > float(detection["max_region_aspect_ratio"]):
            reason = "aspect_above_max"
        elif mean_score < residual_threshold * float(
            detection["min_region_residual_factor"]
        ):
            reason = "mean_residual_below_min"
        elif (
            aspect >= float(detection["thin_aspect_ratio"])
            and min(width_px, height_px) <= float(detection["thin_max_width_px"])
            and mean_score
            < residual_threshold * float(detection["thin_residual_factor"])
        ):
            reason = "thin_low_contrast_texture"

        if reason:
            discarded.append(
                {
                    "block_bbox_xyxy": [
                        min(coord[1] for coord in coords),
                        min(coord[0] for coord in coords),
                        max(coord[1] for coord in coords) + 1,
                        max(coord[0] for coord in coords) + 1,
                    ],
                    "pixel_bbox_xyxy": list(bbox),
                    "area_px": area_px,
                    "aspect_ratio": round(aspect, 6),
                    "mean_residual": round(mean_score, 6),
                    "filter_reason": reason,
                }
            )
            continue

        strength = mean_score / max(1e-9, residual_threshold)
        reference = float(detection["confidence_reference_strength"])
        strength_factor = float(
            np.clip((strength - 1.0) / max(1e-9, reference - 1.0), 0.0, 1.0)
        )
        area_factor = min(1.0, area_px / max(1.0, min_area * 12.0))
        confidence = float(np.clip(0.70 * strength_factor + 0.30 * area_factor, 0.0, 1.0))
        if confidence >= float(detection["confidence_confirm"]):
            grade, grade_code = "确认", "confirmed"
        elif confidence >= float(detection["confidence_suspect"]):
            grade, grade_code = "可疑", "suspicious"
        else:
            grade, grade_code = "忽略", "ignored"
        regions.append(
            Region(
                region_id="",
                block_coords=tuple(coords),
                block_bbox=(
                    min(coord[1] for coord in coords),
                    min(coord[0] for coord in coords),
                    max(coord[1] for coord in coords) + 1,
                    max(coord[0] for coord in coords) + 1,
                ),
                pixel_bbox=(x0, y0, x1, y1),
                area_blocks=len(coords),
                area_px=area_px,
                width_px=width_px,
                height_px=height_px,
                aspect_ratio=aspect,
                mean_score=mean_score,
                max_score=max_score,
                meter_start=float(start_meter) + y0 / pixels_per_meter,
                meter_end=float(start_meter) + y1 / pixels_per_meter,
                confidence=confidence,
                grade=grade,
                grade_code=grade_code,
                filter_reason="",
            )
        )
        masks.append(mask)

    order = sorted(
        range(len(regions)),
        key=lambda idx: (
            regions[idx].meter_start,
            regions[idx].pixel_bbox[0],
            regions[idx].pixel_bbox[1],
        ),
    )
    regions = [regions[idx] for idx in order]
    masks = [masks[idx] for idx in order]
    for index, region in enumerate(regions, start=1):
        region.region_id = f"R{index:03d}"

    anomaly_mask = np.zeros((image_h, image_w), dtype=bool)
    for region, mask in zip(regions, masks):
        if region.grade_code != "ignored":
            anomaly_mask |= mask
    return regions, anomaly_mask, discarded
