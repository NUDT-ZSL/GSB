"""Shared deterministic I/O and geometry helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def digest_json(value: Any) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def write_json(path: str | Path, value: Any, *, canonical: bool = False) -> None:
    if canonical:
        payload = canonical_json_bytes(value)
    else:
        payload = (
            json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
        ).encode("utf-8")
    atomic_write_bytes(path, payload)


def write_text(path: str | Path, text: str) -> None:
    if not text.endswith("\n"):
        text += "\n"
    atomic_write_bytes(path, text.encode("utf-8"))


def resolve_path(root: str | Path, value: str | Path) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return Path(root) / path


def roubnd(value: float, digits: int = 3) -> float:
    result = round(float(value), digits)
    return 0.0 if result == -0.0 else result


def rounded_points(points: Iterable[Sequence[float]], digits: int = 3) -> list[list[float]]:
    return [[roubnd(point[0], digits), roubnd(point[1], digits)] for point in points]


def polygon_area(points: Sequence[Sequence[float]]) -> float:
    if len(points) < 3:
        return 0.0
    area = 0.0
    for index, point in enumerate(points):
        nxt = points[(index + 1) % len(points)]
        area += float(point[0]) * float(nxt[1]) - float(nxt[0]) * float(point[1])
    return abs(area) * 0.5


def euclidean(a: Sequence[float], b: Sequence[float]) -> float:
    return math.hypot(float(b[0]) - float(a[0]), float(b[1]) - float(a[1]))


def polyline_length(points: Sequence[Sequence[float]]) -> float:
    return sum(euclidean(points[index], points[index + 1]) for index in range(len(points) - 1))


def resample_polyline(
    points: Sequence[Sequence[float]],
    count: int | None = None,
    spacing: float | None = None,
) -> tuple[list[list[float]], list[float]]:
    """Resample a polyline and return points plus normalized arc parameters."""
    source = [[float(point[0]), float(point[1])] for point in points]
    if not source:
        return [], []
    if len(source) == 1:
        return source[:], [0.0]
    cumulative = [0.0]
    for index in range(1, len(source)):
        cumulative.append(cumulative[-1] + euclidean(source[index - 1], source[index]))
    total = cumulative[-1]
    if total <= 0.0:
        return [source[0]] * (count or 1), [0.0] * (count or 1)
    if count is None:
        if spacing is None:
            raise ValueError("count or spacing is required")
        count = max(2, int(math.ceil(total / spacing)) + 1)
    count = max(2, int(count))
    targets = [total * index / (count - 1) for index in range(count)]
    output: list[list[float]] = []
    cursor = 0
    for target in targets:
        while cursor < len(cumulative) - 2 and cumulative[cursor + 1] < target:
            cursor += 1
        segment = cumulative[cursor + 1] - cumulative[cursor]
        if segment <= 0.0:
            fraction = 0.0
        else:
            fraction = (target - cumulative[cursor]) / segment
        fraction = min(1.0, max(0.0, fraction))
        point = [
            source[cursor][0] + (source[cursor + 1][0] - source[cursor][0]) * fraction,
            source[cursor][1] + (source[cursor + 1][1] - source[cursor][1]) * fraction,
        ]
        output.append(point)
    params = [index / (count - 1) for index in range(count)]
    return output, params


def cubic_bezier_point(control: Sequence[Sequence[float]], t: float) -> np.ndarray:
    u = 1.0 - t
    p0, p1, p2, p3 = (np.asarray(point, dtype=float) for point in control)
    return (
        (u**3) * p0
        + (3.0 * u**2 * t) * p1
        + (3.0 * u * t**2) * p2
        + (t**3) * p3
    )


def cubic_bezier_tangent(control: Sequence[Sequence[float]], t: float) -> np.ndarray:
    u = 1.0 - t
    p0, p1, p2, p3 = (np.asarray(point, dtype=float) for point in control)
    derivative = (
        (3.0 * u**2) * (p1 - p0)
        + (6.0 * u * t) * (p2 - p1)
        + (3.0 * t**2) * (p3 - p2)
    )
    norm = float(np.linalg.norm(derivative))
    if norm <= 1e-12:
        return np.array([0.0, 1.0])
    return derivative / norm


def quadratic_bezier_points(
    p0: Sequence[float],
    p1: Sequence[float],
    p2: Sequence[float],
    samples: int,
) -> list[list[float]]:
    output: list[list[float]] = []
    for index in range(samples):
        t = index / (samples - 1)
        u = 1.0 - t
        output.append(
            [
                u * u * float(p0[0])
                + 2.0 * u * t * float(p1[0])
                + t * t * float(p2[0]),
                u * u * float(p0[1])
                + 2.0 * u * t * float(p1[1])
                + t * t * float(p2[1]),
            ]
        )
    return output


def rotate_vector(vector: Sequence[float], degrees: float) -> np.ndarray:
    radians = math.radians(degrees)
    cos_value = math.cos(radians)
    sin_value = math.sin(radians)
    x, y = float(vector[0]), float(vector[1])
    return np.array(
        [x * cos_value - y * sin_value, x * sin_value + y * cos_value],
        dtype=float,
    )


def unit_vector(vector: Sequence[float]) -> np.ndarray:
    value = np.asarray(vector, dtype=float)
    norm = float(np.linalg.norm(value))
    if norm <= 1e-12:
        return np.array([0.0, 1.0])
    return value / norm


def vector_angle_deg(vector: Sequence[float]) -> float:
    return math.degrees(math.atan2(float(vector[1]), float(vector[0])))


def direction_from_angle(degrees: float) -> np.ndarray:
    radians = math.radians(degrees)
    return np.array([math.cos(radians), math.sin(radians)], dtype=float)


def acute_angle_between_deg(a: Sequence[float], b: Sequence[float]) -> float:
    ua = unit_vector(a)
    ub = unit_vector(b)
    cosine = float(np.clip(abs(np.dot(ua, ub)), 0.0, 1.0))
    return math.degrees(math.acos(cosine))


def interval_distance(value: float, interval: Sequence[float]) -> float:
    low, high = float(interval[0]), float(interval[1])
    if value < low:
        return low - value
    if value > high:
        return value - high
    return 0.0


def interval_contains(value: float, interval: Sequence[float], epsilon: float = 1e-9) -> bool:
    return float(interval[0]) - epsilon <= value <= float(interval[1]) + epsilon


def safe_name(value: str) -> str:
    return "".join(char if char.isalnum() or char in "-_." else "_" for char in value)


class DeterministicIdGenerator:
    """Small stable sequence generator used for IDs and test fixtures."""

    def __init__(self, seed: int) -> None:
        self.random = np.random.default_rng(seed)

    def integers(self, low: int, high: int, size: int) -> list[int]:
        return [int(value) for value in self.random.integers(low, high, size=size)]


def list_files(root: str | Path) -> list[Path]:
    return sorted(path for path in Path(root).rglob("*") if path.is_file())

