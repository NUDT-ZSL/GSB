"""Depth capacity envelopes, audit ordering, and recommendation selection."""

from __future__ import annotations

from typing import Any

from .model import AssembledQueue
from .scheduler import gpu_shards


def capacity_envelope(
    queue: AssembledQueue,
    depth: int,
    gpu_count: int,
) -> dict[str, Any]:
    """Conservative worst-case occupancy for the declared depth.

    This is the largest occupancy over every contiguous depth-sized batch
    window, independent of the runtime cap guard. It prevents recommending a
    depth whose declared prefetch envelope cannot physically fit even though a
    shallower runtime peak might have been clipped at the cap.
    """

    batches = queue.batches
    if not batches:
        return {
            "declared_buffer_need_samples": 0,
            "declared_gpu_need_per_card_samples": 0,
        }
    window = min(depth, len(batches))
    max_buffer = 0
    max_gpu_per_card = 0
    for start in range(0, len(batches) - window + 1):
        selected = batches[start : start + window]
        buffer_need = sum(batch.sample_count for batch in selected)
        gpu_need = [0 for _ in range(gpu_count)]
        for batch in selected:
            shards = gpu_shards(batch.sample_count, gpu_count)
            for card, value in enumerate(shards):
                gpu_need[card] += value
        max_buffer = max(max_buffer, buffer_need)
        max_gpu_per_card = max(max_gpu_per_card, max(gpu_need))
    return {
        "declared_depth": depth,
        "window_batch_count": window,
        "declared_buffer_need_samples": max_buffer,
        "declared_gpu_need_per_card_samples": max_gpu_per_card,
    }


def evaluate_depths(
    queue: AssembledQueue,
    config: dict[str, Any],
    simulations: list[dict[str, Any]],
) -> dict[str, Any]:
    """Rank candidates and select the best capacity-feasible depth."""

    buffer_capacity = int(config["buffer_capacity_samples"])
    gpu_capacity = int(config["gpu_capacity_per_card_samples"])
    gpu_count = int(config["gpu_count"])
    candidates: list[dict[str, Any]] = []

    for simulation in simulations:
        depth = int(simulation["depth"])
        envelope = capacity_envelope(queue, depth, gpu_count)
        metrics = simulation["metrics"]
        declared_capacity_feasible = (
            envelope["declared_buffer_need_samples"] <= buffer_capacity
            and envelope["declared_gpu_need_per_card_samples"] <= gpu_capacity
        )
        candidates.append(
            {
                "depth": depth,
                "metrics": metrics,
                "capacity_envelope": envelope,
                "declared_capacity_feasible": declared_capacity_feasible,
                "capacity_feasibility_reasons": [
                    reason
                    for reason, failed in [
                        (
                            f"buffer: {envelope['declared_buffer_need_samples']} > "
                            f"{buffer_capacity}",
                            envelope["declared_buffer_need_samples"]
                            > buffer_capacity,
                        ),
                        (
                            f"gpu: {envelope['declared_gpu_need_per_card_samples']} > "
                            f"{gpu_capacity}",
                            envelope["declared_gpu_need_per_card_samples"]
                            > gpu_capacity,
                        ),
                    ]
                    if failed
                ],
            }
        )

    audit_ranking = sorted(
        candidates,
        key=lambda item: (
            -item["metrics"]["comm_idle_duration"],
            item["metrics"]["buffer_peak_samples"],
            item["metrics"]["gpu_peak_per_card_samples"],
            item["depth"],
        ),
    )
    for position, item in enumerate(audit_ranking, start=1):
        item["audit_order"] = position

    feasible = [
        item for item in candidates if item["declared_capacity_feasible"]
    ]
    if not feasible:
        raise RuntimeError("no depth fits the declared buffer and GPU envelopes")

    preference_ranking = sorted(
        feasible,
        key=lambda item: (
            item["metrics"]["comm_idle_duration"],
            item["metrics"]["total_idle_duration"],
            item["metrics"]["buffer_peak_samples"],
            item["metrics"]["gpu_peak_per_card_samples"],
            item["depth"],
        ),
    )
    for position, item in enumerate(preference_ranking, start=1):
        item["preference_order"] = position

    recommended = preference_ranking[0]
    for item in audit_ranking:
        position = item["audit_order"]
        explanation = (
            f"审计序第 {position} 位：按可行动通信空闲时长降序；"
            f"空闲={item['metrics']['comm_idle_duration']}，"
            f"缓冲峰值={item['metrics']['buffer_peak_samples']} "
            f"（同空闲时缓冲升序）。"
        )
        if not item["declared_capacity_feasible"]:
            explanation += (
                " 声明深度容量包络超限："
                + "; ".join(item["capacity_feasibility_reasons"])
                + "，不进入推荐候选。"
            )
        if item["depth"] == recommended["depth"]:
            explanation += " 该深度为可行候选中的推荐值。"
        item["audit_reason"] = explanation

    for item in preference_ranking:
        item["preference_reason"] = (
            f"推荐序第 {item['preference_order']} 位："
            f"通信空闲升序，空闲={item['metrics']['comm_idle_duration']}，"
            f"总空闲={item['metrics']['total_idle_duration']}，"
            f"缓冲峰值={item['metrics']['buffer_peak_samples']}。"
        )

    return {
        "recommended_depth": recommended["depth"],
        "recommendation_basis": (
            "先在声明深度容量包络不超过缓冲上限与每卡显存上限的候选中筛选，"
            "再按可行动通信空闲时长升序、总空闲升序、缓冲峰值升序、显存峰值升序、"
            "深度数值升序取首选。"
        ),
        "audit_order_basis": (
            "按需求给出的审查顺序：可行动通信空闲时长降序，"
            "同空闲按缓冲峰值升序；该顺序用于观察最差候选。"
        ),
        "audit_ranking": [
            {
                "depth": item["depth"],
                "comm_idle_duration": item["metrics"]["comm_idle_duration"],
                "comm_uncovered_duration": item["metrics"][
                    "comm_uncovered_duration"
                ],
                "capacity_idle_duration": item["metrics"][
                    "capacity_idle_duration"
                ],
                "arrival_idle_duration": item["metrics"][
                    "arrival_idle_duration"
                ],
                "drain_idle_duration": item["metrics"]["drain_idle_duration"],
                "buffer_peak_samples": item["metrics"]["buffer_peak_samples"],
                "gpu_peak_per_card_samples": item["metrics"][
                    "gpu_peak_per_card_samples"
                ],
                "declared_capacity_feasible": item[
                    "declared_capacity_feasible"
                ],
                "capacity_envelope": item["capacity_envelope"],
                "audit_order": item["audit_order"],
                "audit_reason": item["audit_reason"],
            }
            for item in audit_ranking
        ],
        "preference_ranking": [
            {
                "depth": item["depth"],
                "comm_idle_duration": item["metrics"]["comm_idle_duration"],
                "capacity_idle_duration": item["metrics"][
                    "capacity_idle_duration"
                ],
                "total_idle_duration": item["metrics"]["total_idle_duration"],
                "buffer_peak_samples": item["metrics"]["buffer_peak_samples"],
                "gpu_peak_per_card_samples": item["metrics"][
                    "gpu_peak_per_card_samples"
                ],
                "preference_order": item["preference_order"],
                "preference_reason": item["preference_reason"],
            }
            for item in preference_ranking
        ],
        "recommended_candidate": {
            "depth": recommended["depth"],
            "metrics": recommended["metrics"],
            "capacity_envelope": recommended["capacity_envelope"],
        },
        "all_candidates": candidates,
    }
