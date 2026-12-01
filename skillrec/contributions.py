"""Additive per-neighbour contribution ledger for every candidate score.

The decomposition is exact by construction.  With channel ``c`` weighted mean
``mu_c = sum_i (q_i / Q_c) * x_i`` and block-aligned candidate block ``f_c``::

    score(t, j) = p_hat . f_hat_j
                = sum_c sum_i [ (q_i / Q_c) * (x_{i,c} . f_{j,c}) / (||p|| * ||f_j||) ]

so each sampled neighbour's ``contribution`` is a non-negative/negative scalar
(features may carry signed statistics) whose sum equals the candidate score up
to floating-point tolerance.  Degraded norms force every contribution to 0 and
carry the degradation flag instead of producing anomalous values.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np


def build_contributions(
    graph: dict[str, Any],
    sampling_record: dict[str, Any],
    preference: dict[str, Any],
    ranking: list[dict[str, Any]],
    rank_context: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    tol = float(config["ranking"]["contrib_tol"])
    norm_eps = float(config["ranking"]["norm_eps"])
    node_by_id = {node["id"]: node for node in graph["nodes"] if isinstance(node, dict) and "id" in node}

    pref_norm = float(preference["norm"])
    pref_degraded = bool(preference["degraded"])
    channel_by_type = {channel["edge_type"]: channel for channel in preference["channels"]}

    candidate_blocks: list[dict[str, Any]] = []

    for entry in ranking:
        candidate_id = entry["candidate_id"]
        score = float(entry["score"])
        candidate_norm = float(rank_context["candidate_norm"][candidate_id])
        candidate_degenerate = bool(rank_context["candidate_degenerate"][candidate_id])
        features = np.array(node_by_id[candidate_id]["features"], dtype=np.float64)

        records: list[dict[str, Any]] = []
        for item in sampling_record["neighbors"]:
            edge_type = item["edge_type"]
            channel = channel_by_type[edge_type]
            lo, hi = channel["feature_slice"]
            weight = float(item["sample_weight"])
            weight_sum = float(channel["weight_sum"])
            neighbor_features = np.array(
                node_by_id[item["neighbor_id"]]["features"], dtype=np.float64
            )[lo:hi]
            candidate_block = features[lo:hi]

            share = weight / weight_sum if weight_sum > 0 else 0.0
            norms_valid = (
                not pref_degraded
                and not candidate_degenerate
                and pref_norm >= norm_eps
                and candidate_norm >= norm_eps
                and weight_sum > 0
            )
            if norms_valid:
                contribution = share * float(neighbor_features @ candidate_block) / (pref_norm * candidate_norm)
                status = "ok"
            else:
                contribution = 0.0
                status = "zero_due_to_degraded_norm" if (pref_degraded or candidate_degenerate) else "zero_invalid_norm"

            records.append(
                {
                    "item_id": item["item_id"],
                    "neighbor_id": item["neighbor_id"],
                    "neighbor_type": item["neighbor_type"],
                    "edge_id": item["edge_id"],
                    "edge_type": edge_type,
                    "channel_block_index": item["channel"],
                    "degree": item["degree"],
                    "bucket": item["bucket"],
                    "bucket_index": item["bucket_index"],
                    "bucket_range_label": item["bucket_range_label"],
                    "edge_weight": item["edge_weight"],
                    "bucket_discount": item["bucket_discount"],
                    "sample_weight": item["sample_weight"],
                    "channel_weight_sum": weight_sum,
                    "weight_share_in_channel": share,
                    "used_feature_slice": [lo, hi],
                    "contribution": float(contribution),
                    "status": status,
                    "degraded": pref_degraded or candidate_degenerate,
                }
            )

        contribution_sum = math.fsum(record["contribution"] for record in records)
        absolute_error = abs(contribution_sum - score)
        tolerance_bound = tol * max(1.0, abs(score))
        explainable = absolute_error <= tolerance_bound

        candidate_blocks.append(
            {
                "candidate_id": candidate_id,
                "rank": entry["rank"],
                "score": score,
                "contribution_sum": contribution_sum,
                "contribution_abs_error": absolute_error,
                "contribution_tolerance": tol,
                "explainable": explainable,
                "degraded": pref_degraded or candidate_degenerate,
                "tie_group": entry["tie_group"],
                "neighbor_contributions": records,
            }
        )

    return {
        "target_id": sampling_record["target_id"],
        "preference_degraded": pref_degraded,
        "preference_norm": pref_norm,
        "tolerance": tol,
        "candidates": candidate_blocks,
    }
