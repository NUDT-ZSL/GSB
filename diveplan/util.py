"""Small deterministic helpers shared by the planner modules."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

import numpy as np


FLOAT_TOL = 1e-9
ROUND_DIGITS = 6


def round_value(value: Any) -> Any:
    """Round floats for stable JSON output without changing domain behaviour."""
    if isinstance(value, bool):
        return value
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if not math.isfinite(number):
            return None
        return round(number, ROUND_DIGITS)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, dict):
        return {str(k): round_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [round_value(v) for v in value]
    if isinstance(value, np.ndarray):
        return [round_value(v) for v in value.tolist()]
    return value


def canonical_dumps(value: Any) -> str:
    return json.dumps(round_value(value), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        round_value(value),
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
    )
    path.write_text(payload + "\n", encoding="utf-8")


def read_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def deep_copy(value: Any) -> Any:
    return json.loads(json.dumps(value))


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float, np.integer, np.floating)) and not isinstance(
        value, bool
    )


def as_float(value: Any) -> float:
    return float(value)


def normalize_heading(degrees: float) -> float:
    return float(degrees) % 360.0


def horizontal_angle_deg(
    heading_deg: float,
    dx: float,
    dy: float,
) -> tuple[float, float]:
    """Return bearing and unsigned angle between heading and target bearing."""
    horizontal = math.hypot(dx, dy)
    if horizontal <= 1e-12:
        return 0.0, 0.0
    bearing = math.degrees(math.atan2(dy, dx)) % 360.0
    heading_rad = math.radians(normalize_heading(heading_deg))
    target_rad = math.radians(bearing)
    cosine = math.cos(target_rad - heading_rad)
    angle = math.degrees(math.acos(clamp(cosine, -1.0, 1.0)))
    return bearing, angle
