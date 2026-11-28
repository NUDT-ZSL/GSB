from __future__ import annotations

import math
from typing import Any


def clamp(value: float, low: float, high: float) -> float:
    return low if value < low else high if value > high else value


def angular_distance_deg(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Great-circle distance in degrees."""
    ra1r = math.radians(ra1)
    ra2r = math.radians(ra2)
    d1 = math.radians(dec1)
    d2 = math.radians(dec2)
    cosine = (
        math.sin(d1) * math.sin(d2)
        + math.cos(d1) * math.cos(d2) * math.cos(ra1r - ra2r)
    )
    return math.degrees(math.acos(clamp(cosine, -1.0, 1.0)))


def round_number(value: float, digits: int = 9) -> float:
    rounded = round(float(value), digits)
    return 0.0 if rounded == -0.0 else rounded


def rounded_mapping(values: dict[str, float], digits: int = 9) -> dict[str, float]:
    return {key: round_number(values[key], digits) for key in sorted(values)}


def deep_get(mapping: dict[str, Any], path: str, default: Any = None) -> Any:
    current: Any = mapping
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            return default
        current = current[part]
    return current
