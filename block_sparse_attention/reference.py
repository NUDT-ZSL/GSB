"""Independent dense attention reference implementation."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any

import numpy as np

from .generator import BlockConfig


def _array_digest(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


@dataclass(frozen=True)
class ReferenceAttentionResult:
    output: np.ndarray
    attention_weights: np.ndarray
    row_max: np.ndarray
    row_exponential_sum: np.ndarray
    dense_pair_count: int
    all_finite: bool

    def summary(self) -> dict[str, Any]:
        return {
            "shape": list(self.output.shape),
            "dense_pair_count": self.dense_pair_count,
            "all_finite": self.all_finite,
            "output_sha256": self.output_hash(),
            "attention_weights_sha256": self.weights_hash(),
        }

    def output_hash(self) -> str:
        return _array_digest(self.output)

    def weights_hash(self) -> str:
        return _array_digest(self.attention_weights)


def full_attention_reference(
    query: np.ndarray,
    key: np.ndarray,
    value: np.ndarray,
    block_config: BlockConfig,
    *,
    attention_score_scale: float = 1.0,
    attention_adjacency: np.ndarray | None = None,
) -> ReferenceAttentionResult:
    """Compute dense attention independently for each molecular graph.

    The concatenated batch is never allowed to mix graphs.  The implementation
    still evaluates the complete ``n_i x n_i`` score matrix for every graph,
    which is the dense reference used by the error and compute-savings report.
    """

    if hasattr(block_config, "block_config"):
        block_config = block_config.block_config  # type: ignore[assignment]
    if query.ndim != 2 or key.ndim != 2 or value.ndim != 2:
        raise ValueError("query, key, and value must be rank-2 tensors")
    if query.shape != key.shape or query.shape != value.shape:
        raise ValueError("query, key, and value must have the same shape")
    if query.shape[0] != block_config.num_nodes:
        raise ValueError("query length must match block_config.num_nodes")
    if not np.isfinite(float(attention_score_scale)) or attention_score_scale <= 0.0:
        raise ValueError("attention_score_scale must be positive")
    if attention_adjacency is not None:
        attention_adjacency = np.asarray(attention_adjacency, dtype=np.bool_)
        if attention_adjacency.shape != (block_config.num_nodes, block_config.num_nodes):
            raise ValueError("attention_adjacency shape does not match the sequence")

    num_nodes = query.shape[0]
    dimension = query.shape[1]
    output = np.zeros((num_nodes, dimension), dtype=np.float64)
    weights = np.zeros((num_nodes, num_nodes), dtype=np.float64)
    row_max = np.zeros((num_nodes,), dtype=np.float64)
    row_sum = np.zeros((num_nodes,), dtype=np.float64)
    scale = float(attention_score_scale) / np.sqrt(float(dimension))
    dense_pair_count = 0

    for graph_index in range(int(block_config.graph_node_counts.size)):
        graph_count = int(block_config.graph_node_counts[graph_index])
        graph_offset = int(block_config.graph_node_offsets[graph_index])
        graph_nodes = np.arange(
            graph_offset, graph_offset + graph_count, dtype=np.int64
        )
        if graph_count == 0:
            continue

        dense_pair_count += graph_count * graph_count
        graph_query = query[graph_nodes]
        graph_key = key[graph_nodes]
        graph_value = value[graph_nodes]
        scores = (graph_query @ graph_key.T) * scale
        mask = np.ones((graph_count, graph_count), dtype=np.bool_)
        if attention_adjacency is not None:
            mask &= attention_adjacency[np.ix_(graph_nodes, graph_nodes)]

        masked_scores = np.where(mask, scores, -np.inf)
        graph_row_max = masked_scores.max(axis=1)
        finite_rows = np.isfinite(graph_row_max)
        safe_row_max = np.where(finite_rows, graph_row_max, 0.0)
        shifted = np.zeros_like(scores)
        if bool(finite_rows.any()):
            shifted[finite_rows] = np.where(
                mask[finite_rows],
                np.exp(masked_scores[finite_rows] - safe_row_max[finite_rows, None]),
                0.0,
            )
        graph_row_sum = shifted.sum(axis=1)
        graph_weights = np.zeros_like(shifted)
        normalized_rows = finite_rows & (graph_row_sum > 0.0)
        if bool(normalized_rows.any()):
            graph_weights[normalized_rows] = (
                shifted[normalized_rows]
                / graph_row_sum[normalized_rows, None]
            )
            output[graph_nodes[normalized_rows]] = (
                graph_weights[normalized_rows] @ graph_value
            )

        weights[np.ix_(graph_nodes, graph_nodes)] = graph_weights
        row_max[graph_nodes] = safe_row_max
        row_sum[graph_nodes] = graph_row_sum

    all_finite = bool(
        np.isfinite(output).all()
        and np.isfinite(weights).all()
        and np.isfinite(row_sum).all()
    )
    return ReferenceAttentionResult(
        output=output,
        attention_weights=weights,
        row_max=row_max,
        row_exponential_sum=row_sum,
        dense_pair_count=int(dense_pair_count),
        all_finite=all_finite,
    )
