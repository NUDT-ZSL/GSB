from __future__ import annotations

import hashlib
import json
import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

import numpy as np


def is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def finite_number(value: Any) -> bool:
    return is_number(value) and math.isfinite(float(value))


def vector3(value: Any) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 3
        and all(finite_number(item) for item in value)
    )


def rounded(value: float, digits: int = 8) -> float:
    result = round(float(value), digits)
    return 0.0 if result == 0 else result


def round_half_up(value: float) -> int:
    return int(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def canonical_fingerprint(data: dict) -> str:
    payload = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def as_float_array(value: Any, length: int = 3) -> np.ndarray:
    return np.asarray(value, dtype=np.float64).reshape(length)


def normalize(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    if length <= 1e-15:
        raise ValueError("cannot normalize a zero-length vector")
    return vector / length
