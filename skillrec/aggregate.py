"""Per-edge-type weighted mean fusion and concatenated preference vectors."""

from __future__ import annotations

from typing import Any

import numpy as np


def resolve_block_dim(graph: dict[str, Any], channels: list[str]) -> int:
    meta = graph.get("meta") if isinstance(graph.get("meta"), dict) else {}
    feature_dim = meta.get("feature_dim")
    block_dim = meta.get("block_dim")
    if isinstance(block_dim, int) and block_dim > 0:
        return int(block_dim)
    if isinstance(feature_dim, int) and feature_dim > 0:
        if feature_dim % len(channels) != 0:
            raise ValueError(
                f"meta.feature_dim={feature_dim} is not divisible by channel count {len(channels)} "
                "and meta.block_dim is absent"
            )
        return feature_dim // len(channels)
    first = graph["nodes"][0]["features"]
    if len(first) % len(channels) != 0:
        raise ValueError("cannot infer block dimension from node feature length")
    return len(first) // len(channels)


def aggregate_preference(
    graph: dict[str, Any],
    sampling_record: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    """Fuse sampled neighbours channel by channel.

    For each configured edge-type channel the sampled neighbours' feature
    block is reduced with a sampling-weighted mean.  Missing channels become a
    zero block and keep ``present=False`` / a missing fact.  Channel blocks are
    concatenated in channel order into the target preference vector, whose
    length equals the candidate job feature length (``len(channels) * block_dim``).
    """
    channels = list(config["sampling"]["channels"])
    norm_eps = float(config["ranking"]["norm_eps"])
    block_dim = resolve_block_dim(graph, channels)
    node_by_id = {node["id"]: node for node in graph["nodes"] if isinstance(node, dict) and "id" in node}
    selected = sampling_record["neighbors"]

    channel_results: list[dict[str, Any]] = []
    blocks: list[np.ndarray] = []

    for block_index, edge_type in enumerate(channels):
        lo = block_index * block_dim
        hi = lo + block_dim
        items = [item for item in selected if item["edge_type"] == edge_type]

        if not items:
            zero_block = np.zeros(block_dim, dtype=np.float64)
            channel_results.append(
                {
                    "edge_type": edge_type,
                    "block_index": block_index,
                    "feature_slice": [lo, hi],
                    "present": False,
                    "count": 0,
                    "weight_sum": 0.0,
                    "mean": [0.0] * block_dim,
                    "missing_reason": "no_sampled_neighbor_of_type",
                }
            )
            blocks.append(zero_block)
            continue

        weights = np.array([float(item["sample_weight"]) for item in items], dtype=np.float64)
        feature_rows = np.array(
            [node_by_id[item["neighbor_id"]]["features"] for item in items],
            dtype=np.float64,
        )[:, lo:hi]
        weight_sum = float(weights.sum())
        mean_block = (weights[:, None] * feature_rows).sum(axis=0) / weight_sum

        channel_results.append(
            {
                "edge_type": edge_type,
                "block_index": block_index,
                "feature_slice": [lo, hi],
                "present": True,
                "count": len(items),
                "weight_sum": weight_sum,
                "mean": [float(value) for value in mean_block],
                "missing_reason": None,
            }
        )
        blocks.append(mean_block)

    preference = np.concatenate(blocks) if blocks else np.zeros(0, dtype=np.float64)
    norm = float(np.sqrt(float(preference @ preference)))
    degraded = norm < norm_eps

    return {
        "target_id": sampling_record["target_id"],
        "vector": [float(value) for value in preference],
        "norm": norm,
        "norm_eps": norm_eps,
        "degraded": degraded,
        "degrade_reason": "zero_or_tiny_preference_norm" if degraded else None,
        "block_dim": block_dim,
        "channels": channel_results,
    }
