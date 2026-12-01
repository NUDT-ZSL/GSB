"""Topological forward evaluation and per-node forward records."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .ops import OPS
from .validate import topological_order
from .errors import GraphAuditError


@dataclass
class ForwardResult:
    values: dict[str, np.ndarray] = field(default_factory=dict)
    records: list[dict] = field(default_factory=list)
    order: list[str] = field(default_factory=list)
    sources: dict[str, str] = field(default_factory=dict)

    def sink_value(self, sink_id: str) -> float:
        return float(np.reshape(self.values[sink_id], -1)[0])


def _value_range(arr: np.ndarray) -> dict:
    finite = np.isfinite(arr)
    return {
        "min": float(np.min(arr[finite])) if finite.any() else None,
        "max": float(np.max(arr[finite])) if finite.any() else None,
        "mean": float(np.mean(arr[finite])) if finite.any() else None,
        "finite_ratio": float(finite.mean()),
        "has_nonfinite": bool((~finite).any()),
        "nan_count": int(np.isnan(arr).sum()),
        "inf_count": int(np.isinf(arr).sum()),
    }


def evaluate(graph: dict, overrides: dict[str, np.ndarray] | None = None,
             cached: dict[str, np.ndarray] | None = None,
             dirty: set[str] | None = None) -> ForwardResult:
    """Evaluate the graph in topological order.

    Parameters
    ----------
    overrides:
        Node values to inject (used by the central-difference reference).
    cached:
        Previously computed node values reused when the node is not dirty
        (incremental recomputation).
    dirty:
        Node ids that must be recomputed even if present in ``cached``.
    """
    overrides = overrides or {}
    cached = cached or {}
    dirty = dirty if dirty is not None else set()
    order = topological_order(graph)
    by_id = {n["id"]: n for n in graph["nodes"]}
    result = ForwardResult(order=order)
    values: dict[str, np.ndarray] = {}

    for nid in order:
        node = by_id[nid]
        if nid in overrides:
            value = np.asarray(overrides[nid], dtype=np.float64)
            source = "override"
        elif nid in cached and nid not in dirty:
            value = np.asarray(cached[nid], dtype=np.float64)
            source = "cache"
        else:
            input_values = [values[ref] for ref in node.get("inputs", [])]
            spec = OPS[node["op"]]
            value = np.asarray(spec.forward(node, input_values,
                                            {"graph": graph}),
                               dtype=np.float64)
            source = "computed"

        declared = tuple(int(d) for d in node.get("shape", ()))
        if declared and tuple(value.shape) != declared:
            raise GraphAuditError(
                "ACG-E-SHAPE-MISMATCH",
                f"前向输出形状 {value.shape} 与声明 {declared} 不一致",
                node_id=nid,
                details={"actual": list(value.shape),
                         "declared": list(declared)})
        values[nid] = value
        result.values[nid] = value
        result.sources[nid] = source

        record = {
            "node_id": nid,
            "op": node["op"],
            "shape": list(value.shape),
            "declared_shape": node.get("shape"),
            "size": int(value.size),
            "axes": node.get("axes", []),
            "source": source,
            "tags": node.get("tags", []),
            **_value_range(value),
        }
        result.records.append(record)

    return result


def forward_records_by_id(result: ForwardResult) -> dict[str, dict]:
    return {r["node_id"]: r for r in result.records}
