"""Degree-bucketed deterministic neighbour sampling for target jobs.

Sampling universe for a target job ``t`` (typed association records along the
heterogeneous graph's meta-paths):

* ``job_skill`` edges incident to ``t``            -> direct skill neighbours;
* ``resume_skill`` edges attached to a direct skill -> resume neighbours
  (job -- skill -- resume evidence chain);
* ``skill_skill`` edges attached to a direct skill  -> related skill neighbours
  (job -- skill -- skill co-association).

Each pool item keeps the concrete edge id and the sampled neighbour node, so the
result is fully traceable.  Neighbours are bucketed by the neighbour node's
full-graph degree into power intervals.  Hot buckets get a multiplicative
down-weight ``1 / (1 + lambda * bucket_index)`` and the fixed budget K is
allocated across buckets by largest-remainder proportional quota with capacity
caps and redistribution.  Within a bucket items are picked by deterministic
weight priority (ties broken by edge id / neighbour id).  The whole procedure
is a pure function of the graph and config: no global RNG state, so repeated
runs and sharded runs are byte-for-byte reproducible.
"""

from __future__ import annotations

import math
from collections import Counter
from typing import Any

from .buckets import bucket_discount, degree_bucket

CANONICAL_ITEM_KEY = ("channel", "edge_type", "edge_id", "neighbor_id")


def _other_endpoint(edge: dict[str, Any], anchor: str) -> str | None:
    if edge.get("source") == anchor:
        return edge.get("target")
    if edge.get("target") == anchor:
        return edge.get("source")
    return None


def _marker(code: str, message: str, **details: Any) -> dict[str, Any]:
    return {"code": code, "message": message, **details}


def build_pool(
    graph: dict[str, Any],
    target_id: str,
    channels: list[str],
    downweight: float,
) -> list[dict[str, Any]]:
    """Build the deterministically ordered typed association pool for a target."""
    node_by_id = {node["id"]: node for node in graph["nodes"] if isinstance(node, dict) and "id" in node}
    degree_decl = graph.get("degree_decl", {})
    channel_of = {edge_type: index for index, edge_type in enumerate(channels)}

    items: dict[tuple[str, str], dict[str, Any]] = {}

    def add_item(edge: dict[str, Any], neighbor_id: str) -> None:
        edge_type = edge.get("type")
        if edge_type not in channel_of:
            return
        if neighbor_id not in node_by_id:
            return
        key = (edge["id"], neighbor_id)
        if key in items:
            return
        degree = int(degree_decl.get(neighbor_id, 0) or 0)
        bucket_info = degree_bucket(degree)
        discount = bucket_discount(bucket_info["bucket_index"], downweight)
        edge_weight = float(edge.get("weight", 1.0))
        items[key] = {
            "item_id": f"{edge['id']}::{neighbor_id}",
            "edge_id": edge["id"],
            "edge_type": edge_type,
            "channel": channel_of[edge_type],
            "edge_source": edge.get("source"),
            "edge_target": edge.get("target"),
            "neighbor_id": neighbor_id,
            "neighbor_type": node_by_id[neighbor_id].get("type"),
            "degree": degree,
            "bucket_index": bucket_info["bucket_index"],
            "bucket": bucket_info["bucket"],
            "bucket_range": bucket_info["range"],
            "bucket_range_label": bucket_info["range_label"],
            "edge_weight": edge_weight,
            "bucket_discount": round(discount, 12),
            "sample_weight": edge_weight * discount,
            "selected": False,
        }

    direct_skills: set[str] = set()
    for edge in graph["edges"]:
        if not isinstance(edge, dict):
            continue
        if edge.get("type") == "job_skill" and (
            edge.get("source") == target_id or edge.get("target") == target_id
        ):
            other = _other_endpoint(edge, target_id)
            if other is not None and node_by_id.get(other, {}).get("type") == "skill":
                direct_skills.add(other)
                add_item(edge, other)

    for edge in graph["edges"]:
        if not isinstance(edge, dict) or edge.get("type") != "resume_skill":
            continue
        for anchor in (edge.get("source"), edge.get("target")):
            if anchor in direct_skills:
                other = _other_endpoint(edge, anchor)
                if other is not None and node_by_id.get(other, {}).get("type") == "resume":
                    add_item(edge, other)
                break

    for edge in graph["edges"]:
        if not isinstance(edge, dict) or edge.get("type") != "skill_skill":
            continue
        for anchor in (edge.get("source"), edge.get("target")):
            if anchor in direct_skills:
                other = _other_endpoint(edge, anchor)
                if other is not None and node_by_id.get(other, {}).get("type") == "skill":
                    add_item(edge, other)

    pool = list(items.values())
    pool.sort(key=lambda item: tuple(item[key] for key in CANONICAL_ITEM_KEY))
    return pool


def largest_remainder_allocations(weights: dict[Any, float], slots: int) -> dict[Any, int]:
    """Allocate ``slots`` integer seats proportionally to positive ``weights``.

    Uses floor quotas plus largest fractional remainders; ties resolve by the
    string/orderable key for full determinism.
    """
    keys = list(weights.keys())
    total = sum(float(weights[key]) for key in keys)
    if total <= 0:
        raise ValueError("cannot allocate quotas with non-positive total weight")
    raw = {key: slots * float(weights[key]) / total for key in keys}
    alloc = {key: int(math.floor(raw[key])) for key in keys}
    remaining = slots - sum(alloc.values())
    remainder_order = sorted(keys, key=lambda key: (-(raw[key] - math.floor(raw[key])), str(key)))
    for key in remainder_order[:remaining]:
        alloc[key] += 1
    return alloc


def allocate_bucket_quotas(
    bucket_items: dict[Any, list[dict[str, Any]]],
    budget: int,
) -> dict[Any, int]:
    """Allocate ``budget`` slots across buckets with per-bucket item caps.

    Proportional largest-remainder quotas are capped at the bucket's candidate
    count; overflow is redistributed among uncapped buckets until every quota is
 within capacity or the total capacity is exhausted.
    """
    counts = {bucket: len(items) for bucket, items in bucket_items.items()}
    weights = {bucket: sum(float(item["sample_weight"]) for item in items) for bucket, items in bucket_items.items()}
    quotas = largest_remainder_allocations(weights, budget)
    fixed: set[Any] = set()
    while True:
        overflow = {bucket: quotas[bucket] - counts[bucket] for bucket in quotas if quotas[bucket] > counts[bucket]}
        if not overflow:
            break
        excess = 0
        for bucket, over in overflow.items():
            quotas[bucket] = counts[bucket]
            fixed.add(bucket)
            excess += over
        free = [bucket for bucket in quotas if bucket not in fixed]
        if not free:
            break
        redistribution = largest_remainder_allocations({bucket: weights[bucket] for bucket in free}, excess)
        for bucket, seats in redistribution.items():
            quotas[bucket] += seats
    return quotas


def _canonical_sort(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda item: tuple(item[key] for key in CANONICAL_ITEM_KEY))


def sample_for_target(graph: dict[str, Any], target_id: str, config: dict[str, Any]) -> dict[str, Any]:
    """Produce the reviewable sampling record for one target job."""
    sampling_cfg = config["sampling"]
    budget = int(sampling_cfg["budget"])
    downweight = float(sampling_cfg.get("downweight", 1.0))
    channels = list(sampling_cfg["channels"])

    pool = build_pool(graph, target_id, channels, downweight)
    pool_size = len(pool)

    bucket_groups: dict[Any, list[dict[str, Any]]] = {}
    for item in pool:
        bucket_groups.setdefault(item["bucket_index"], []).append(item)

    max_bucket_candidates = max((len(group) for group in bucket_groups.values()), default=0)
    max_neighbor_degree = max((item["degree"] for item in pool), default=0)
    markers: list[dict[str, Any]] = []

    selected: list[dict[str, Any]] = []
    status: str
    quotas: dict[Any, int] = {}

    if pool_size == 0:
        status = "empty"
        markers.append(
            _marker(
                "EMPTY_NEIGHBORHOOD",
                f"target '{target_id}' has no typed association neighbours; fixed budget {budget} unfilled",
                target_id=target_id,
                budget=budget,
                pool_size=0,
                gap=budget,
                reason="empty_neighborhood",
            )
        )
    elif pool_size <= budget:
        status = "full_pool"
        selected = list(pool)
        gap = budget - pool_size
        for item in selected:
            item["selected"] = True
            item["selection_mode"] = "all_candidates_within_budget"
        if gap > 0:
            markers.append(
                _marker(
                    "BUDGET_SHORTFALL",
                    f"target '{target_id}' has {pool_size} candidates but budget is {budget}; "
                    f"missing {gap} fixed-length slots",
                    target_id=target_id,
                    budget=budget,
                    pool_size=pool_size,
                    selected_count=pool_size,
                    gap=gap,
                    reason="pool_size_below_budget",
                )
            )
    else:
        status = "bucket_quota"
        quotas = allocate_bucket_quotas(bucket_groups, budget)
        for bucket_index in sorted(bucket_groups, key=lambda key: (key is None, key)):
            group = bucket_groups[bucket_index]
            quota = int(quotas.get(bucket_index, 0))
            ranked = sorted(
                group,
                key=lambda item: (-float(item["sample_weight"]), item["edge_id"], item["neighbor_id"]),
            )
            for rank, item in enumerate(ranked[:quota], start=1):
                item["selected"] = True
                item["selection_mode"] = "bucket_quota"
                item["within_bucket_rank"] = rank
                item["bucket_quota"] = quota
                selected.append(item)
        selected = _canonical_sort(selected)
        if budget < max_bucket_candidates:
            markers.append(
                _marker(
                    "BUDGET_BELOW_MAX_DEGREE_SCALE",
                    f"target '{target_id}' budget {budget} is smaller than the {max_bucket_candidates}-item "
                    f"candidate scale of its largest degree bucket; down-weighted quotas prevent hot-bucket "
                    f"monopoly",
                    target_id=target_id,
                    budget=budget,
                    max_bucket_candidate_count=max_bucket_candidates,
                    max_neighbor_degree=max_neighbor_degree,
                    reason="budget_smaller_than_hot_bucket_candidate_scale",
                )
            )

    selected_count = len(selected)
    gap = budget - selected_count

    selected_type_counts = Counter(item["edge_type"] for item in selected)
    pool_type_counts = Counter(item["edge_type"] for item in pool)
    for edge_type in channels:
        if selected_type_counts.get(edge_type, 0) == 0:
            markers.append(
                _marker(
                    "TYPE_MISSING_AFTER_SAMPLING",
                    f"target '{target_id}' has 0 sampled neighbours of edge type '{edge_type}' "
                    f"(pool count {pool_type_counts.get(edge_type, 0)}); zero block placeholder used",
                    target_id=target_id,
                    edge_type=edge_type,
                    pool_count=pool_type_counts.get(edge_type, 0),
                    selected_count=0,
                    reason="no_sampled_neighbor_of_type",
                )
            )

    bucket_summary = []
    for bucket_index in sorted(bucket_groups, key=lambda key: (key is None, key)):
        group = bucket_groups[bucket_index]
        first = group[0]
        bucket_summary.append(
            {
                "bucket_index": bucket_index,
                "bucket": first["bucket"],
                "range": first["bucket_range"],
                "range_label": first["bucket_range_label"],
                "pool_count": len(group),
                "bucket_weight": round(sum(float(item["sample_weight"]) for item in group), 12),
                "quota": int(quotas.get(bucket_index, len(group) if status == "full_pool" else 0)),
                "selected_count": sum(1 for item in group if item["selected"]),
                "discount": first["bucket_discount"],
            }
        )

    return {
        "target_id": target_id,
        "budget": budget,
        "downweight": downweight,
        "status": status,
        "pool_size": pool_size,
        "selected_count": selected_count,
        "gap": gap,
        "max_neighbor_degree": max_neighbor_degree,
        "max_bucket_candidate_count": max_bucket_candidates,
        "bucket_summary": bucket_summary,
        "markers": markers,
        "neighbors": selected,
        "pool_items": pool,
        "selected_item_ids": [item["item_id"] for item in selected],
    }
