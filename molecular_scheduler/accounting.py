from __future__ import annotations

from typing import Any

import numpy as np

from .capacity import EPS, _segment_loads
from .models import Assignment, NodeProfile

ACCOUNTED_STATUSES = {
    "scheduled",
    "running",
    "completed",
    "failed",
    "preempted",
    "node_failed",
}


def is_accounted(assignment: Assignment) -> bool:
    return assignment.status in ACCOUNTED_STATUSES and assignment.end_time > assignment.start_time + EPS


def _accumulate(boundaries: np.ndarray, assignments: list[Assignment], amount_name: str) -> np.ndarray:
    delta = np.zeros(len(boundaries), dtype=np.float64)
    for assignment in assignments:
        amount = float(getattr(assignment, amount_name))
        if amount == 0.0:
            continue
        start_index = int(np.searchsorted(boundaries, assignment.start_time, side="left"))
        end_index = int(np.searchsorted(boundaries, assignment.end_time, side="left"))
        if 0 <= start_index < len(delta):
            delta[start_index] += amount
        if 0 <= end_index < len(delta):
            delta[end_index] -= amount
    return np.cumsum(delta[:-1], dtype=np.float64)


def find_capacity_violations(nodes: list[NodeProfile], assignments: list[Assignment]) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    accounted = [assignment for assignment in assignments if is_accounted(assignment)]
    for node in nodes:
        node_assignments = [assignment for assignment in accounted if assignment.node_id == node.node_id]
        if not node_assignments:
            continue
        horizon = max([0.0] + [assignment.end_time for assignment in node_assignments])
        segments = _segment_loads(node_assignments, node.node_id, 0.0, horizon)
        checks = [
            ("cpu_cores", "cpu", node.cpu_cores, "CPU 核数"),
            ("memory_mb", "memory_mb", node.memory_mb, "内存 MB"),
            ("gpu_memory_mb", "gpu_memory_mb", node.gpu_memory_mb, "GPU 显存 MB"),
        ]
        for segment in segments:
            for output_key, load_key, capacity, label in checks:
                allocated = float(segment[load_key])
                if allocated > capacity + 1e-6:
                    violations.append(
                        {
                            "node_id": node.node_id,
                            "interval_start": segment["start"],
                            "interval_end": segment["end"],
                            "capacity_item": output_key,
                            "capacity_item_label": label,
                            "allocated": round(allocated, 6),
                            "capacity": round(float(capacity), 6),
                            "excess": round(allocated - capacity, 6),
                            "job_ids": segment["job_ids"],
                        }
                    )
    return violations


def build_node_ledger(
    nodes: list[NodeProfile],
    assignments: list[Assignment],
    horizon: float | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    accounted = [assignment for assignment in assignments if is_accounted(assignment)]
    all_violations = find_capacity_violations(nodes, assignments)
    node_ledgers: list[dict[str, Any]] = []

    for node in nodes:
        node_assignments = [assignment for assignment in accounted if assignment.node_id == node.node_id]
        maximum_end = max([0.0] + [assignment.end_time for assignment in node_assignments])
        ledger_horizon = float(horizon) if horizon is not None else maximum_end
        ledger_horizon = max(ledger_horizon, maximum_end, 0.0)
        boundary_values = {0.0, float(ledger_horizon)}
        for assignment in node_assignments:
            boundary_values.add(float(assignment.start_time))
            boundary_values.add(float(assignment.end_time))
        boundaries = np.asarray(sorted(boundary_values), dtype=np.float64)

        cpu_load = _accumulate(boundaries, node_assignments, "cpu_cores")
        memory_load = _accumulate(boundaries, node_assignments, "memory_mb")
        storage_load = _accumulate(boundaries, node_assignments, "storage_mb")
        gpu_memory_load = _accumulate(boundaries, node_assignments, "gpu_memory_mb")
        gpu_count_load = _accumulate(boundaries, node_assignments, "gpu_count")

        raw_segments: list[dict[str, Any]] = []
        for index in range(len(boundaries) - 1):
            start = float(boundaries[index])
            end = float(boundaries[index + 1])
            if end <= start + EPS:
                continue
            cpu_allocated = round(float(cpu_load[index]), 6)
            memory_allocated = round(float(memory_load[index]), 6)
            storage_allocated = round(float(storage_load[index]), 6)
            gpu_memory_allocated = round(float(gpu_memory_load[index]), 6)
            gpu_count_allocated = round(float(gpu_count_load[index]), 6)
            raw_segments.append(
                {
                    "interval_start": start,
                    "interval_end": end,
                    "cpu_allocated": cpu_allocated,
                    "cpu_free": round(max(0.0, node.cpu_cores - cpu_allocated), 6),
                    "memory_allocated_mb": memory_allocated,
                    "memory_free_mb": round(max(0.0, node.memory_mb - memory_allocated), 6),
                    "storage_allocated_mb": storage_allocated,
                    "storage_free_mb": round(max(0.0, node.storage_mb - storage_allocated), 6),
                    "gpu_memory_allocated_mb": gpu_memory_allocated,
                    "gpu_memory_free_mb": round(max(0.0, node.gpu_memory_mb - gpu_memory_allocated), 6),
                    "gpu_count_allocated": int(round(gpu_count_allocated)),
                    "gpu_count_free": max(0, node.gpu_count - int(round(gpu_count_allocated))),
                }
            )

        merged_segments: list[dict[str, Any]] = []
        resource_keys = (
            "cpu_allocated",
            "memory_allocated_mb",
            "storage_allocated_mb",
            "gpu_memory_allocated_mb",
            "gpu_count_allocated",
        )
        for segment in raw_segments:
            key = tuple(segment[name] for name in resource_keys)
            if (
                merged_segments
                and tuple(merged_segments[-1][name] for name in resource_keys) == key
                and abs(merged_segments[-1]["interval_end"] - segment["interval_start"]) <= 1e-6
            ):
                merged_segments[-1]["interval_end"] = segment["interval_end"]
            else:
                merged_segments.append(dict(segment))

        node_violations = [violation for violation in all_violations if violation["node_id"] == node.node_id]
        node_ledgers.append(
            {
                "node_id": node.node_id,
                "capacity": {
                    "cpu_cores": node.cpu_cores,
                    "memory_mb": node.memory_mb,
                    "storage_mb": node.storage_mb,
                    "gpu_count": node.gpu_count,
                    "gpu_memory_mb": node.gpu_memory_mb,
                    "gpu_devices": [device.to_dict() for device in node.gpu_devices],
                },
                "segments": merged_segments,
                "peak": {
                    "cpu_cores": round(float(np.max(cpu_load, initial=0.0)), 6) if len(cpu_load) else 0.0,
                    "memory_mb": round(float(np.max(memory_load, initial=0.0)), 6) if len(memory_load) else 0.0,
                    "storage_mb": round(float(np.max(storage_load, initial=0.0)), 6) if len(storage_load) else 0.0,
                    "gpu_memory_mb": round(float(np.max(gpu_memory_load, initial=0.0)), 6) if len(gpu_memory_load) else 0.0,
                    "gpu_count": int(round(float(np.max(gpu_count_load, initial=0.0)))) if len(gpu_count_load) else 0,
                },
                "violations": node_violations,
            }
        )
    return node_ledgers, all_violations
