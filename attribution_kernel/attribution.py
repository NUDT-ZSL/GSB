"""Deterministic bottleneck attribution for one request."""

from __future__ import annotations

from typing import Any

from .health import intervals_overlap_request, overlap_ms


def attribute_request(
    request_result: dict[str, Any],
    degraded_intervals_by_edge: dict[str, list[dict[str, Any]]],
    policy: dict[str, Any],
) -> dict[str, Any]:
    status = request_result.get("status")
    request_start = int(request_result["arrival_ms"])
    request_end = int(request_result["end_ms"])
    request_duration = max(1, request_end - request_start)

    if status == "setup_failed":
        return {
            "attribution_status": "setup_failed_not_attributed",
            "quality_status": "build_failure",
            "primary_edge_id": None,
            "primary_direction": None,
            "primary_interval_ids": [],
            "score": 0.0,
            "ranking": [],
            "reason": "interruption occurred during connection setup; segment accounting is skipped",
        }

    overlap_weight = float(policy.get("overlap_weight", 0.6))
    drop_weight = float(policy.get("drop_weight", 0.4))
    weight_sum = overlap_weight + drop_weight
    if weight_sum <= 0:
        overlap_weight = drop_weight = 0.5
        weight_sum = 1.0
    overlap_weight /= weight_sum
    drop_weight /= weight_sum

    ranking: list[dict[str, Any]] = []
    for segment in request_result.get("segment_details", []):
        edge_id = str(segment["edge_id"])
        intervals = degraded_intervals_by_edge.get(edge_id, [])
        if not intervals:
            continue

        e2e_matches = intervals_overlap_request(request_start, request_end, intervals)
        e2e_overlap = sum(int(item["overlap_ms"]) for item in e2e_matches)
        if e2e_overlap <= 0:
            continue

        segment_start = int(segment.get("segment_start_ms", request_start))
        segment_end = int(segment.get("segment_end_ms", request_end))
        segment_matches = intervals_overlap_request(segment_start, segment_end, intervals)
        segment_overlap = sum(int(item["overlap_ms"]) for item in segment_matches)

        payload = max(1, int(segment.get("payload_bytes", 0)))
        dropped = max(0, int(segment.get("dropped_bytes", 0)))
        drop_ratio = min(1.0, dropped / payload)
        overlap_ratio = min(1.0, e2e_overlap / request_duration)
        score = overlap_weight * overlap_ratio + drop_weight * drop_ratio

        ranking.append(
            {
                "edge_id": edge_id,
                "edge_order": int(segment["edge_order"]),
                "direction": segment["direction"],
                "source": segment["source"],
                "target": segment["target"],
                "e2e_overlap_ms": e2e_overlap,
                "segment_overlap_ms": segment_overlap,
                "overlap_ratio": round(overlap_ratio, 9),
                "dropped_bytes": dropped,
                "payload_bytes": int(segment.get("payload_bytes", 0)),
                "drop_ratio": round(drop_ratio, 9),
                "latency_ms": int(segment["latency_ms"]),
                "base_latency_ms": float(segment.get("base_latency_ms", 0.0)),
                "score": round(score, 9),
                "score_breakdown": {
                    "overlap_weight": round(overlap_weight, 6),
                    "drop_weight": round(drop_weight, 6),
                    "overlap_component": round(overlap_weight * overlap_ratio, 9),
                    "drop_component": round(drop_weight * drop_ratio, 9),
                },
                "degraded_interval_ids": [item["interval_id"] for item in e2e_matches],
                "degraded_intervals": [
                    {
                        "interval_id": item["interval_id"],
                        "start_ms": item["start_ms"],
                        "end_ms": item["end_ms"],
                        "overlap_ms": item["overlap_ms"],
                        "mean_health": item.get("mean_health"),
                    }
                    for item in e2e_matches
                ],
            }
        )

    ranking.sort(
        key=lambda candidate: (
            -candidate["score"],
            -candidate["e2e_overlap_ms"],
            -candidate["dropped_bytes"],
            -candidate["latency_ms"],
            candidate["edge_order"],
            candidate["edge_id"],
        )
    )

    if not ranking:
        return {
            "attribution_status": "unattributed",
            "quality_status": "no_degraded_interval_overlap",
            "primary_edge_id": None,
            "primary_direction": None,
            "primary_interval_ids": [],
            "score": 0.0,
            "ranking": [],
            "reason": "request interval does not overlap any health-degraded segment interval",
        }

    primary = ranking[0]
    return {
        "attribution_status": "attributed",
        "quality_status": "degraded",
        "primary_edge_id": primary["edge_id"],
        "primary_direction": primary["direction"],
        "primary_node_sequence": [primary["source"], primary["target"]],
        "primary_interval_ids": primary["degraded_interval_ids"],
        "score": primary["score"],
        "ranking": ranking,
        "reason": (
            f"unique weighted bottleneck is {primary['edge_id']} "
            f"({primary['direction']}); score={primary['score']:.6f}"
        ),
    }


def edge_has_degraded_interval(
    edge_id: str, degraded_intervals_by_edge: dict[str, list[dict[str, Any]]]
) -> bool:
    return bool(degraded_intervals_by_edge.get(edge_id))
