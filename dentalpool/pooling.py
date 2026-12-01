"""Vectorized max / average pooling over the shared vertex-order blocks.

Max pooling records, for every window and every feature column, the pooled
value and the *response vertex index*.  Ties are resolved to the smallest
vertex number: ``numpy.argmax`` returns the first maximum along an ascending
index array, and block indices are ascending, so the rule is deterministic
and reproducible.

Average pooling records the mean feature vector plus the per-vertex
contribution weights ``1 / actual_count``.  Tail/clip blocks use their real
covered count; nothing is zero padded.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List

import numpy as np

from .windows import WindowBlock


@dataclass
class MaxPoolResult:
    values: np.ndarray          # (K, D)
    response_index: np.ndarray  # (K, D) int, zero-based vertex id per column
    tie_columns: List[List[int]] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pool_type": "max",
            "values": _roundable(self.values),
            "response_index": self.response_index.tolist(),
            "tie_rule": "same feature value -> smallest vertex index",
            "tie_columns": self.tie_columns,
        }


@dataclass
class AvgPoolResult:
    values: np.ndarray          # (K, D)
    weights: List[np.ndarray]   # per window: (m_k,) contribution weights
    member_indices: List[np.ndarray]

    def weight_records(self) -> List[Dict[str, Any]]:
        records: List[Dict[str, Any]] = []
        for k, block in enumerate(self._blocks):
            records.append(
                {
                    "window_id": k,
                    "coverage_range": block.coverage_label(),
                    "count": block.count,
                    "is_tail": block.is_tail,
                    "vertices": [int(v) for v in self.member_indices[k]],
                    "contribution_weights": [float(w) for w in self.weights[k]],
                    "weight_sum": float(self.weights[k].sum()),
                }
            )
        return records

    _blocks: List[WindowBlock] = field(default_factory=list, repr=False)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pool_type": "avg",
            "values": _roundable(self.values),
            "weight_rule": "weight per covered vertex = 1 / actual covered count",
            "windows": self.weight_records(),
        }


def _roundable(array: np.ndarray, digits: int = 12) -> List[List[float]]:
    """JSON-safe nested list with tiny float noise trimmed."""
    return np.round(array.astype(np.float64), digits).tolist()


def max_pool(features: np.ndarray, blocks: List[WindowBlock]) -> MaxPoolResult:
    features = np.asarray(features, dtype=np.float64)
    k_count = len(blocks)
    d_dim = features.shape[1]
    values = np.empty((k_count, d_dim), dtype=np.float64)
    response = np.empty((k_count, d_dim), dtype=np.int64)
    tie_columns: List[List[int]] = []

    for k, block in enumerate(blocks):
        sub = features[block.indices]  # (m, D), rows ascending by vertex id
        # argmax picks the FIRST occurrence of the maximum -> smallest vertex.
        local_argmax = np.argmax(sub, axis=0)
        col_index = np.arange(d_dim)
        values[k] = sub[local_argmax, col_index]
        response[k] = block.indices[local_argmax]

        tied: List[int] = []
        for d in range(d_dim):
            maximum = values[k, d]
            winners = np.flatnonzero(sub[:, d] == maximum)
            if winners.size > 1:
                tied.append(d)
        tie_columns.append(tied)

    return MaxPoolResult(values=values, response_index=response, tie_columns=tie_columns)


def avg_pool(features: np.ndarray, blocks: List[WindowBlock]) -> AvgPoolResult:
    features = np.asarray(features, dtype=np.float64)
    k_count = len(blocks)
    d_dim = features.shape[1]
    values = np.empty((k_count, d_dim), dtype=np.float64)
    weights: List[np.ndarray] = []
    member_indices: List[np.ndarray] = []

    for k, block in enumerate(blocks):
        count = block.count
        window_weights = np.full(count, 1.0 / count, dtype=np.float64)
        sub = features[block.indices]
        values[k] = (sub * window_weights[:, None]).sum(axis=0)
        weights.append(window_weights)
        member_indices.append(block.indices.copy())

    return AvgPoolResult(
        values=values,
        weights=weights,
        member_indices=member_indices,
        _blocks=list(blocks),
    )
