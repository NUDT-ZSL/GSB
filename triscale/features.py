"""Task feature extraction shared by cost and anomaly models."""

from __future__ import annotations

from typing import Any


COST_FEATURE_NAMES: tuple[str, ...] = (
    "indegree",
    "downstream_size",
    "declared_cpu_cores",
    "declared_gpu_memory_mb",
    "declared_host_memory_mb",
    "gpu_per_cpu",
    "host_per_gpu",
    "declared_gpu_to_peak_ratio",
    "declared_host_to_peak_ratio",
    "declared_cpu_per_matrix_dim",
    "history_duration_p50_ms",
    "history_gpu_memory_p50_mb",
    "history_gpu_memory_p90_mb",
    "history_host_memory_p90_mb",
    "history_exception_count_total",
    "history_nonfinite_runs",
    "matrix_size",
    "matrix_work_proxy",
    "condition_difficulty",
)


def _percentile(values: list[float], percentile: float) -> float:
    ordered = sorted(float(value) for value in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * percentile / 100.0
    lower = int(position)
    upper = min(lower + 1, len(ordered) - 1)
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def downstream_sizes(tasks: list[dict[str, Any]]) -> dict[str, int]:
    positions = {task["task_id"]: index for index, task in enumerate(tasks)}
    children: list[list[int]] = [[] for _ in tasks]
    for index, task in enumerate(tasks):
        for dependency in task["dependencies"]:
            children[positions[dependency]].append(index)

    descendants: list[set[int]] = [set() for _ in tasks]
    for index in range(len(tasks) - 1, -1, -1):
        reachable: set[int] = set()
        for child in children[index]:
            reachable.add(child)
            reachable.update(descendants[child])
        descendants[index] = reachable
    return {
        task["task_id"]: len(descendants[index])
        for index, task in enumerate(tasks)
    }


def extract_features(tasks: list[dict[str, Any]]) -> list[dict[str, float]]:
    """Extract graph, declaration, history, and matrix features per task."""

    downstream = downstream_sizes(tasks)
    features: list[dict[str, float]] = []
    for task in tasks:
        declared = task["declared"]
        history = task["history"]
        system = task["system"]
        durations = history["durations_ms"]
        gpu_memory = history["peak_gpu_memory_mb"]
        host_memory = history["peak_host_memory_mb"]
        exceptions = history["floating_exception_counts"]
        nonfinite = history["nonfinite_runs"]
        matrix_size = int(system["matrix_size"])

        cpu = float(declared["cpu_cores"])
        gpu = float(declared["gpu_memory_mb"])
        host = float(declared["host_memory_mb"])
        gpu_p50 = _percentile(gpu_memory, 50.0)
        host_p50 = _percentile(host_memory, 50.0)
        row = {
            "indegree": float(len(task["dependencies"])),
            "downstream_size": float(downstream[task["task_id"]]),
            "declared_cpu_cores": cpu,
            "declared_gpu_memory_mb": gpu,
            "declared_host_memory_mb": host,
            "gpu_per_cpu": gpu / max(cpu, 1e-12),
            "host_per_gpu": host / max(gpu, 1e-12),
            "declared_gpu_to_peak_ratio": gpu / max(gpu_p50, 1e-12),
            "declared_host_to_peak_ratio": host / max(host_p50, 1e-12),
            "declared_cpu_per_matrix_dim": cpu / max(float(matrix_size), 1.0),
            "history_duration_p50_ms": _percentile(durations, 50.0),
            "history_duration_p90_ms": _percentile(durations, 90.0),
            "history_gpu_memory_p50_mb": _percentile(gpu_memory, 50.0),
            "history_gpu_memory_p90_mb": _percentile(gpu_memory, 90.0),
            "history_host_memory_p90_mb": _percentile(host_memory, 90.0),
            "history_exception_count_total": float(sum(exceptions)),
            "history_exception_count_max": float(max(exceptions)),
            "history_nonfinite_runs": float(sum(nonfinite)),
            "matrix_size": float(matrix_size),
            "matrix_work_proxy": float(matrix_size * matrix_size),
            "condition_difficulty": float(system["condition_difficulty"]),
        }
        features.append(row)
    return features
