from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable


def ensure_dir(path: str | Path) -> Path:
    directory = Path(path)
    directory.mkdir(parents=True, exist_ok=True)
    return directory


def write_json(path: str | Path, payload: Any) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    text = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    target.write_text(text, encoding="utf-8")
    return target


def read_json(path: str | Path) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def angle_diff_deg(a: float, b: float) -> float:
    """Smallest signed difference ``a - b`` in degrees."""
    return (float(a) - float(b) + 180.0) % 360.0 - 180.0


def angular_error_deg(estimated: float, truth: float) -> float:
    return abs(angle_diff_deg(estimated, truth))


def normalize_angle_deg(angle: float) -> float:
    return float(angle) % 360.0


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, float(value)))


def bell(value: float, center: float, width: float) -> float:
    if width <= 0:
        return 1.0 if abs(value - center) < 1e-9 else 0.0
    return math.exp(-0.5 * ((float(value) - center) / width) ** 2)


def weighted_median(values: Iterable[float], weights: Iterable[float] | None = None) -> float:
    pairs = [(float(v), max(0.0, float(w if weights is not None else 1.0))) for v, w in zip(values, weights or [1.0] * len(list(values)))]
    if not pairs:
        raise ValueError("weighted_median requires at least one value")
    pairs.sort(key=lambda item: item[0])
    total = sum(w for _, w in pairs)
    if total <= 0:
        return pairs[len(pairs) // 2][0]
    cumulative = 0.0
    for value, weight in pairs:
        cumulative += weight
        if cumulative >= 0.5 * total:
            return value
    return pairs[-1][0]


def csv_escape(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    text = str(value)
    if any(ch in text for ch in [",", '"', "\n", "\r"]):
        return '"' + text.replace('"', '""') + '"'
    return text


def write_csv(path: str | Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> Path:
    target = Path(path)
    ensure_dir(target.parent)
    lines = [",".join(fieldnames)]
    for row in rows:
        lines.append(",".join(csv_escape(row.get(name, "")) for name in fieldnames))
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target
