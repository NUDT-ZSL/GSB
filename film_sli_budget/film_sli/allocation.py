"""Budget reallocation to future batches."""

from __future__ import annotations

from typing import Any

from .windows import apportion_integer


def frame_type_history(batches: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    aggregates: dict[str, dict[str, Any]] = {}
    total_frames = 0
    total_failed = 0
    for batch in batches:
        frame_type = batch["frame_type"]
        item = aggregates.setdefault(
            frame_type,
            {
                "frame_type": frame_type,
                "frame_type_label": batch.get("frame_type_label") or frame_type,
                "observed_frames": 0,
                "failed_frames": 0,
                "batch_count": 0,
            },
        )
        item["observed_frames"] += int(batch["total_frames"])
        item["failed_frames"] += int(batch["failed_frames"])
        item["batch_count"] += 1
        total_frames += int(batch["total_frames"])
        total_failed += int(batch["failed_frames"])

    for item in aggregates.values():
        item["historical_failure_rate"] = (
            item["failed_frames"] / item["observed_frames"]
            if item["observed_frames"]
            else 0.0
        )
    global_rate = total_failed / total_frames if total_frames else 0.0
    aggregates["__GLOBAL__"] = {
        "frame_type": "__GLOBAL__",
        "frame_type_label": "全部帧型",
        "observed_frames": total_frames,
        "failed_frames": total_failed,
        "batch_count": len(batches),
        "historical_failure_rate": global_rate,
    }
    return aggregates


def _normalize_future_batches(raw_future: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_future, list):
        return []
    future: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_future):
        if not isinstance(raw, dict):
            continue
        batch_id = raw.get("batch_id") or raw.get("future_batch_id")
        remaining = raw.get(
            "remaining_unlaunched_frames",
            raw.get("remaining_frames", raw.get("unlaunched_frames")),
        )
        if not isinstance(batch_id, str) or not batch_id.strip():
            continue
        if not isinstance(remaining, int) or isinstance(remaining, bool) or remaining < 0:
            continue
        frame_type = str(raw.get("frame_type") or "unknown").strip() or "unknown"
        future.append(
            {
                "batch_id": batch_id.strip(),
                "frame_type": frame_type,
                "frame_type_label": str(raw.get("frame_type_label") or ""),
                "remaining_unlaunched_frames": int(remaining),
                "planned_start_time": raw.get("planned_start_time"),
                "priority_note": str(raw.get("priority_note") or ""),
                "source_index": index,
            }
        )
    return future


def build_allocation(
    future_batches_raw: list[dict[str, Any]],
    batches: list[dict[str, Any]],
    consumed_budget: int,
    quota: int,
) -> dict[str, Any]:
    remaining_budget = quota - consumed_budget
    if remaining_budget < 0:
        raise ValueError("ALLOCATION_CONSERVATION_FAILED: consumed budget exceeds quota")

    history = frame_type_history(batches)
    global_rate = history["__GLOBAL__"]["historical_failure_rate"]
    future_batches = _normalize_future_batches(future_batches_raw)

    if not future_batches:
        rows = [
            {
                "allocation_id": "ALLOC-RESERVE",
                "batch_id": "__UNALLOCATED_RESERVE__",
                "frame_type": "reserve",
                "frame_type_label": "未分配储备",
                "remaining_unlaunched_frames": 0,
                "historical_failure_rate": global_rate,
                "weight": float(remaining_budget),
                "raw_allocation": float(remaining_budget),
                "allocated_budget_frames": remaining_budget,
                "allocation_per_planned_frame": None,
                "note": "没有后续批次，剩余预算保留为储备",
            }
        ]
        allocated_total = remaining_budget
        type_summary = []
    else:
        weights: list[float] = []
        for batch in future_batches:
            type_history = history.get(batch["frame_type"])
            rate = (
                type_history["historical_failure_rate"]
                if type_history is not None
                else global_rate
            )
            batch["historical_failure_rate"] = rate
            batch["weight"] = float(batch["remaining_unlaunched_frames"]) * rate
            weights.append(batch["weight"])

        weight_sum = sum(weights)
        if weight_sum <= 0:
            weights = [float(batch["remaining_unlaunched_frames"]) for batch in future_batches]
            weight_sum = sum(weights)
            for batch, weight in zip(future_batches, weights):
                batch["weight"] = weight

        allocations = apportion_integer(remaining_budget, weights)
        rows = []
        for index, (batch, allocated) in enumerate(zip(future_batches, allocations)):
            raw_allocation = (
                remaining_budget * weights[index] / weight_sum if weight_sum > 0 else 0.0
            )
            rows.append(
                {
                    "allocation_id": f"ALLOC-{index + 1:03d}",
                    "batch_id": batch["batch_id"],
                    "frame_type": batch["frame_type"],
                    "frame_type_label": batch["frame_type_label"]
                    or batch["frame_type"],
                    "remaining_unlaunched_frames": batch["remaining_unlaunched_frames"],
                    "historical_failure_rate": batch["historical_failure_rate"],
                    "weight": round(batch["weight"], 6),
                    "raw_allocation": round(raw_allocation, 4),
                    "allocated_budget_frames": int(allocated),
                    "allocation_per_planned_frame": (
                        allocated / batch["remaining_unlaunched_frames"]
                        if batch["remaining_unlaunched_frames"] > 0
                        else None
                    ),
                    "note": batch["priority_note"],
                }
            )
        allocated_total = sum(row["allocated_budget_frames"] for row in rows)

    type_map: dict[str, dict[str, Any]] = {}
    for row in rows:
        item = type_map.setdefault(
            row["frame_type"],
            {
                "frame_type": row["frame_type"],
                "frame_type_label": row["frame_type_label"],
                "historical_failure_rate": row["historical_failure_rate"],
                "allocated_budget_frames": 0,
                "future_batch_count": 0,
            },
        )
        item["allocated_budget_frames"] += int(row["allocated_budget_frames"])
        item["future_batch_count"] += 1
    type_summary = sorted(
        type_map.values(), key=lambda item: (item["historical_failure_rate"], item["frame_type"])
    )
    type_monotonic_ok = all(
        left["allocated_budget_frames"] <= right["allocated_budget_frames"]
        for left, right in zip(type_summary, type_summary[1:])
    )

    conservation_ok = consumed_budget + allocated_total == quota
    return {
        "quota_failed_frames": quota,
        "consumed_budget": consumed_budget,
        "remaining_before_allocation": remaining_budget,
        "allocated_total": allocated_total,
        "rows": rows,
        "type_summary": type_summary,
        "type_rate_monotonic_ok": type_monotonic_ok,
        "conservation_ok": conservation_ok,
        "conservation_equation": (
            f"{consumed_budget} consumed + {allocated_total} allocated = "
            f"{consumed_budget + allocated_total} quota"
        ),
    }
