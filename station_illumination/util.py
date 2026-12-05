from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np


EPS = 1.0e-12


def vec3(value: Any) -> np.ndarray:
    return np.asarray(value, dtype=np.float64)


def normalize(value: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(value))
    if norm <= EPS:
        return np.zeros_like(value, dtype=np.float64)
    return np.asarray(value, dtype=np.float64) / norm


def round_float(value: Any, digits: int = 12) -> float:
    rounded = float(np.round(float(value), digits))
    if abs(rounded) < 5.0e-13:
        return 0.0
    return rounded


def round_vec(value: Any, digits: int = 12) -> list[float]:
    return [round_float(component, digits) for component in np.asarray(value).reshape(-1)]


def round_matrix(value: Any, digits: int = 12) -> list[list[float]]:
    array = np.asarray(value, dtype=np.float64)
    return [[round_float(item, digits) for item in row] for row in array]


def canonical_json_bytes(value: Any) -> bytes:
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return (text + "\n").encode("utf-8")


def write_json(path: Path, value: Any) -> str:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = canonical_json_bytes(value)
    path.write_bytes(data)
    return hashlib.sha256(data).hexdigest()


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def json_safe(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(item) for item in value]
    if isinstance(value, np.ndarray):
        return [json_safe(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return json_safe(value.item())
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return round_float(value)
    return value


def stable_unit_float(*parts: Any) -> float:
    payload = "|".join(str(part) for part in parts).encode("utf-8")
    digest = hashlib.sha256(payload).digest()
    return int.from_bytes(digest[:8], "big") / float(1 << 64)


def radical_inverse_base2(indices: np.ndarray) -> np.ndarray:
    values = np.asarray(indices, dtype=np.uint64).copy()
    result = np.zeros(values.shape, dtype=np.float64)
    factor = 0.5
    while np.any(values):
        result += factor * (values & np.uint64(1))
        values >>= np.uint64(1)
        factor *= 0.5
    return result


def hammersley_2d(count: int, shift: tuple[float, float] = (0.5, 0.5)) -> np.ndarray:
    if count <= 0:
        return np.zeros((0, 2), dtype=np.float64)
    indices = np.arange(count, dtype=np.uint64)
    u = (indices.astype(np.float64) + 0.5) / float(count)
    v = radical_inverse_base2(indices)
    u = np.mod(u + float(shift[0]), 1.0)
    v = np.mod(v + float(shift[1]), 1.0)
    return np.column_stack((u, v))


def plane_basis(normal: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    n = normalize(normal)
    reference = np.array([0.0, 0.0, 1.0])
    if abs(float(np.dot(n, reference))) > 0.9:
        reference = np.array([1.0, 0.0, 0.0])
    axis_u = normalize(np.cross(n, reference))
    axis_v = normalize(np.cross(n, axis_u))
    return axis_u, axis_v


def percentile_summary(values: np.ndarray) -> dict[str, float | int]:
    cleaned = np.asarray(values, dtype=np.float64)
    cleaned = cleaned[np.isfinite(cleaned)]
    if cleaned.size == 0:
        return {
            "count": 0,
            "min": 0.0,
            "mean": 0.0,
            "p50": 0.0,
            "p90": 0.0,
            "p95": 0.0,
            "max": 0.0,
        }
    return {
        "count": int(cleaned.size),
        "min": round_float(np.min(cleaned)),
        "mean": round_float(np.mean(cleaned)),
        "p50": round_float(np.percentile(cleaned, 50.0)),
        "p90": round_float(np.percentile(cleaned, 90.0)),
        "p95": round_float(np.percentile(cleaned, 95.0)),
        "max": round_float(np.max(cleaned)),
    }
