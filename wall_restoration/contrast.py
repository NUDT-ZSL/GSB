from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .color import rgb_to_lab
from .errors import ParameterError
from .sample import CLASS_NAMES


@dataclass(frozen=True)
class ContrastResult:
    before_map: np.ndarray
    after_map: np.ndarray
    gain_map: np.ndarray
    low_contrast_mask: np.ndarray
    low_contrast_points: list[dict[str, float | int]]
    low_contrast_regions: list[dict[str, object]]
    identifiability_index: float
    contrast_before_mean: float
    contrast_after_mean: float
    contrast_gain_mean: float
    per_class: dict[str, dict[str, float | int]]
    window: int
    threshold: float


def local_contrast_map(lightness: np.ndarray, window: int = 5) -> np.ndarray:
    if window < 3 or window % 2 == 0:
        raise ParameterError("Contrast window must be an odd integer >= 3.", parameter="window")
    values = np.asarray(lightness, dtype=np.float64)
    if values.ndim != 2:
        raise ValueError("Lightness must be a two-dimensional array.")
    radius = window // 2
    padded = np.pad(values, radius, mode="edge")
    height, width = values.shape
    local_max = np.full_like(values, -np.inf)
    local_min = np.full_like(values, np.inf)
    for delta_y in range(-radius, radius + 1):
        for delta_x in range(-radius, radius + 1):
            view = padded[
                radius + delta_y : radius + delta_y + height,
                radius + delta_x : radius + delta_x + width,
            ]
            local_max = np.maximum(local_max, view)
            local_min = np.minimum(local_min, view)
    return local_max - local_min


def local_contrast_at_points(
    lightness: np.ndarray,
    coordinates: np.ndarray,
    window: int = 5,
) -> np.ndarray:
    if window < 3 or window % 2 == 0:
        raise ParameterError("Contrast window must be an odd integer >= 3.", parameter="window")
    values = np.asarray(lightness, dtype=np.float64)
    points = np.asarray(coordinates, dtype=np.int64)
    if points.ndim != 2 or points.shape[1] != 2:
        raise ValueError("coordinates must contain [row, column] pairs.")
    if values.ndim != 2:
        raise ValueError("Lightness must be a two-dimensional array.")
    if points.size == 0:
        return np.zeros(0, dtype=np.float64)
    radius = window // 2
    padded = np.pad(values, radius, mode="edge")
    rows = points[:, 0] + radius
    cols = points[:, 1] + radius
    local_max = np.full(points.shape[0], -np.inf, dtype=np.float64)
    local_min = np.full(points.shape[0], np.inf, dtype=np.float64)
    for delta_y in range(-radius, radius + 1):
        for delta_x in range(-radius, radius + 1):
            sample = padded[rows + delta_y, cols + delta_x]
            local_max = np.maximum(local_max, sample)
            local_min = np.minimum(local_min, sample)
    return local_max - local_min


def _connected_components(mask: np.ndarray) -> list[tuple[list[tuple[int, int]], tuple[int, int, int, int]]]:
    height, width = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    components: list[tuple[list[tuple[int, int]], tuple[int, int, int, int]]] = []
    for start_row, start_col in np.argwhere(mask):
        row = int(start_row)
        col = int(start_col)
        if visited[row, col]:
            continue
        stack = [(row, col)]
        visited[row, col] = True
        points: list[tuple[int, int]] = []
        while stack:
            current_row, current_col = stack.pop()
            points.append((current_row, current_col))
            for delta_row in (-1, 0, 1):
                for delta_col in (-1, 0, 1):
                    if delta_row == 0 and delta_col == 0:
                        continue
                    neighbor_row = current_row + delta_row
                    neighbor_col = current_col + delta_col
                    if (
                        0 <= neighbor_row < height
                        and 0 <= neighbor_col < width
                        and mask[neighbor_row, neighbor_col]
                        and not visited[neighbor_row, neighbor_col]
                    ):
                        visited[neighbor_row, neighbor_col] = True
                        stack.append((neighbor_row, neighbor_col))
        rows = [point[0] for point in points]
        cols = [point[1] for point in points]
        bbox = (min(cols), min(rows), max(cols), max(rows))
        components.append((points, bbox))
    components.sort(key=lambda item: (-len(item[0]), item[1]))
    return components


def _class_name_for_points(points: list[tuple[int, int]], mask: np.ndarray) -> str:
    classes = np.array([mask[row, col] for row, col in points], dtype=np.int64)
    dominant = int(np.bincount(classes, minlength=4).argmax())
    return CLASS_NAMES[dominant]


def summarize_contrast_maps(
    before: np.ndarray,
    after: np.ndarray,
    damage_mask: np.ndarray,
    *,
    window: int,
    low_contrast_threshold: float,
) -> ContrastResult:
    before_map = np.asarray(before, dtype=np.float64)
    after_map = np.asarray(after, dtype=np.float64)
    mask = np.asarray(damage_mask, dtype=np.uint8)
    if before_map.shape != after_map.shape or mask.shape != before_map.shape:
        raise ValueError("Contrast maps and damage mask must have matching dimensions.")
    if window < 3 or window % 2 == 0:
        raise ParameterError("Contrast window must be an odd integer >= 3.", parameter="window")
    if not 0.0 <= low_contrast_threshold <= 100.0:
        raise ParameterError(
            "Low-contrast threshold must be in [0, 100].",
            parameter="low_contrast_threshold",
        )
    gain = after_map - before_map
    damage = mask > 0
    low_contrast = damage & (after_map < low_contrast_threshold)

    before_values = before_map[damage]
    after_values = after_map[damage]
    gain_values = gain[damage]
    contrast_before_mean = float(np.mean(before_values)) if before_values.size else 0.0
    contrast_after_mean = float(np.mean(after_values)) if after_values.size else 0.0
    contrast_gain_mean = float(np.mean(gain_values)) if gain_values.size else 0.0
    identifiability_index = contrast_after_mean / 100.0

    low_points: list[dict[str, float | int]] = []
    for row, col in np.argwhere(low_contrast):
        row_i = int(row)
        col_i = int(col)
        low_points.append(
            {
                "x": col_i,
                "y": row_i,
                "class": int(mask[row_i, col_i]),
                "class_name": CLASS_NAMES[int(mask[row_i, col_i])],
                "contrast_before": round(float(before_map[row_i, col_i]), 6),
                "contrast_after": round(float(after_map[row_i, col_i]), 6),
            }
        )

    low_regions: list[dict[str, object]] = []
    for component_index, (points, bbox) in enumerate(_connected_components(low_contrast)):
        region_values = np.array(
            [after_map[row, col] for row, col in points],
            dtype=np.float64,
        )
        low_regions.append(
            {
                "region_id": component_index,
                "pixel_count": len(points),
                "bbox_x0": bbox[0],
                "bbox_y0": bbox[1],
                "bbox_x1": bbox[2],
                "bbox_y1": bbox[3],
                "dominant_class": _class_name_for_points(points, mask),
                "mean_contrast_after": round(float(np.mean(region_values)), 6),
                "coordinates": [[col, row] for row, col in points],
            }
        )

    per_class: dict[str, dict[str, float | int]] = {}
    for class_id in range(1, 4):
        class_damage = mask == class_id
        per_class[CLASS_NAMES[class_id]] = {
            "pixel_count": int(np.count_nonzero(class_damage)),
            "contrast_before_mean": round(
                float(np.mean(before_map[class_damage])) if class_damage.any() else 0.0,
                6,
            ),
            "contrast_after_mean": round(
                float(np.mean(after_map[class_damage])) if class_damage.any() else 0.0,
                6,
            ),
            "contrast_gain_mean": round(
                float(np.mean(gain[class_damage])) if class_damage.any() else 0.0,
                6,
            ),
            "low_contrast_count": int(np.count_nonzero(low_contrast & class_damage)),
        }

    return ContrastResult(
        before_map=before_map,
        after_map=after_map,
        gain_map=gain,
        low_contrast_mask=low_contrast,
        low_contrast_points=low_points,
        low_contrast_regions=low_regions,
        identifiability_index=identifiability_index,
        contrast_before_mean=contrast_before_mean,
        contrast_after_mean=contrast_after_mean,
        contrast_gain_mean=contrast_gain_mean,
        per_class=per_class,
        window=window,
        threshold=low_contrast_threshold,
    )


def measure_damage_contrast(
    enhanced_rgb: np.ndarray,
    quantized_rgb: np.ndarray,
    damage_mask: np.ndarray,
    *,
    window: int = 5,
    low_contrast_threshold: float = 8.0,
) -> ContrastResult:
    before_image = np.asarray(enhanced_rgb, dtype=np.uint8)
    after_image = np.asarray(quantized_rgb, dtype=np.uint8)
    mask = np.asarray(damage_mask, dtype=np.uint8)
    if before_image.shape != after_image.shape:
        raise ValueError("enhanced_rgb and quantized_rgb dimensions must match.")
    if mask.shape != before_image.shape[:2]:
        raise ValueError("damage_mask must align with images.")
    if window < 3 or window % 2 == 0:
        raise ParameterError("Contrast window must be an odd integer >= 3.", parameter="window")
    if not 0.0 <= low_contrast_threshold <= 100.0:
        raise ParameterError(
            "Low-contrast threshold must be in [0, 100].",
            parameter="low_contrast_threshold",
        )

    before = local_contrast_map(rgb_to_lab(before_image)[..., 0], window)
    after = local_contrast_map(rgb_to_lab(after_image)[..., 0], window)
    return summarize_contrast_maps(
        before,
        after,
        mask,
        window=window,
        low_contrast_threshold=low_contrast_threshold,
    )
