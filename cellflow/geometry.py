from __future__ import annotations

import heapq
from typing import Any

import numpy as np


def ellipse_mask(
    shape: tuple[int, int],
    center_x: float,
    center_y: float,
    radius_x: float,
    radius_y: float,
    angle: float = 0.0,
) -> np.ndarray:
    height, width = shape
    y, x = np.mgrid[0:height, 0:width].astype(np.float64)
    dx = x - center_x
    dy = y - center_y
    cosine = np.cos(angle)
    sine = np.sin(angle)
    local_x = dx * cosine + dy * sine
    local_y = -dx * sine + dy * cosine
    equation = (local_x / radius_x) ** 2 + (local_y / radius_y) ** 2
    return equation <= 1.0


def ellipse_profile(
    shape: tuple[int, int],
    center_x: float,
    center_y: float,
    radius_x: float,
    radius_y: float,
    angle: float = 0.0,
    exponent: float = 1.2,
) -> np.ndarray:
    height, width = shape
    y, x = np.mgrid[0:height, 0:width].astype(np.float64)
    dx = x - center_x
    dy = y - center_y
    cosine = np.cos(angle)
    sine = np.sin(angle)
    local_x = dx * cosine + dy * sine
    local_y = -dx * sine + dy * cosine
    equation = (local_x / radius_x) ** 2 + (local_y / radius_y) ** 2
    return np.exp(-exponent * equation)


def label_components(mask: np.ndarray) -> tuple[np.ndarray, int]:
    """Label 8-connected components with an iterative union-find pass."""
    mask = np.asarray(mask, dtype=bool)
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    parent = [0]

    def find(label: int) -> int:
        root = label
        while parent[root] != root:
            root = parent[root]
        while parent[label] != label:
            next_label = parent[label]
            parent[label] = root
            label = next_label
        return root

    def union(left: int, right: int) -> None:
        root_left = find(left)
        root_right = find(right)
        if root_left != root_right:
            if root_left < root_right:
                parent[root_right] = root_left
            else:
                parent[root_left] = root_right

    for y in range(height):
        row = mask[y]
        label_row = labels[y]
        previous_label_row = labels[y - 1] if y > 0 else None
        for x in range(width):
            if not row[x]:
                continue
            neighbors: list[int] = []
            if x > 0 and label_row[x - 1]:
                neighbors.append(int(label_row[x - 1]))
            if previous_label_row is not None:
                if previous_label_row[x]:
                    neighbors.append(int(previous_label_row[x]))
                if x > 0 and previous_label_row[x - 1]:
                    neighbors.append(int(previous_label_row[x - 1]))
                if x + 1 < width and previous_label_row[x + 1]:
                    neighbors.append(int(previous_label_row[x + 1]))
            if not neighbors:
                new_label = len(parent)
                parent.append(new_label)
                label_row[x] = new_label
            else:
                selected = min(neighbors)
                label_row[x] = selected
                for neighbor in neighbors:
                    union(selected, neighbor)

    roots: dict[int, int] = {}
    compact = np.zeros_like(labels)
    next_label = 1
    for y in range(height):
        for x in range(width):
            raw = int(labels[y, x])
            if raw == 0:
                continue
            root = find(raw)
            if root not in roots:
                roots[root] = next_label
                next_label += 1
            compact[y, x] = roots[root]
    return compact, next_label - 1


def chamfer_distance(mask: np.ndarray) -> np.ndarray:
    """Approximate Euclidean distance to background using 3/4 chamfer weights."""
    mask = np.asarray(mask, dtype=bool)
    height, width = mask.shape
    distance = np.zeros((height, width), dtype=np.float32)
    distance[mask] = 1.0e6
    diagonal = np.sqrt(2.0)

    for y in range(height):
        for x in range(width):
            if not mask[y, x]:
                continue
            value = float(distance[y, x])
            if x > 0:
                value = min(value, float(distance[y, x - 1]) + 1.0)
            if y > 0:
                value = min(value, float(distance[y - 1, x]) + 1.0)
                if x > 0:
                    value = min(value, float(distance[y - 1, x - 1]) + diagonal)
                if x + 1 < width:
                    value = min(value, float(distance[y - 1, x + 1]) + diagonal)
            distance[y, x] = value

    for y in range(height - 1, -1, -1):
        for x in range(width - 1, -1, -1):
            if not mask[y, x]:
                continue
            value = float(distance[y, x])
            if x + 1 < width:
                value = min(value, float(distance[y, x + 1]) + 1.0)
            if y + 1 < height:
                value = min(value, float(distance[y + 1, x]) + 1.0)
                if x + 1 < width:
                    value = min(value, float(distance[y + 1, x + 1]) + diagonal)
                if x > 0:
                    value = min(value, float(distance[y + 1, x - 1]) + diagonal)
            distance[y, x] = value

    distance[~mask] = 0.0
    return distance


def _seed_clusters(
    component_mask: np.ndarray, distance: np.ndarray, config: object
) -> list[np.ndarray]:
    peak_height = float(distance[component_mask].max())
    threshold = max(
        float(getattr(config, "watershed_min_peak_distance", 3.0)),
        float(getattr(config, "watershed_peak_ratio", 0.66)) * peak_height,
    )
    height, width = component_mask.shape
    candidate_mask = component_mask & (distance >= threshold)
    if not np.any(candidate_mask):
        candidate_mask = component_mask & (distance >= max(1.5, peak_height * 0.8))

    neighborhood_max = distance.copy()
    for delta_y, delta_x in (
        (-1, -1), (-1, 0), (-1, 1),
        (0, -1),           (0, 1),
        (1, -1),  (1, 0),  (1, 1),
    ):
        shifted = np.full_like(distance, -np.inf)
        source_y0 = max(0, delta_y)
        source_y1 = min(height, height + delta_y)
        source_x0 = max(0, delta_x)
        source_x1 = min(width, width + delta_x)
        target_y0 = max(0, -delta_y)
        target_y1 = min(height, height - delta_y)
        target_x0 = max(0, -delta_x)
        target_x1 = min(width, width - delta_x)
        shifted[target_y0:target_y1, target_x0:target_x1] = distance[
            source_y0:source_y1, source_x0:source_x1
        ]
        neighborhood_max = np.maximum(neighborhood_max, shifted)

    peak_mask = candidate_mask & (distance >= neighborhood_max - 1.0e-6)
    peak_coordinates = sorted(
        np.argwhere(peak_mask),
        key=lambda coordinate: -float(distance[int(coordinate[0]), int(coordinate[1])]),
    )
    min_separation = float(getattr(config, "watershed_peak_min_separation", 8.0))
    selected_peaks: list[tuple[int, int, float]] = []
    for y, x in peak_coordinates:
        y = int(y)
        x = int(x)
        if all(
            (y - previous_y) ** 2 + (x - previous_x) ** 2 >= min_separation**2
            for previous_y, previous_x, _ in selected_peaks
        ):
            selected_peaks.append((y, x, float(distance[y, x])))
        if len(selected_peaks) >= 6:
            break

    if not selected_peaks:
        y, x = np.unravel_index(int(np.argmax(distance)), distance.shape)
        selected_peaks = [(int(y), int(x), float(distance[y, x]))]

    y_grid, x_grid = np.ogrid[0:height, 0:width]
    clusters: list[np.ndarray] = []
    for peak_y, peak_x, _ in selected_peaks:
        seed_disk = (y_grid - peak_y) ** 2 + (x_grid - peak_x) ** 2 <= 2.6**2
        cluster = component_mask & seed_disk
        if not np.any(cluster):
            cluster = np.zeros_like(component_mask)
            cluster[peak_y, peak_x] = True
        clusters.append(cluster)
    return clusters


def marker_watershed(
    component_mask: np.ndarray,
    distance: np.ndarray,
    config: object,
) -> tuple[np.ndarray, int]:
    """Split one foreground component with distance-peak markers and flood basins."""
    height, width = component_mask.shape
    seed_clusters = _seed_clusters(component_mask, distance, config)
    if len(seed_clusters) == 1:
        return component_mask.astype(np.int32, copy=False), len(seed_clusters)

    labels = np.zeros((height, width), dtype=np.int32)
    heap: list[tuple[float, int, int, int]] = []
    for seed_id, cluster in enumerate(seed_clusters, start=1):
        seed_pixels = np.argwhere(cluster & component_mask)
        for y, x in seed_pixels:
            labels[y, x] = seed_id
            heapq.heappush(heap, (float(-distance[y, x]), int(y), int(x), seed_id))

    neighbors = ((-1, 0), (1, 0), (0, -1), (0, 1))
    while heap:
        _, y, x, seed_id = heapq.heappop(heap)
        if labels[y, x] != seed_id:
            continue
        for dy, dx in neighbors:
            ny = y + dy
            nx = x + dx
            if not (0 <= ny < height and 0 <= nx < width):
                continue
            if not component_mask[ny, nx] or labels[ny, nx] != 0:
                continue
            labels[ny, nx] = seed_id
            heapq.heappush(
                heap, (float(-distance[ny, nx]), int(ny), int(nx), seed_id)
            )

    # Defensive fallback: every foreground pixel should have been flooded.
    unassigned = component_mask & (labels == 0)
    if np.any(unassigned):
        seed_centers = []
        for seed_id in range(1, len(seed_clusters) + 1):
            seed_y, seed_x = np.where(labels == seed_id)
            if seed_y.size:
                seed_centers.append((seed_id, float(seed_y.mean()), float(seed_x.mean())))
        ys, xs = np.where(unassigned)
        for y, x in zip(ys, xs):
            if not seed_centers:
                labels[y, x] = 1
                continue
            seed_id, _, _ = min(
                seed_centers,
                key=lambda item: (y - item[1]) ** 2 + (x - item[2]) ** 2,
            )
            labels[y, x] = seed_id
    return labels, len(seed_clusters)


def mask_iou(left: np.ndarray, right: np.ndarray) -> float:
    left = np.asarray(left, dtype=bool)
    right = np.asarray(right, dtype=bool)
    if left.shape != right.shape:
        raise ValueError("masks must have the same shape")
    intersection = int(np.logical_and(left, right).sum())
    union = int(np.logical_or(left, right).sum())
    return float(intersection / union) if union else 0.0


def overlap_area(left: np.ndarray, right: np.ndarray) -> int:
    return int(np.logical_and(np.asarray(left, dtype=bool), np.asarray(right, dtype=bool)).sum())


def rle_encode(mask: np.ndarray) -> dict[str, Any]:
    """Row-major run-length encoding suitable for JSON/SQLite evidence."""
    flat = np.asarray(mask, dtype=bool).reshape(-1)
    counts: list[int] = []
    if flat.size == 0:
        return {"shape": list(mask.shape), "counts": []}
    current = bool(flat[0])
    length = 1
    for value in flat[1:]:
        value = bool(value)
        if value == current:
            length += 1
        else:
            counts.append(length)
            current = value
            length = 1
    counts.append(length)
    return {"shape": list(mask.shape), "counts": counts, "start_value": bool(flat[0])}


def rle_decode(encoded: dict[str, Any]) -> np.ndarray:
    shape = tuple(encoded["shape"])
    counts = encoded["counts"]
    start_value = bool(encoded.get("start_value", True))
    values: list[bool] = []
    current = start_value
    for count in counts:
        values.extend([current] * int(count))
        current = not current
    return np.asarray(values, dtype=bool).reshape(shape)
