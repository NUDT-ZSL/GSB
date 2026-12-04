from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any


SCORE_MAX_QUOTA = 400
SCORE_MAX_AFFINITY = 300
SCORE_MAX_LOAD = 200
SCORE_MAX_TOTAL = SCORE_MAX_QUOTA + SCORE_MAX_AFFINITY + SCORE_MAX_LOAD
SAMPLE_STALENESS_TICKS = 8
MEMORY_ROUND_MB = 256


def round_half_up(value: float, digits: int = 0) -> float:
    scale = 10**digits
    scaled = value * scale
    rounded = math.floor(scaled + 0.5) if scaled >= 0 else math.ceil(scaled - 0.5)
    result = rounded / scale
    return float(result)


def round_half_up_int(value: float) -> int:
    return int(math.floor(value + 0.5))


def ceil_int(value: float) -> int:
    return int(math.ceil(value))


def ceil_to_mb(value: float, unit: int = MEMORY_ROUND_MB) -> int:
    if value <= 0:
        return 0
    return int(math.ceil(value / unit) * unit)


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def canonical_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def stable_hash(data: Any) -> str:
    return hashlib.sha256(canonical_json(data).encode("utf-8")).hexdigest()


def file_hash(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def write_json(path: str | Path, data: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    temporary = target.with_name(target.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, target)


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))
