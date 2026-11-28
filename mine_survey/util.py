"""Small deterministic serialization and numeric helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def clean_value(value: Any, ndigits: int = 8) -> Any:
    """Convert numpy/Shapely values to stable JSON-compatible values."""
    if isinstance(value, dict):
        return {str(key): clean_value(item, ndigits) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_value(item, ndigits) for item in value]
    if isinstance(value, np.ndarray):
        return clean_value(value.tolist(), ndigits)
    if isinstance(value, (np.floating, float)):
        number = float(value)
        if not math.isfinite(number):
            return None
        rounded = round(number, ndigits)
        return 0.0 if rounded == 0 else rounded
    if isinstance(value, (np.integer, int)) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    return value


def canonical_json(value: Any, *, ndigits: int = 8) -> str:
    return json.dumps(
        clean_value(value, ndigits),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_json(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: str | os.PathLike[str], value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(
        clean_value(value),
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    target.write_text(text + "\n", encoding="utf-8")


def write_text(path: str | os.PathLike[str], text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8", newline="\n")


def as_float(value: Any, path: str) -> float:
    from .errors import ValidationError, E_SCHEMA

    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValidationError(E_SCHEMA, "expected a finite number", path)
    number = float(value)
    if not math.isfinite(number):
        raise ValidationError(E_SCHEMA, "expected a finite number", path)
    return number


def rotate(vector: np.ndarray, angle: float) -> np.ndarray:
    cosine = math.cos(angle)
    sine = math.sin(angle)
    return np.array(
        [cosine * vector[0] - sine * vector[1], sine * vector[0] + cosine * vector[1]],
        dtype=float,
    )


def unit(vector: np.ndarray, fallback: Iterable[float] = (1.0, 0.0)) -> np.ndarray:
    norm = float(np.linalg.norm(vector))
    if norm <= 1e-12:
        fallback_array = np.asarray(list(fallback), dtype=float)
        fallback_norm = float(np.linalg.norm(fallback_array))
        if fallback_norm <= 1e-12:
            return np.array([1.0, 0.0], dtype=float)
        return fallback_array / fallback_norm
    return np.asarray(vector, dtype=float) / norm


def angle_deg(vector: np.ndarray) -> float:
    return math.degrees(math.atan2(float(vector[1]), float(vector[0]))) % 360.0


def angle_difference_deg(first: float, second: float) -> float:
    return abs((first - second + 180.0) % 360.0 - 180.0)


def axial_angle_difference_deg(first: float, second: float) -> float:
    """Difference for unoriented axes/planes with a 180 degree period."""
    return abs((first - second + 90.0) % 180.0 - 90.0)


def polygon_area(points: np.ndarray) -> float:
    if len(points) < 3:
        return 0.0
    x = points[:, 0]
    y = points[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def polygon_centroid(points: np.ndarray) -> np.ndarray:
    if len(points) < 3:
        return np.mean(points, axis=0)
    x = points[:, 0]
    y = points[:, 1]
    x_next = np.roll(x, -1)
    y_next = np.roll(y, -1)
    cross = x * y_next - x_next * y
    area2 = float(np.sum(cross))
    if abs(area2) <= 1e-12:
        return np.mean(points, axis=0)
    cx = float(np.sum((x + x_next) * cross)) / (3.0 * area2)
    cy = float(np.sum((y + y_next) * cross)) / (3.0 * area2)
    return np.array([cx, cy], dtype=float)


def principal_axis(points: np.ndarray) -> tuple[np.ndarray, float]:
    centered = points - np.mean(points, axis=0)
    covariance = centered.T @ centered / max(len(points), 1)
    values, vectors = np.linalg.eigh(covariance)
    major = unit(vectors[:, int(np.argmax(values))])
    return major, float(np.max(values))


def clamp(value: float, minimum: float, maximum: float) -> float:
    return max(minimum, min(maximum, value))
