"""Top-K sparse key-block index construction."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
from numbers import Integral
from typing import Any

import numpy as np

from .errors import ConfigError
from .generator import BlockConfig


def _array_digest(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(contiguous.dtype.str.encode("ascii"))
    digest.update(repr(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


@dataclass(frozen=True)
class SparseIndex:
    """Sparse key-block index with exactly ``top_k`` blocks per query block."""

    indices: np.ndarray
    relevance_scores: np.ndarray
    selected_mask: np.ndarray
    local_mask: np.ndarray
    global_mask: np.ndarray
    top_k: int
    target_sparsity: float
    block_config: BlockConfig

    @property
    def num_query_blocks(self) -> int:
        return int(self.indices.shape[0])

    @property
    def num_key_blocks(self) -> int:
        return int(self.selected_mask.shape[1])

    def selected_for_query(self, query_block: int) -> np.ndarray:
        return self.indices[int(query_block)]

    def summary(self) -> dict[str, Any]:
        selected_pairs = int(self.num_query_blocks * self.top_k)
        dense_pairs = int(self.num_query_blocks * self.num_key_blocks)
        skipped_pairs = dense_pairs - selected_pairs
        return {
            "shape": list(self.indices.shape),
            "top_k": self.top_k,
            "target_sparsity": self.target_sparsity,
            "num_query_blocks": self.num_query_blocks,
            "num_key_blocks": self.num_key_blocks,
            "selected_block_pairs": selected_pairs,
            "skipped_block_pairs": skipped_pairs,
            "skipped_block_ratio": (
                float(skipped_pairs) / float(dense_pairs) if dense_pairs else 0.0
            ),
            "local_selected_block_count": int(self.local_mask.sum()),
            "global_selected_block_count": int(self.global_mask.sum()),
            "all_queries_have_local_block": bool(
                np.all(self.local_mask.sum(axis=1) > 0)
            ),
            "all_queries_have_global_block": bool(
                np.all(self.global_mask.sum(axis=1) > 0)
            ),
            "index_sha256": self.hash(),
        }

    def hash(self) -> str:
        return _array_digest(self.indices)


def _check_top_k(top_k: int, num_key_blocks: int) -> int:
    if isinstance(top_k, bool) or not isinstance(top_k, Integral):
        raise ConfigError("top_k", "top_k must be a positive integer")
    top_k = int(top_k)
    if top_k <= 0:
        raise ConfigError("top_k", "top_k must be a positive integer")
    if top_k > num_key_blocks:
        raise ConfigError(
            "top_k",
            "top_k must not exceed the number of key blocks",
            top_k=top_k,
            num_key_blocks=num_key_blocks,
        )
    return top_k


def derive_top_k(sparsity: float, num_key_blocks: int) -> int:
    """Map a skip-sparsity to a TopK block count.

    ``sparsity=0`` selects all key blocks, while ``sparsity=1`` keeps one
    block so that the operator remains defined and a local block can be
    retained.
    """

    if not np.isfinite(float(sparsity)) or not (0.0 <= float(sparsity) <= 1.0):
        raise ConfigError("sparsity", "sparsity must be in [0, 1]")
    if num_key_blocks <= 0:
        raise ConfigError("top_k", "at least one key block is required")
    return max(
        1,
        min(
            num_key_blocks,
            int(np.ceil((1.0 - float(sparsity)) * num_key_blocks)),
        ),
    )


def compute_block_relevance(
    query: np.ndarray,
    key: np.ndarray,
    block_config: BlockConfig,
    *,
    attention_score_scale: float = 1.0,
) -> np.ndarray:
    """Compute inexpensive block-level relevance from mean Q and mean K."""

    if query.ndim != 2 or key.ndim != 2:
        raise ValueError("query and key must both be rank-2 tensors")
    if query.shape != key.shape:
        raise ValueError("query and key must have the same shape")
    if not np.isfinite(float(attention_score_scale)) or attention_score_scale <= 0.0:
        raise ConfigError(
            "attention_score_scale", "attention_score_scale must be positive"
        )

    num_blocks = block_config.num_blocks
    query_repr = np.zeros((num_blocks, query.shape[1]), dtype=np.float64)
    key_repr = np.zeros((num_blocks, key.shape[1]), dtype=np.float64)
    for block_index in range(num_blocks):
        start = int(block_config.block_start[block_index])
        valid_length = int(block_config.block_valid_length[block_index])
        end = start + valid_length
        query_repr[block_index] = query[start:end].mean(axis=0)
        key_repr[block_index] = key[start:end].mean(axis=0)

    scale = float(attention_score_scale) / np.sqrt(float(query.shape[1]))
    relevance = query_repr @ key_repr.T * scale
    same_graph = (
        block_config.block_graph_ids[:, None] == block_config.block_graph_ids[None, :]
    )
    relevance = np.where(same_graph, relevance, -np.inf)
    return relevance


def _priority_candidates(
    query_block: int,
    graph_block_start: int,
    graph_block_count: int,
    local_window_blocks: int,
    global_block_offsets: tuple[int, ...],
) -> list[int]:
    """Return mandatory local/global candidates in preservation order."""

    candidates = [query_block]

    for offset in global_block_offsets:
        candidate = graph_block_start + int(offset)
        if candidate < graph_block_start or candidate >= graph_block_start + graph_block_count:
            raise ConfigError(
                "global_block_offsets",
                "global block offset is outside the graph block range",
                offset=int(offset),
                graph_block_count=int(graph_block_count),
            )
        candidates.append(candidate)

    if local_window_blocks > 0:
        lower = max(graph_block_start, query_block - local_window_blocks)
        upper = min(graph_block_start + graph_block_count - 1, query_block + local_window_blocks)
        local_candidates = sorted(
            range(lower, upper + 1),
            key=lambda candidate: (abs(candidate - query_block), candidate),
        )
        candidates.extend(local_candidates)

    deduplicated: list[int] = []
    seen: set[int] = set()
    for candidate in candidates:
        if candidate not in seen:
            seen.add(candidate)
            deduplicated.append(candidate)
    return deduplicated


def build_sparse_index(
    block_config: BlockConfig,
    query: np.ndarray,
    key: np.ndarray,
    *,
    top_k: int | None = None,
    sparsity: float | None = None,
    local_window_blocks: int = 1,
    global_block_offsets: tuple[int, ...] = (0,),
    attention_score_scale: float = 1.0,
) -> SparseIndex:
    """Build a deterministic TopK sparse index.

    For each query block, the query's own local block and configured global
    blocks are retained first.  Remaining slots are filled by descending block
    relevance with ascending block index as a deterministic tie-breaker.  The
    final selected indices are sorted in ascending block order.
    """

    if hasattr(block_config, "block_config"):
        block_config = block_config.block_config  # type: ignore[assignment]
    if sparsity is None:
        sparsity = 0.0
    if not np.isfinite(float(sparsity)) or not (0.0 <= float(sparsity) <= 1.0):
        raise ConfigError("sparsity", "sparsity must be in [0, 1]")
    if isinstance(local_window_blocks, bool) or not isinstance(
        local_window_blocks, Integral
    ):
        raise ConfigError(
            "local_window_blocks", "local_window_blocks must be a non-negative integer"
        )
    local_window_blocks = int(local_window_blocks)
    if local_window_blocks < 0:
        raise ConfigError(
            "local_window_blocks", "local_window_blocks must be a non-negative integer"
        )
    if not isinstance(global_block_offsets, (tuple, list)) or not global_block_offsets:
        raise ConfigError(
            "global_block_offsets", "global_block_offsets must be a non-empty list"
        )
    global_block_offsets = tuple(int(offset) for offset in global_block_offsets)
    if any(offset < 0 for offset in global_block_offsets):
        raise ConfigError(
            "global_block_offsets", "global_block_offsets must be non-negative"
        )

    num_key_blocks = block_config.num_blocks
    if top_k is None:
        top_k = derive_top_k(float(sparsity), num_key_blocks)
    top_k = _check_top_k(top_k, num_key_blocks)

    relevance = compute_block_relevance(
        query,
        key,
        block_config,
        attention_score_scale=attention_score_scale,
    )
    indices = np.full(
        (block_config.num_blocks, top_k), -1, dtype=np.int64
    )
    selected_mask = np.zeros(
        (block_config.num_blocks, num_key_blocks), dtype=np.bool_
    )
    local_mask = np.zeros_like(selected_mask)
    global_mask = np.zeros_like(selected_mask)

    for query_block in range(block_config.num_blocks):
        graph_index = int(block_config.block_graph_ids[query_block])
        graph_start = int(block_config.graph_block_offsets[graph_index])
        graph_count = int(block_config.graph_block_counts[graph_index])
        graph_end = graph_start + graph_count

        priority = _priority_candidates(
            query_block=query_block,
            graph_block_start=graph_start,
            graph_block_count=graph_count,
            local_window_blocks=local_window_blocks,
            global_block_offsets=global_block_offsets,
        )

        selected: list[int] = []
        seen: set[int] = set()
        for candidate in priority:
            if len(selected) >= top_k:
                break
            if candidate not in seen:
                seen.add(candidate)
                selected.append(candidate)

        if len(selected) < top_k:
            same_graph = list(range(graph_start, graph_end))
            ranked = sorted(
                (candidate for candidate in same_graph if candidate not in seen),
                key=lambda candidate: (-float(relevance[query_block, candidate]), candidate),
            )
            for candidate in ranked:
                if len(selected) >= top_k:
                    break
                seen.add(candidate)
                selected.append(candidate)

        if len(selected) < top_k:
            # Only reachable when a small graph has fewer blocks than TopK.
            # Such cross-graph slots are retained in the index for an exact
            # TopK count but are fully masked by the forward operator.
            fallback = sorted(
                candidate
                for candidate in range(num_key_blocks)
                if candidate not in seen
            )
            for candidate in fallback:
                if len(selected) >= top_k:
                    break
                seen.add(candidate)
                selected.append(candidate)

        selected_sorted = sorted(selected)
        indices[query_block, : len(selected_sorted)] = selected_sorted
        selected_mask[query_block, selected_sorted] = True

        for candidate in selected_sorted:
            if (
                int(block_config.block_graph_ids[candidate]) == graph_index
                and abs(candidate - query_block) <= local_window_blocks
            ):
                local_mask[query_block, candidate] = True
            offset = candidate - graph_start
            if 0 <= offset < graph_count and offset in global_block_offsets:
                global_mask[query_block, candidate] = True

    return SparseIndex(
        indices=indices,
        relevance_scores=relevance,
        selected_mask=selected_mask,
        local_mask=local_mask,
        global_mask=global_mask,
        top_k=top_k,
        target_sparsity=float(sparsity),
        block_config=block_config,
    )


def sparse_index_as_json(sparse_index: SparseIndex) -> dict[str, Any]:
    return {
        **sparse_index.summary(),
        "indices": sparse_index.indices.tolist(),
    }
