from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

import numpy as np


def canonical_json(value: Any) -> str:
    """Stable JSON view: sorted object keys, fixed separators, no wall clock."""
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def fingerprint(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def byte_sum(values: Iterable[int]) -> int:
    """Exact integer sum through NumPy object arrays.

    Object dtype keeps arbitrary JSON byte integers exact while still using
    NumPy's reduction path for the ledger audit.
    """
    array = np.asarray(list(values), dtype=object)
    if array.size == 0:
        return 0
    return int(np.sum(array))


def byte_max(values: Iterable[int], default: int = 0) -> int:
    items = list(values)
    if not items:
        return default
    return int(np.max(np.asarray(items, dtype=object)))
