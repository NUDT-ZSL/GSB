from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def load_config(path: str | Path) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def ensure_directory(path: str | Path) -> Path:
    resolved = Path(path)
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def stable_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def round_floats(value: Any, decimals: int) -> Any:
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        rounded = round(value, decimals)
        return 0.0 if rounded == -0.0 else rounded
    if isinstance(value, np.floating):
        return round_floats(float(value), decimals)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.ndarray):
        return [round_floats(item, decimals) for item in value.tolist()]
    if isinstance(value, dict):
        return {
            str(key): round_floats(item, decimals)
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [round_floats(item, decimals) for item in value]
    return value


def write_json(path: str | Path, value: Any, indent: int = 2) -> None:
    destination = Path(path)
    ensure_directory(destination.parent)
    payload = json.dumps(
        value,
        ensure_ascii=False,
        indent=indent,
        sort_keys=True,
        allow_nan=False,
    )
    fd, temporary = tempfile.mkstemp(
        prefix=f".{destination.name}.",
        suffix=".tmp",
        dir=str(destination.parent),
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.write("\n")
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def read_json(path: str | Path) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def entropy_bits(values: np.ndarray) -> float:
    if values.size == 0:
        return 0.0
    _, counts = np.unique(values, return_counts=True)
    probabilities = counts.astype(float) / float(values.size)
    return float(-np.sum(probabilities * np.log2(probabilities)))


def mutual_information_bits(x: np.ndarray, y: np.ndarray) -> float:
    if x.size == 0 or x.size != y.size:
        return 0.0
    x_codes, x_inverse = np.unique(x, return_inverse=True)
    y_codes, y_inverse = np.unique(y, return_inverse=True)
    joint = np.zeros((x_codes.size, y_codes.size), dtype=float)
    np.add.at(joint, (x_inverse, y_inverse), 1.0)
    joint /= float(x.size)
    px = joint.sum(axis=1, keepdims=True)
    py = joint.sum(axis=0, keepdims=True)
    nonzero = joint > 0.0
    return float(
        np.sum(joint[nonzero] * np.log2(joint[nonzero] / (px @ py)[nonzero]))
    )


def cartesian_product(cardinalities: Iterable[int]) -> list[tuple[int, ...]]:
    dimensions = list(int(item) for item in cardinalities)
    if not dimensions:
        return [()]
    result: list[tuple[int, ...]] = [()]
    for size in dimensions:
        result = [prefix + (index,) for prefix in result for index in range(size)]
    return result


def state_value_label(value: int, display_states: list[str] | None) -> str:
    if display_states is not None and 0 <= value < len(display_states):
        return display_states[value]
    return str(value)


def safe_float(value: float, decimals: int = 12) -> float:
    if not math.isfinite(float(value)):
        return 0.0
    return round(float(value), decimals)


def topological_order(
    nodes: Iterable[str], parent_sets: dict[str, list[str]]
) -> list[str]:
    node_list = list(nodes)
    in_degree = {node: 0 for node in node_list}
    children: dict[str, list[str]] = {node: [] for node in node_list}
    for node in node_list:
        for parent in parent_sets.get(node, []):
            if parent not in in_degree:
                continue
            in_degree[node] += 1
            children[parent].append(node)
    queue = sorted(node for node in node_list if in_degree[node] == 0)
    ordered: list[str] = []
    while queue:
        current = queue.pop(0)
        ordered.append(current)
        for child in sorted(children[current]):
            in_degree[child] -= 1
            if in_degree[child] == 0:
                queue.append(child)
        queue.sort()
    if len(ordered) != len(node_list):
        raise ValueError("The supplied structure contains a directed cycle")
    return ordered
