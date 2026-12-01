"""Gradient allocation back to input vertices with per-window sources.

Correct semantics (requirement 6):

* max pooling: each window-channel gradient ``gP[k, d]`` is routed in full to
  the response vertex ``response_index[k, d]`` (smallest-index tie winner);
* average pooling: ``gP[k, d]`` is split by the forward contribution weights
  ``1 / m_k`` across the window's actual covered vertices;
* overlapping vertices accumulate contributions from **every** covering
  window via scatter-add.

Every elemental allocation is kept in a per-window source ledger so the
conservation checker (and the designer) can trace where each gradient came
from.  Two deliberate fault modes reproduce the narrative's buggy
independent-ownership behaviour and drive the E_GRAD path in tests/demo:

* ``avg_zero_pad``  - average weights wrongly use the nominal window size W
  instead of the real tail count (zero-padding dilution);
* ``overwrite_overlap`` - overlapping windows write instead of accumulate,
  so earlier windows' gradients at shared vertices are lost.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import numpy as np

from .config import FAULT_AVG_ZERO_PAD, FAULT_NONE, FAULT_OVERWRITE_OVERLAP
from .pooling import AvgPoolResult, MaxPoolResult
from .windows import WindowBlock


@dataclass
class GradientResult:
    pool_type: str
    grad_vertices: np.ndarray               # (N, D) as produced by allocator
    sources: List[Dict[str, Any]]           # per-window allocation ledger
    ledger_window_sums: np.ndarray          # (K,) allocated mass per window
    fault_mode: str = FAULT_NONE

    def to_dict(self) -> Dict[str, Any]:
        return {
            "pool_type": self.pool_type,
            "fault_mode": self.fault_mode,
            "grad_vertices": np.round(self.grad_vertices, 12).tolist(),
            "sources": self.sources,
            "ledger_window_sums": [float(x) for x in self.ledger_window_sums],
        }


def allocate_pool_gradients(
    grad_pooled: np.ndarray,
    pool_type: str,
    pool_result: Any,
    blocks: List[WindowBlock],
    n_vertices: int,
    fault_mode: str = FAULT_NONE,
) -> GradientResult:
    """Allocate pooled-layer gradients ``gP (K, D)`` to vertex gradients."""
    g_p = np.asarray(grad_pooled, dtype=np.float64)
    k_count, d_dim = g_p.shape
    if k_count != len(blocks):
        raise ValueError(
            f"梯度窗口数 {k_count} 与块数 {len(blocks)} 不一致"
        )

    grad_vertices = np.zeros((n_vertices, d_dim), dtype=np.float64)
    sources: List[Dict[str, Any]] = []
    ledger_sums = np.zeros(k_count, dtype=np.float64)

    overwrite = fault_mode == FAULT_OVERWRITE_OVERLAP

    for k, block in enumerate(blocks):
        if pool_type == "max":
            if not isinstance(pool_result, MaxPoolResult):
                raise TypeError("max 梯度分配需要 MaxPoolResult")
            response = pool_result.response_index[k]  # (D,)
            by_vertex: Dict[int, List[tuple]] = {}
            for d in range(d_dim):
                vertex = int(response[d])
                amount = float(g_p[k, d])
                if overwrite:
                    grad_vertices[vertex, d] = g_p[k, d]
                else:
                    grad_vertices[vertex, d] += g_p[k, d]
                by_vertex.setdefault(vertex, []).append((d, amount))

            allocations = [
                {
                    "vertex": vertex,
                    "columns": [d for d, _ in items],
                    "values": [amount for _, amount in items],
                }
                for vertex, items in sorted(by_vertex.items())
            ]
            window_sum = float(g_p[k].sum())
            ledger_sums[k] = window_sum
            sources.append(
                {
                    "window_id": k,
                    "pool_type": "max",
                    "coverage_range": block.coverage_label(),
                    "member_vertices": [int(v) for v in block.indices],
                    "response_index_per_column": [int(v) for v in response],
                    "allocation_rule": "full window-channel gradient to response vertex",
                    "allocations": allocations,
                    "window_grad_sum": window_sum,
                }
            )

        elif pool_type == "avg":
            if not isinstance(pool_result, AvgPoolResult):
                raise TypeError("avg 梯度分配需要 AvgPoolResult")
            weights = np.asarray(pool_result.weights[k], dtype=np.float64).copy()
            if fault_mode == FAULT_AVG_ZERO_PAD:
                # Buggy: normalise by nominal W instead of real m (no padding
                # should be zero-counted; this deliberately breaks conservation).
                weights = np.full(block.count, 1.0 / float(block.window_size),
                                  dtype=np.float64)

            allocations = []
            window_ledger_sum = 0.0
            for local, vertex in enumerate(block.indices):
                weight = float(weights[local])
                contribution = g_p[k] * weight  # (D,)
                if overwrite:
                    grad_vertices[int(vertex)] = contribution
                else:
                    grad_vertices[int(vertex)] += contribution
                allocations.append(
                    {
                        "vertex": int(vertex),
                        "weight": weight,
                        "grad_by_column": [float(x) for x in contribution],
                    }
                )
                window_ledger_sum += float(contribution.sum())

            ledger_sums[k] = window_ledger_sum
            sources.append(
                {
                    "window_id": k,
                    "pool_type": "avg",
                    "coverage_range": block.coverage_label(),
                    "is_tail": block.is_tail,
                    "actual_count": block.count,
                    "nominal_window_size": block.window_size,
                    "weights": {
                        str(int(v)): float(w)
                        for v, w in zip(block.indices, weights)
                    },
                    "allocation_rule": "split by contribution weight 1/actual_count",
                    "allocations": allocations,
                    "window_grad_sum": window_ledger_sum,
                }
            )
        else:
            raise ValueError(f"未知池化类型：{pool_type!r}")

    return GradientResult(
        pool_type=pool_type,
        grad_vertices=grad_vertices,
        sources=sources,
        ledger_window_sums=ledger_sums,
        fault_mode=fault_mode,
    )


def reconstruct_vertex_gradients(sources: List[Dict[str, Any]], n_vertices: int,
                                 d_dim: int) -> np.ndarray:
    """Rebuild the correct scatter-add vertex gradient from the ledger."""
    rebuilt = np.zeros((n_vertices, d_dim), dtype=np.float64)
    for record in sources:
        pool_type = record["pool_type"]
        for allocation in record["allocations"]:
            vertex = int(allocation["vertex"])
            if pool_type == "max":
                for d, value in zip(allocation["columns"], allocation["values"]):
                    rebuilt[vertex, int(d)] += float(value)
            else:
                for d, value in enumerate(allocation["grad_by_column"]):
                    rebuilt[vertex, d] += float(value)
    return rebuilt
