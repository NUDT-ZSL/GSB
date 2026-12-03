"""Error, key-pair retention, and compute-account reporting."""

from __future__ import annotations

import hashlib
import json
from typing import Any

import numpy as np

from .attention import SparseAttentionResult
from .generator import BlockConfig, KeyAtomPair
from .index import SparseIndex
from .reference import ReferenceAttentionResult


def _canonical_digest(payload: Any) -> str:
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def compare_attention_outputs(
    sparse_output: np.ndarray,
    reference_output: np.ndarray,
    node_valid_mask: np.ndarray,
    *,
    tolerance: float,
) -> dict[str, Any]:
    if sparse_output.shape != reference_output.shape:
        raise ValueError("sparse and reference attention outputs must have the same shape")
    if node_valid_mask.shape != (sparse_output.shape[0],):
        raise ValueError("node_valid_mask shape does not match attention output")
    if not np.isfinite(float(tolerance)) or tolerance <= 0.0:
        raise ValueError("tolerance must be positive")

    difference = np.abs(sparse_output - reference_output)
    valid_difference = difference[node_valid_mask]
    valid_max = float(valid_difference.max()) if valid_difference.size else 0.0
    valid_mean = float(valid_difference.mean()) if valid_difference.size else 0.0
    full_max = float(difference.max()) if difference.size else 0.0
    full_mean = float(difference.mean()) if difference.size else 0.0

    return {
        "max_abs_error": valid_max,
        "max_absolute_error": valid_max,
        "mean_abs_error": valid_mean,
        "mean_absolute_error": valid_mean,
        "max_abs_error_all_rows": full_max,
        "mean_abs_error_all_rows": full_mean,
        "tolerance": float(tolerance),
        "within_tolerance": bool(valid_max <= float(tolerance)),
        "sparse_finite": bool(np.isfinite(sparse_output).all()),
        "reference_finite": bool(np.isfinite(reference_output).all()),
        "compared_element_count": int(valid_difference.size),
    }


def evaluate_key_atom_pairs(
    pairs: tuple[KeyAtomPair, ...],
    sparse_weights: np.ndarray,
    reference_weights: np.ndarray,
    block_config: BlockConfig,
    *,
    tolerance: float,
) -> dict[str, Any]:
    """Compare annotated pair weights and their full attention-weight rows."""

    if sparse_weights.shape != reference_weights.shape:
        raise ValueError("sparse and reference attention weights must have the same shape")
    if sparse_weights.shape != (block_config.num_nodes, block_config.num_nodes):
        raise ValueError("attention-weight shape does not match block config")

    pair_reports: list[dict[str, Any]] = []
    max_pair_error = 0.0
    max_row_error = 0.0
    all_pairs_within = True
    all_rows_within = True

    for pair in pairs:
        query_node = int(pair.query_node)
        key_node = int(pair.key_node)
        graph_index = int(pair.graph_index)
        graph_start = int(block_config.graph_node_offsets[graph_index])
        graph_count = int(block_config.graph_node_counts[graph_index])
        graph_end = graph_start + graph_count
        row_difference = np.abs(
            sparse_weights[query_node, graph_start:graph_end]
            - reference_weights[query_node, graph_start:graph_end]
        )
        row_max_error = float(row_difference.max()) if row_difference.size else 0.0
        row_mean_error = float(row_difference.mean()) if row_difference.size else 0.0
        reference_weight = float(reference_weights[query_node, key_node])
        sparse_weight = float(sparse_weights[query_node, key_node])
        pair_error = float(abs(sparse_weight - reference_weight))
        pair_within = bool(pair_error <= float(tolerance))
        row_within = bool(row_max_error <= float(tolerance))

        max_pair_error = max(max_pair_error, pair_error)
        max_row_error = max(max_row_error, row_max_error)
        all_pairs_within = all_pairs_within and pair_within
        all_rows_within = all_rows_within and row_within

        pair_reports.append(
            {
                **pair.as_dict(),
                "reference_weight": reference_weight,
                "sparse_weight": sparse_weight,
                "abs_weight_error": pair_error,
                "weight_within_tolerance": pair_within,
                "row_max_abs_weight_error": row_max_error,
                "row_mean_abs_weight_error": row_mean_error,
                "row_within_tolerance": row_within,
            }
        )

    return {
        "tolerance": float(tolerance),
        "pair_count": len(pairs),
        "max_pair_weight_abs_error": max_pair_error,
        "max_row_abs_weight_error": max_row_error,
        "all_pair_weights_within_tolerance": bool(all_pairs_within),
        "all_pair_rows_within_tolerance": bool(all_rows_within),
        "pairs": pair_reports,
    }


def build_compute_account(
    sparse_index: SparseIndex,
    block_config: BlockConfig,
    sparse_result: SparseAttentionResult,
    reference_result: ReferenceAttentionResult,
    *,
    layer_name: str,
) -> dict[str, Any]:
    """Build per-query-block and per-key-block compute accounting."""

    query_blocks = int(sparse_index.num_query_blocks)
    key_blocks = int(sparse_index.num_key_blocks)
    top_k = int(sparse_index.top_k)
    logical_full_pairs = query_blocks * key_blocks
    selected_pairs = query_blocks * top_k
    skipped_pairs = logical_full_pairs - selected_pairs

    per_query: list[dict[str, Any]] = []
    selected_by_key = np.zeros((key_blocks,), dtype=np.int64)
    computed_elements_by_key = np.zeros((key_blocks,), dtype=np.int64)
    logical_full_elements = 0
    computed_elements = 0

    for query_block in range(query_blocks):
        query_graph = int(block_config.block_graph_ids[query_block])
        query_length = int(block_config.block_valid_length[query_block])
        logical_full_elements += query_length * int(
            block_config.block_valid_length.sum()
        )
        selected = sparse_index.indices[query_block].tolist()
        same_graph_count = 0
        masked_cross_graph_count = 0
        query_computed_elements = 0

        for key_block in selected:
            key_block = int(key_block)
            selected_by_key[key_block] += 1
            key_graph = int(block_config.block_graph_ids[key_block])
            if key_graph != query_graph:
                masked_cross_graph_count += 1
                continue
            same_graph_count += 1
            key_length = int(block_config.block_valid_length[key_block])
            elements = query_length * key_length
            query_computed_elements += elements
            computed_elements_by_key[key_block] += elements

        computed_elements += query_computed_elements
        per_query.append(
            {
                "query_block": query_block,
                "graph_index": query_graph,
                "valid_query_length": query_length,
                "selected_key_block_count": len(selected),
                "selected_key_blocks": selected,
                "selected_same_graph_count": same_graph_count,
                "masked_cross_graph_count": masked_cross_graph_count,
                "skipped_key_block_count": key_blocks - len(selected),
                "skipped_key_block_ratio": (
                    float(key_blocks - len(selected)) / float(key_blocks)
                    if key_blocks
                    else 0.0
                ),
                "local_selected_count": int(sparse_index.local_mask[query_block].sum()),
                "global_selected_count": int(
                    sparse_index.global_mask[query_block].sum()
                ),
                "computed_score_elements": int(query_computed_elements),
            }
        )

    per_key: list[dict[str, Any]] = []
    for key_block in range(key_blocks):
        selections = int(selected_by_key[key_block])
        per_key.append(
            {
                "key_block": key_block,
                "graph_index": int(block_config.block_graph_ids[key_block]),
                "valid_key_length": int(
                    block_config.block_valid_length[key_block]
                ),
                "selected_by_query_block_count": selections,
                "skipped_by_query_block_count": query_blocks - selections,
                "selection_ratio": (
                    float(selections) / float(query_blocks) if query_blocks else 0.0
                ),
                "skip_ratio": (
                    float(query_blocks - selections) / float(query_blocks)
                    if query_blocks
                    else 0.0
                ),
                "computed_score_elements": int(
                    computed_elements_by_key[key_block]
                ),
            }
        )

    return {
        "layer_name": layer_name,
        "block_size": int(block_config.block_size),
        "query_block_count": query_blocks,
        "key_block_count": key_blocks,
        "top_k": top_k,
        "full_attention_block_pairs": int(logical_full_pairs),
        "computed_sparse_block_pairs": int(selected_pairs),
        "skipped_key_block_pairs": int(skipped_pairs),
        "skipped_key_block_ratio": (
            float(skipped_pairs) / float(logical_full_pairs)
            if logical_full_pairs
            else 0.0
        ),
        "skip_ratio": (
            float(skipped_pairs) / float(logical_full_pairs)
            if logical_full_pairs
            else 0.0
        ),
        "score_computation_savings": (
            1.0 - float(selected_pairs) / float(logical_full_pairs)
            if logical_full_pairs
            else 0.0
        ),
        "compute_savings": (
            1.0 - float(selected_pairs) / float(logical_full_pairs)
            if logical_full_pairs
            else 0.0
        ),
        "actual_matrix_multiply_block_pairs": int(
            sparse_result.computed_pair_count
        ),
        "fully_masked_selected_block_pairs": int(
            sparse_result.fully_masked_selected_pair_count
        ),
        "same_graph_dense_block_pairs": int(
            sum(
                int(count) * int(count)
                for count in block_config.graph_block_counts
            )
        ),
        "same_graph_selected_block_pairs": int(
            sum(int(item["selected_same_graph_count"]) for item in per_query)
        ),
        "same_graph_block_pair_savings": (
            1.0
            - float(
                sum(int(item["selected_same_graph_count"]) for item in per_query)
            )
            / float(
                sum(
                    int(count) * int(count)
                    for count in block_config.graph_block_counts
                )
            )
            if block_config.graph_block_counts.size
            else 0.0
        ),
        "full_attention_score_elements": int(logical_full_elements),
        "computed_sparse_score_elements": int(computed_elements),
        "score_element_savings": (
            1.0 - float(computed_elements) / float(logical_full_elements)
            if logical_full_elements
            else 0.0
        ),
        "dense_reference_score_elements": int(
            sum(
                int(count) * int(count)
                for count in block_config.graph_node_counts
            )
        ),
        "reference_dense_block_pairs": int(reference_result.dense_pair_count),
        "per_query_block": per_query,
        "per_key_block": per_key,
        "account_sha256": _canonical_digest(
            {
                "query_blocks": query_blocks,
                "key_blocks": key_blocks,
                "top_k": top_k,
                "selected_pairs": selected_pairs,
                "skipped_pairs": skipped_pairs,
                "computed_elements": computed_elements,
                "per_query_block": per_query,
                "per_key_block": per_key,
            }
        ),
    }
