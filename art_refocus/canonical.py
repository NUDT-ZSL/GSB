"""Canonical JSON and stable fingerprints used for cache invalidation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np


def canonical_json(value: Any) -> str:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def stable_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def file_hash(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def array_hash(*arrays: np.ndarray) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        digest.update(np.ascontiguousarray(array).dtype.str.encode("ascii"))
        digest.update(np.ascontiguousarray(array).shape.__repr__().encode("ascii"))
        digest.update(np.ascontiguousarray(array).tobytes())
    return digest.hexdigest()


def camera_fingerprint(camera: dict[str, Any]) -> str:
    fields = {
        key: camera.get(key)
        for key in (
            "camera_id",
            "width",
            "height",
            "fx",
            "fy",
            "cx",
            "cy",
            "k1",
            "k2",
            "p1",
            "p2",
        )
    }
    return stable_hash(fields)


def focus_signature(candidates: list[dict[str, Any]]) -> str:
    normalized = []
    for candidate in candidates:
        normalized.append(
            {
                "id": str(candidate["id"]),
                "depth": float(candidate["depth"]),
                "target_layer": int(candidate["target_layer"]),
            }
        )
    return stable_hash(normalized)

