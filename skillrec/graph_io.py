"""JSON graph / result bundle IO."""

from __future__ import annotations

import json
import os
from typing import Any

from .errors import InputError


def load_json(path: str) -> Any:
    if not os.path.exists(path):
        raise InputError(f"file not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid JSON in {path}: {exc}") from exc


def load_graph(path: str) -> dict[str, Any]:
    graph = load_json(path)
    if not isinstance(graph, dict):
        raise InputError(f"graph root must be a JSON object: {path}")
    return graph


def dump_json(path: str, obj: Any) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2, allow_nan=False)
        handle.write("\n")


def load_bundle(path: str) -> dict[str, Any]:
    """Load a result bundle from a ``result_bundle.json`` file or a run dir."""
    if os.path.isdir(path):
        path = os.path.join(path, "result_bundle.json")
    bundle = load_json(path)
    if not isinstance(bundle, dict) or "results" not in bundle:
        raise InputError(f"not a skillrec result bundle: {path}")
    return bundle
