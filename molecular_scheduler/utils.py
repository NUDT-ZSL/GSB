from __future__ import annotations

import hashlib
import json
from typing import Any


def stable_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def input_fingerprint(payload: Any) -> str:
    return sha256_text(stable_json(payload))


def round_logical(value: float, digits: int = 6) -> float:
    return round(float(value) + 0.0, digits)
