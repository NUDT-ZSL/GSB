"""Small deterministic helpers shared by the simulator and HTTP layer."""

import hashlib
import json
import math
from decimal import Decimal, ROUND_HALF_UP


def clamp(value, low, high):
    return low if value < low else high if value > high else value


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def round_half_up(value, places=0):
    """Round a numeric value without Python's bankers-rounding surprises."""
    quantum = Decimal(1).scaleb(-places)
    rounded = Decimal(str(value)).quantize(quantum, rounding=ROUND_HALF_UP)
    return int(rounded) if places == 0 else float(rounded)


def money(cents):
    sign = "-" if cents < 0 else ""
    cents = abs(int(cents))
    return f"{sign}{cents // 100}.{cents % 100:02d}"


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def payload_hash(value):
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def deep_copy(value):
    return json.loads(json.dumps(value, ensure_ascii=False))


def nearly_equal(a, b, tolerance=1e-12):
    if isinstance(a, (int, float)) and not isinstance(a, bool):
        if isinstance(b, (int, float)) and not isinstance(b, bool):
            return abs(float(a) - float(b)) <= tolerance
    return a == b
