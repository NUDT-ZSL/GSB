from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_of(value: Any) -> str:
    return hashlib.sha256(stable_json(value).encode("utf-8")).hexdigest()


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temporary.replace(path)


def normalize(vector: Iterable[float]) -> np.ndarray:
    array = np.asarray(list(vector), dtype=float)
    norm = float(np.linalg.norm(array))
    if norm < 1e-12:
        return np.zeros_like(array)
    return array / norm


def cosine_similarity(left: Iterable[float], right: Iterable[float]) -> float:
    a = normalize(left)
    b = normalize(right)
    if a.size == 0 or a.size != b.size:
        return 0.0
    return float(np.clip(np.dot(a, b), -1.0, 1.0))


def cosine_distance(left: Iterable[float], right: Iterable[float]) -> float:
    return float(np.clip(1.0 - cosine_similarity(left, right), 0.0, 2.0))


def bbox_center(bbox: list[float]) -> np.ndarray:
    x, y, width, height = bbox
    return np.asarray([x + width / 2.0, y + height / 2.0], dtype=float)


def bbox_area(bbox: list[float]) -> float:
    return max(0.0, float(bbox[2])) * max(0.0, float(bbox[3]))


def scene_diagonal(width: float, height: float) -> float:
    return max(1.0, math.hypot(float(width), float(height)))


def mean_feature(features: Iterable[Iterable[float]]) -> list[float]:
    values = [normalize(feature) for feature in features]
    if not values:
        return []
    return normalize(np.mean(np.stack(values), axis=0)).tolist()


def linear_sum_assignment(cost: np.ndarray) -> list[tuple[int, int]]:
    """Return a minimum-cost full assignment for a rectangular matrix.

    A compact Hungarian implementation adapted for NumPy and no SciPy
    dependency. Rows are padded logically when there are more columns.
    """

    matrix = np.asarray(cost, dtype=float)
    if matrix.ndim != 2:
        raise ValueError("cost matrix must be two-dimensional")
    rows, columns = matrix.shape
    if rows == 0 or columns == 0:
        return []
    transposed = rows > columns
    if transposed:
        matrix = matrix.T
        rows, columns = matrix.shape

    infinity = float(np.max(np.abs(matrix))) * 4.0 + 1.0
    u = np.zeros(rows + 1, dtype=float)
    v = np.zeros(columns + 1, dtype=float)
    p = np.zeros(columns + 1, dtype=int)
    way = np.zeros(columns + 1, dtype=int)

    for row in range(1, rows + 1):
        p[0] = row
        column0 = 0
        min_values = np.full(columns + 1, infinity, dtype=float)
        used = np.zeros(columns + 1, dtype=bool)
        while True:
            used[column0] = True
            row0 = p[column0]
            delta = infinity
            column1 = 0
            for column in range(1, columns + 1):
                if used[column]:
                    continue
                current = matrix[row0 - 1, column - 1] - u[row0] - v[column]
                if current < min_values[column]:
                    min_values[column] = current
                    way[column] = column0
                if min_values[column] < delta:
                    delta = min_values[column]
                    column1 = column
            if not math.isfinite(delta):
                break
            for column in range(columns + 1):
                if used[column]:
                    u[p[column]] += delta
                    v[column] -= delta
                else:
                    min_values[column] -= delta
            column0 = column1
            if p[column0] == 0:
                break
        while True:
            column1 = way[column0]
            p[column0] = p[column1]
            column0 = column1
            if column0 == 0:
                break

    result: list[tuple[int, int]] = []
    for column in range(1, columns + 1):
        if p[column] == 0:
            continue
        row = p[column] - 1
        col = column - 1
        result.append((col, row) if transposed else (row, col))
    return sorted(result)


def clamp01(value: float) -> float:
    return float(np.clip(value, 0.0, 1.0))


def confidence_band(value: float, threshold: float) -> str:
    if value >= threshold + 0.12:
        return "high"
    if value >= threshold:
        return "medium"
    return "low"

