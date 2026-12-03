"""Projection and block-sparse online-softmax attention."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any

import numpy as np

from .generator import BlockConfig, MolecularSample
from .index import SparseIndex


def _array_digest(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def _orthogonal_projection(rng: np.random.Generator, dimension: int) -> np.ndarray:
    matrix = rng.normal(size=(dimension, dimension))
    q, r = np.linalg.qr(matrix)
    signs = np.sign(np.diag(r))
    signs = np.where(signs == 0.0, 1.0, signs)
    return q * signs[None, :]


@dataclass(frozen=True)
class Projections:
    query: np.ndarray
    key: np.ndarray
    value: np.ndarray
    projection_matrix_sha256: str


def project_sample(
    sample: MolecularSample,
    *,
    random_seed: int | None = None,
) -> Projections:
    """Create deterministic Q/K/V projections for a fixed sample."""

    seed = sample.random_seed if random_seed is None else int(random_seed)
    dimension = sample.embedding_dim
    rng = np.random.Generator(np.random.PCG64(seed))
    shared_qk = _orthogonal_projection(rng, dimension)
    value_projection = _orthogonal_projection(rng, dimension)
    query = sample.node_embeddings @ shared_qk
    key = sample.node_embeddings @ shared_qk
    value = sample.node_embeddings @ value_projection
    digest = _array_digest(
        np.stack((shared_qk, value_projection), axis=0)
    )
    return Projections(
        query=query,
        key=key,
        value=value,
        projection_matrix_sha256=digest,
    )


@dataclass(frozen=True)
class SparseAttentionResult:
    output: np.ndarray
    attention_weights: np.ndarray
    row_max: np.ndarray
    row_exponential_sum: np.ndarray
    query_has_unmasked_key: np.ndarray
    selected_pair_count: int
    computed_pair_count: int
    fully_masked_selected_pair_count: int
    all_finite: bool

    def summary(self) -> dict[str, Any]:
        return {
            "shape": list(self.output.shape),
            "selected_pair_count": self.selected_pair_count,
            "computed_pair_count": self.computed_pair_count,
            "fully_masked_selected_pair_count": self.fully_masked_selected_pair_count,
            "all_finite": self.all_finite,
            "output_sha256": self.output_hash(),
            "attention_weights_sha256": self.weights_hash(),
        }

    def output_hash(self) -> str:
        return _array_digest(self.output)

    def weights_hash(self) -> str:
        return _array_digest(self.attention_weights)


def _empty_attention_result(
    num_nodes: int,
    embedding_dim: int,
    selected_pair_count: int = 0,
) -> SparseAttentionResult:
    return SparseAttentionResult(
        output=np.zeros((num_nodes, embedding_dim), dtype=np.float64),
        attention_weights=np.zeros((num_nodes, num_nodes), dtype=np.float64),
        row_max=np.zeros((num_nodes,), dtype=np.float64),
        row_exponential_sum=np.zeros((num_nodes,), dtype=np.float64),
        query_has_unmasked_key=np.zeros((num_nodes,), dtype=np.bool_),
        selected_pair_count=selected_pair_count,
        computed_pair_count=0,
        fully_masked_selected_pair_count=0,
        all_finite=True,
    )


def block_sparse_attention_forward(
    query: np.ndarray,
    key: np.ndarray,
    value: np.ndarray,
    sparse_index: SparseIndex,
    block_config: BlockConfig,
    *,
    attention_score_scale: float = 1.0,
    attention_adjacency: np.ndarray | None = None,
) -> SparseAttentionResult:
    """Compute block-sparse attention using an online softmax accumulator.

    Only selected (query-block, key-block) pairs are evaluated.  Physical
    blocks are always ``block_size`` long; the trailing block's padding rows
    and columns are removed with a validity mask.  A query row with no
    unmasked key in any selected block receives a deterministic all-zero
    output rather than ``NaN``.
    """

    if hasattr(block_config, "block_config"):
        block_config = block_config.block_config  # type: ignore[assignment]
    if query.ndim != 2 or key.ndim != 2 or value.ndim != 2:
        raise ValueError("query, key, and value must be rank-2 tensors")
    if query.shape != key.shape or query.shape != value.shape:
        raise ValueError("query, key, and value must have the same shape")
    if query.shape[0] != block_config.num_nodes:
        raise ValueError("query length must match block_config.num_nodes")
    if sparse_index.indices.shape[0] != block_config.num_blocks:
        raise ValueError("sparse index query-block count does not match block config")
    if sparse_index.indices.shape[1] != sparse_index.top_k:
        raise ValueError("sparse index width does not match top_k")
    if not np.isfinite(float(attention_score_scale)) or attention_score_scale <= 0.0:
        raise ValueError("attention_score_scale must be positive")
    if attention_adjacency is not None:
        if attention_adjacency.shape != (block_config.num_nodes, block_config.num_nodes):
            raise ValueError("attention_adjacency shape does not match the sequence")
        attention_adjacency = np.asarray(attention_adjacency, dtype=np.bool_)

    num_nodes = query.shape[0]
    dimension = query.shape[1]
    block_size = block_config.block_size
    num_key_blocks = block_config.num_blocks
    selected_pair_count = int(sparse_index.indices.shape[0] * sparse_index.top_k)

    output = np.zeros((num_nodes, dimension), dtype=np.float64)
    attention_weights = np.zeros((num_nodes, num_nodes), dtype=np.float64)
    final_row_max = np.full((num_nodes,), -np.inf, dtype=np.float64)
    final_row_sum = np.zeros((num_nodes,), dtype=np.float64)
    has_unmasked_key = np.zeros((num_nodes,), dtype=np.bool_)
    computed_pair_count = 0
    fully_masked_selected_pair_count = 0
    scale = float(attention_score_scale) / np.sqrt(float(dimension))

    for query_block in range(block_config.num_blocks):
        query_start = int(block_config.block_start[query_block])
        query_end = query_start + block_size
        query_block_length = int(block_config.block_valid_length[query_block])
        query_nodes = np.arange(query_start, query_end, dtype=np.int64)
        query_valid_in_block = np.arange(block_size) < query_block_length
        query_valid = (
            query_valid_in_block
            & block_config.node_valid_mask[query_start:query_end]
        )

        block_query = query[query_start:query_end]
        running_max = np.full((block_size,), -np.inf, dtype=np.float64)
        running_sum = np.zeros((block_size,), dtype=np.float64)
        running_output = np.zeros((block_size, dimension), dtype=np.float64)
        stored_scores: list[tuple[int, np.ndarray, np.ndarray]] = []

        for key_block in sparse_index.indices[query_block].tolist():
            key_block = int(key_block)
            key_start = int(block_config.block_start[key_block])
            key_end = key_start + block_size
            key_block_length = int(block_config.block_valid_length[key_block])
            key_nodes = np.arange(key_start, key_end, dtype=np.int64)
            key_valid_in_block = np.arange(block_size) < key_block_length
            key_valid = (
                key_valid_in_block
                & block_config.node_valid_mask[key_start:key_end]
            )

            same_graph = (
                int(block_config.block_graph_ids[query_block])
                == int(block_config.block_graph_ids[key_block])
            )
            if not same_graph:
                fully_masked_selected_pair_count += 1
                continue

            mask = query_valid[:, None] & key_valid[None, :]
            if attention_adjacency is not None:
                adjacency_block = attention_adjacency[
                    query_nodes[:, None], key_nodes[None, :]
                ]
                mask = mask & adjacency_block

            if not bool(mask.any()):
                fully_masked_selected_pair_count += 1
                continue

            block_key = key[key_start:key_end]
            scores = (block_query @ block_key.T) * scale
            masked_scores = np.where(mask, scores, -np.inf)
            local_max = masked_scores.max(axis=1)
            computed_pair_count += 1

            rows_with_scores = np.isfinite(local_max)
            if bool(rows_with_scores.any()):
                previous_max = running_max.copy()
                new_max = np.maximum(previous_max, local_max)
                rescale = np.ones((block_size,), dtype=np.float64)
                rescale[rows_with_scores] = np.exp(
                    previous_max[rows_with_scores] - new_max[rows_with_scores]
                )
                safe_new_max = np.where(rows_with_scores, new_max, 0.0)
                shifted = np.where(
                    mask & rows_with_scores[:, None],
                    np.exp(masked_scores - safe_new_max[:, None]),
                   0.0,
                )
                exponential_sum = shifted.sum(axis=1)
                block_value = value[key_start:key_end]
                block_output = shifted @ block_value

                running_sum = running_sum * rescale + exponential_sum
                running_output = (
                    running_output * rescale[:, None] + block_output
                )
                running_max = np.where(rows_with_scores, new_max, previous_max)
                has_unmasked_key[query_start:query_end] |= rows_with_scores

            stored_scores.append((key_block, masked_scores, mask))

        finite_rows = np.isfinite(running_max)
        valid_output_rows = finite_rows & (running_sum > 0.0)
        normalized_output = np.zeros((block_size, dimension), dtype=np.float64)
        normalized_output[valid_output_rows] = (
            running_output[valid_output_rows]
            / running_sum[valid_output_rows, None]
        )
        output[query_start:query_end] = normalized_output

        safe_running_max = np.where(finite_rows, running_max, 0.0)
        final_row_max[query_start:query_end] = safe_running_max
        final_row_sum[query_start:query_end] = running_sum

        for key_block, masked_scores, mask in stored_scores:
            key_start = int(block_config.block_start[key_block])
            if not bool(valid_output_rows.any()):
                continue
            weights_block = np.zeros_like(masked_scores, dtype=np.float64)
            rows = valid_output_rows
            weights_block[rows] = np.where(
                mask[rows],
                np.exp(masked_scores[rows] - safe_running_max[rows, None])
                / running_sum[rows, None],
                0.0,
            )
            attention_weights[
                query_start:query_end, key_start : key_start + block_size
            ] = weights_block

    all_finite = bool(
        np.isfinite(output).all()
        and np.isfinite(attention_weights).all()
        and np.isfinite(final_row_sum).all()
    )
    return SparseAttentionResult(
        output=output,
        attention_weights=attention_weights,
        row_max=final_row_max,
        row_exponential_sum=final_row_sum,
        query_has_unmasked_key=has_unmasked_key,
        selected_pair_count=selected_pair_count,
        computed_pair_count=computed_pair_count,
        fully_masked_selected_pair_count=fully_masked_selected_pair_count,
        all_finite=all_finite,
    )


def apply_adjacency_attention_mask(adjacency: np.ndarray) -> np.ndarray:
    """Allow a node to attend to itself and to its bonded neighbors."""

    return np.asarray(adjacency, dtype=np.bool_) | np.eye(
        adjacency.shape[0], dtype=np.bool_
    )
