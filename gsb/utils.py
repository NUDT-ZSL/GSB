import hashlib
import json
import math
from pathlib import Path

import numpy as np


def clamp(value, low=0.0, high=1.0):
    return float(max(low, min(high, value)))


def safe_div(numerator, denominator, default=0.0):
    if denominator == 0:
        return float(default)
    return float(numerator) / float(denominator)


def round_floats(value, digits=6):
    """Recursively round floats so JSON and SQLite payloads are stable."""
    if isinstance(value, float):
        if not math.isfinite(value):
            return 0.0
        rounded = round(value, digits)
        return 0.0 if rounded == -0.0 else rounded
    if isinstance(value, dict):
        return {str(k): round_floats(v, digits) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [round_floats(v, digits) for v in value]
    if isinstance(value, np.generic):
        return round_floats(value.item(), digits)
    return value


def canonical_json(value):
    return json.dumps(
        round_floats(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = round_floats(value)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return path


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_run_id(seed_material):
    digest = hashlib.sha256(canonical_json(seed_material).encode("utf-8")).hexdigest()
    return "gsb-" + digest[:24]


def percentile(values, q, default=0.0):
    if not values:
        return float(default)
    return float(np.percentile(np.asarray(values, dtype=np.float64), q))


def stable_key(value):
    return canonical_json(value)
