from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np


SCHEMA_VERSION = "dental-morph-v1"
RESIDUAL_THRESHOLD = 0.18
LOW_CONFIDENCE_THRESHOLD = 0.45


def json_dumps(payload: Any, *, indent: int = 2) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        indent=indent,
        separators=(",", ": ") if indent else (",", ":"),
    ) + "\n"


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json_dumps(payload), encoding="utf-8", newline="\n")


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def sha256_json(payload: Any) -> str:
    return hashlib.sha256(json_dumps(payload, indent=None).encode("utf-8")).hexdigest()


def stable_float(value: float, digits: int = 8) -> float:
    rounded = round(float(value), digits)
    if abs(rounded) < 10 ** (-(digits - 1)):
        return 0.0
    return rounded


def stable_point(point: Sequence[float], digits: int = 4) -> list[float]:
    return [stable_float(point[0], digits), stable_float(point[1], digits)]


def stable_points(points: Iterable[Sequence[float]], digits: int = 4) -> list[list[float]]:
    return [stable_point(point, digits) for point in points]


def polygon_area(points: Sequence[Sequence[float]]) -> float:
    if len(points) < 3:
        return 0.0
    coordinates = np.asarray(points, dtype=float)
    x_values = coordinates[:, 0]
    y_values = coordinates[:, 1]
    cross_sum = np.dot(x_values, np.roll(y_values, -1)) - np.dot(y_values, np.roll(x_values, -1))
    return float(abs(cross_sum) / 2.0)


def point_in_polygon(point: Sequence[float], polygon: Sequence[Sequence[float]]) -> bool:
    x_value, y_value = float(point[0]), float(point[1])
    inside = False
    previous = polygon[-1]
    for current in polygon:
        x_current, y_current = float(current[0]), float(current[1])
        x_previous, y_previous = float(previous[0]), float(previous[1])
        if (y_current > y_value) != (y_previous > y_value):
            denominator = y_previous - y_current
            if denominator == 0 or x_value < (x_previous - x_current) * (y_value - y_current) / denominator + x_current:
                inside = not inside
        previous = current
    return inside


def polygon_mask(polygon: Sequence[Sequence[float]], width: int, height: int) -> np.ndarray:
    x_values = np.arange(width, dtype=float) + 0.5
    y_values = np.arange(height, dtype=float) + 0.5
    grid_x, grid_y = np.meshgrid(x_values, y_values)
    inside = np.zeros((height, width), dtype=bool)
    previous = polygon[-1]
    for current in polygon:
        x_current, y_current = float(current[0]), float(current[1])
        x_previous, y_previous = float(previous[0]), float(previous[1])
        cross = (grid_y > min(y_current, y_previous)) & (grid_y <= max(y_current, y_previous))
        denominator = y_previous - y_current
        if denominator != 0:
            x_intersection = (x_previous - x_current) * (grid_y - y_current) / denominator + x_current
            inside ^= cross & (grid_x < x_intersection)
        previous = current
    return inside


def rasterize_polygon(points: Sequence[Sequence[float]], width: int, height: int) -> np.ndarray:
    """Rasterize an integer-coordinate polygon without third-party CV libraries."""
    from PIL import Image, ImageDraw

    image = Image.new("L", (width, height), 0)
    coordinates = [(int(round(point[0])), int(round(point[1]))) for point in points]
    ImageDraw.Draw(image).polygon(coordinates, fill=255)
    return np.asarray(image, dtype=bool)


def invert_homography(matrix: np.ndarray) -> np.ndarray:
    return np.linalg.inv(np.asarray(matrix, dtype=float))


def transform_points(matrix: np.ndarray, points: np.ndarray) -> np.ndarray:
    points = np.asarray(points, dtype=float)
    ones = np.ones((len(points), 1), dtype=float)
    homogeneous = np.concatenate((points, ones), axis=1)
    mapped = homogeneous @ np.asarray(matrix, dtype=float).T
    denominator = mapped[:, 2:3]
    if np.any(np.abs(denominator) < 1e-12):
        raise ValueError("homography maps a point to infinity")
    return mapped[:, :2] / denominator


def map_pixels_to_canonical(
    image_width: int,
    image_height: int,
    inverse_homography: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x_values = np.arange(image_width, dtype=float) + 0.5
    y_values = np.arange(image_height, dtype=float) + 0.5
    grid_x, grid_y = np.meshgrid(x_values, y_values)
    ones = np.ones_like(grid_x)
    homogeneous = np.stack((grid_x, grid_y, ones), axis=-1)
    mapped = homogeneous @ np.asarray(inverse_homography, dtype=float).T
    denominator = mapped[..., 2]
    safe_denominator = np.where(np.abs(denominator) < 1e-12, 1.0, denominator)
    canonical_x = mapped[..., 0] / safe_denominator
    canonical_y = mapped[..., 1] / safe_denominator
    return canonical_x, canonical_y, denominator


def project_canonical_coverage(
    homography: np.ndarray,
    image_visible: np.ndarray,
    canonical_width: int,
    canonical_height: int,
) -> tuple[np.ndarray, dict[str, int]]:
    image_height, image_width = image_visible.shape
    canonical_x_values = np.arange(canonical_width, dtype=float) + 0.5
    canonical_y_values = np.arange(canonical_height, dtype=float) + 0.5
    grid_x, grid_y = np.meshgrid(canonical_x_values, canonical_y_values)
    ones = np.ones_like(grid_x)
    homogeneous = np.stack((grid_x, grid_y, ones), axis=-1)
    mapped = homogeneous @ np.asarray(homography, dtype=float).T
    denominator = mapped[..., 2]
    safe_denominator = np.where(np.abs(denominator) < 1e-12, 1.0, denominator)
    image_x = mapped[..., 0] / safe_denominator
    image_y = mapped[..., 1] / safe_denominator
    rounded_x = np.rint(image_x).astype(np.int32)
    rounded_y = np.rint(image_y).astype(np.int32)
    in_image = (
        (denominator > 1e-8)
        & (rounded_x >= 0)
        & (rounded_x < image_width)
        & (rounded_y >= 0)
        & (rounded_y < image_height)
    )
    coverage = np.zeros((canonical_height, canonical_width), dtype=bool)
    sampled_visible = np.zeros_like(coverage)
    sampled_visible[in_image] = image_visible[rounded_y[in_image], rounded_x[in_image]]
    coverage[in_image] = sampled_visible[in_image]
    return coverage, {
        "projected_cell_count": int(np.count_nonzero(in_image)),
        "covered_cell_count": int(np.count_nonzero(coverage)),
    }


def resample_polyline(points: Sequence[Sequence[float]], count: int, closed: bool = False) -> np.ndarray:
    array = np.asarray(points, dtype=float)
    if len(array) < 2:
        return np.repeat(array[:1], count, axis=0)
    if closed:
        array = np.vstack((array, array[0]))
    segment_vectors = np.diff(array, axis=0)
    lengths = np.sqrt(np.sum(segment_vectors**2, axis=1))
    cumulative = np.concatenate(([0.0], np.cumsum(lengths)))
    total = float(cumulative[-1])
    if total <= 1e-12:
        return np.repeat(array[:1], count, axis=0)
    if closed:
        targets = np.linspace(0.0, total, count, endpoint=False)
    else:
        targets = np.linspace(0.0, total, count, endpoint=True)
    sampled = np.zeros((count, 2), dtype=float)
    for axis in range(2):
        sampled[:, axis] = np.interp(targets, cumulative, array[:, axis])
    return sampled


def curvature_sequence(points: np.ndarray, closed: bool = False) -> np.ndarray:
    points = np.asarray(points, dtype=float)
    count = len(points)
    if count < 3:
        return np.zeros(count, dtype=float)
    curvature = np.zeros(count, dtype=float)
    for index in range(count):
        if closed:
            previous = points[(index - 1) % count]
            current = points[index]
            following = points[(index + 1) % count]
        else:
            previous = points[max(0, index - 1)]
            current = points[index]
            following = points[min(count - 1, index + 1)]
        vector_a = current - previous
        vector_b = following - current
        denominator = np.linalg.norm(vector_a) * np.linalg.norm(vector_b) * np.linalg.norm(following - previous)
        cross_value = float(vector_a[0] * vector_b[1] - vector_a[1] * vector_b[0])
        if denominator <= 1e-12:
            curvature[index] = 0.0
        else:
            curvature[index] = 2.0 * cross_value / denominator
    return curvature


def run_length_encode(mask: np.ndarray) -> list[list[int]]:
    runs: list[list[int]] = []
    binary = np.asarray(mask, dtype=bool)
    height, width = binary.shape
    for row_index in range(height):
        row = binary[row_index]
        if not np.any(row):
            continue
        padded = np.concatenate(([False], row, [False]))
        changes = np.flatnonzero(np.diff(padded.astype(np.int8)))
        starts = changes[0::2]
        ends = changes[1::2] - 1
        for start, end in zip(starts, ends, strict=True):
            runs.append([row_index, int(start), int(end)])
    return runs


def decode_run_length(runs: Sequence[Sequence[int]], shape: tuple[int, int]) -> np.ndarray:
    mask = np.zeros(shape, dtype=bool)
    for row_index, start, end in runs:
        mask[int(row_index), int(start) : int(end) + 1] = True
    return mask


def normalize_vector(vector: Sequence[float]) -> list[float]:
    array = np.asarray(vector, dtype=float)
    length = float(np.linalg.norm(array))
    if length <= 1e-12:
        return [0.0, 0.0]
    return [stable_float(value / length, 8) for value in array]


def fit_boundary_trend(points: Sequence[Sequence[float]]) -> dict[str, Any]:
    if len(points) < 2:
        return {"anchor": [0.0, 0.0], "direction": [0.0, 1.0], "span": 0.0, "point_count": len(points)}
    array = np.asarray(points, dtype=float)
    center = np.mean(array, axis=0)
    centered = array - center
    _, singular_values, right_vectors = np.linalg.svd(centered, full_matrices=False)
    direction = right_vectors[0]
    if direction[1] < 0:
        direction = -direction
    projections = centered @ direction
    span = float(projections.max() - projections.min()) if len(projections) else 0.0
    return {
        "anchor": stable_point(center),
        "direction": normalize_vector(direction),
        "span": stable_float(span),
        "point_count": int(len(points)),
    }


def mean_or_zero(values: Sequence[float]) -> float:
    return float(np.mean(values)) if values else 0.0


def safe_divide(numerator: float, denominator: float) -> float:
    return float(numerator) / float(denominator) if abs(denominator) > 1e-12 else 0.0


def exponential_weight(value: float, scale: float = 1.0) -> float:
    return math.exp(-max(0.0, float(value)) / max(1e-12, float(scale)))
