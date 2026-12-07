from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .models import Assignment, JobProfile, NodeProfile
from .units import gpu_model_key

EPS = 1e-7


@dataclass
class Window:
    start_time: float
    end_time: float
    gpu_ids: list[str]
    peak_cpu: float
    peak_memory_mb: float
    peak_storage_mb: float


@dataclass
class NodeAttempt:
    node_id: str
    ok: bool
    bottleneck: str | None = None
    requested: float | None = None
    capacity: float | None = None
    message: str | None = None


@dataclass
class BestWindow:
    node: NodeProfile | None
    window: Window | None
    rank: tuple[Any, ...] = field(default_factory=tuple)
    attempts: list[NodeAttempt] = field(default_factory=list)


def models_match(job_models: list[str], device_model: str) -> bool:
    if not job_models:
        return True
    device_key = gpu_model_key(device_model)
    for model in job_models:
        wanted = gpu_model_key(model)
        if not wanted:
            continue
        if wanted == device_key or wanted in device_key or device_key in wanted:
            return True
    return False


def compatible_gpu_devices(job: JobProfile, node: NodeProfile) -> list:
    return [
        device
        for device in node.gpu_devices
        if models_match(job.gpu_models, device.model)
        and (job.gpu_memory_mb <= 0 or device.memory_mb + EPS >= job.gpu_memory_mb)
    ]


def select_gpu_devices(job: JobProfile, node: NodeProfile, unavailable: set[str] | None = None) -> list:
    unavailable = unavailable or set()
    candidates = [device for device in compatible_gpu_devices(job, node) if device.gpu_id not in unavailable]
    required_memory = job.gpu_memory_mb if job.gpu_memory_mb > 0 else 0.0
    candidates.sort(
        key=lambda device: (
            max(0.0, device.memory_mb - required_memory),
            device.memory_mb,
            gpu_model_key(device.model),
            device.gpu_id,
        )
    )
    if len(candidates) < job.gpu_count:
        return []
    return candidates[: job.gpu_count]


def static_job_fits_node(job: JobProfile, node: NodeProfile) -> bool:
    if job.cpu_cores > node.cpu_cores + EPS:
        return False
    if job.memory_mb > node.memory_mb + EPS:
        return False
    if job.storage_mb > node.storage_mb + EPS:
        return False
    if job.gpu_count > 0 and len(compatible_gpu_devices(job, node)) < job.gpu_count:
        return False
    return True


def validate_fleet_capacity(jobs: list[JobProfile], nodes: list[NodeProfile], issues: list[Any]) -> None:
    from .errors import ValidationIssue

    if not nodes:
        issues.append(ValidationIssue(code="NO_NODES_AVAILABLE", message="节点声明为空，无法生成调度方案", severity="error", field_name="nodes"))
        return
    max_cpu = max(node.cpu_cores for node in nodes)
    max_memory = max(node.memory_mb for node in nodes)
    max_storage = max(node.storage_mb for node in nodes)
    for job in jobs:
        if any(static_job_fits_node(job, node) for node in nodes):
            continue
        if job.cpu_cores > max_cpu + EPS:
            issues.append(
                ValidationIssue(
                    code="JOB_CPU_EXCEEDS_NODE_TOTAL",
                    message=f"作业 {job.job_id} 请求 {job.cpu_cores:g} 核，超过节点最大 CPU 容量 {max_cpu:g} 核",
                    job_id=job.job_id,
                    field_name="cpu_cores",
                    detail={"requested": job.cpu_cores, "node_total_max": max_cpu},
                )
            )
        if job.memory_mb > max_memory + EPS:
            issues.append(
                ValidationIssue(
                    code="JOB_MEMORY_EXCEEDS_NODE_TOTAL",
                    message=f"作业 {job.job_id} 请求 {job.memory_mb:g} MB 内存，超过节点最大内存 {max_memory:g} MB",
                    job_id=job.job_id,
                    field_name="memory_mb",
                    detail={"requested_mb": job.memory_mb, "node_total_max_mb": max_memory},
                )
            )
        if job.storage_mb > max_storage + EPS:
            issues.append(
                ValidationIssue(
                    code="JOB_STORAGE_EXCEEDS_NODE_TOTAL",
                    message=f"作业 {job.job_id} 请求 {job.storage_mb:g} MB 暂存，超过节点最大本地暂存 {max_storage:g} MB",
                    job_id=job.job_id,
                    field_name="storage_mb",
                    detail={"requested_mb": job.storage_mb, "node_total_max_mb": max_storage},
                )
            )
        if job.gpu_count > 0:
            matching_model_nodes = [
                node
                for node in nodes
                if any(models_match(job.gpu_models, device.model) for device in node.gpu_devices)
            ]
            if not matching_model_nodes:
                issues.append(
                    ValidationIssue(
                        code="JOB_GPU_MODEL_UNAVAILABLE",
                        message=f"作业 {job.job_id} 请求 GPU 型号 {job.gpu_models or '任意'}，节点清单中无匹配型号",
                        job_id=job.job_id,
                        field_name="gpu_models",
                        detail={"requested_models": job.gpu_models, "available_models": sorted({device.model for node in nodes for device in node.gpu_devices})},
                    )
                )
            else:
                issues.append(
                    ValidationIssue(
                        code="JOB_GPU_CAPACITY_EXCEEDS_NODE_TOTAL",
                        message=f"作业 {job.job_id} 需要 {job.gpu_count} 张匹配 GPU（单卡显存 {job.gpu_memory_mb:g} MB），没有任何节点拥有足够设备",
                        job_id=job.job_id,
                        field_name="gpu_count/gpu_memory_mb",
                        detail={
                            "requested_count": job.gpu_count,
                            "requested_per_gpu_mb": job.gpu_memory_mb,
                            "matching_nodes": [node.node_id for node in matching_model_nodes],
                        },
                    )
                )


def _segment_loads(
    assignments: Iterable[Assignment],
    node_id: str,
    start: float,
    end: float,
) -> list[dict[str, Any]]:
    relevant = [
        assignment
        for assignment in assignments
        if assignment.node_id == node_id
        and assignment.end_time > start + EPS
        and assignment.start_time < end - EPS
    ]
    boundaries = {float(start), float(end)}
    for assignment in relevant:
        if start < assignment.start_time < end:
            boundaries.add(float(assignment.start_time))
        if start < assignment.end_time < end:
            boundaries.add(float(assignment.end_time))
    ordered = sorted(boundaries)
    segments: list[dict[str, Any]] = []
    for index in range(len(ordered) - 1):
        segment_start = ordered[index]
        segment_end = ordered[index + 1]
        active = [
            assignment
            for assignment in relevant
            if assignment.start_time <= segment_start + EPS and assignment.end_time >= segment_end - EPS
        ]
        segments.append(
            {
                "start": segment_start,
                "end": segment_end,
                "cpu": sum(item.cpu_cores for item in active),
                "memory_mb": sum(item.memory_mb for item in active),
                "storage_mb": sum(item.storage_mb for item in active),
                "gpu_memory_mb": sum(item.gpu_memory_mb for item in active),
                "gpu_count": sum(item.gpu_count for item in active),
                "job_ids": [item.job_id for item in active],
                "gpu_ids": {gpu_id for item in active for gpu_id in item.gpu_ids},
            }
        )
    return segments


def check_window(
    node: NodeProfile,
    job: JobProfile,
    assignments: list[Assignment],
    start: float,
    end: float,
    fault_windows: list[tuple[float, float]] | None = None,
) -> tuple[bool, str | None, float | None, float | None, Window | None]:
    for fault_start, fault_end in fault_windows or []:
        if start < fault_end - EPS and end > fault_start + EPS:
            return False, "node_fault", start, fault_start, None

    segments = _segment_loads(assignments, node.node_id, start, end)
    peak_cpu = 0.0
    peak_memory = 0.0
    peak_storage = 0.0
    for segment in segments:
        peak_cpu = max(peak_cpu, segment["cpu"])
        peak_memory = max(peak_memory, segment["memory_mb"])
        peak_storage = max(peak_storage, segment["storage_mb"])
        if segment["cpu"] + job.cpu_cores > node.cpu_cores + EPS:
            return False, "cpu_cores", segment["cpu"] + job.cpu_cores, node.cpu_cores, None
        if segment["memory_mb"] + job.memory_mb > node.memory_mb + EPS:
            return False, "memory_mb", segment["memory_mb"] + job.memory_mb, node.memory_mb, None
        if segment["storage_mb"] + job.storage_mb > node.storage_mb + EPS:
            return False, "storage_mb", segment["storage_mb"] + job.storage_mb, node.storage_mb, None

    overlapping_gpu_ids: set[str] = set()
    for assignment in assignments:
        if assignment.node_id != node.node_id:
            continue
        if assignment.end_time > start + EPS and assignment.start_time < end - EPS:
            overlapping_gpu_ids.update(assignment.gpu_ids)
    selected = select_gpu_devices(job, node, overlapping_gpu_ids)
    if job.gpu_count > 0 and len(selected) < job.gpu_count:
        compatible = compatible_gpu_devices(job, node)
        if not compatible:
            return False, "gpu_model", float(job.gpu_count), float(node.gpu_count), None
        return False, "gpu_count/gpu_memory_mb", float(job.gpu_count), float(len(compatible)), None

    window = Window(
        start_time=float(start),
        end_time=float(end),
        gpu_ids=[device.gpu_id for device in selected],
        peak_cpu=peak_cpu,
        peak_memory_mb=peak_memory,
        peak_storage_mb=peak_storage,
    )
    return True, None, None, None, window


def find_earliest_window(
    node: NodeProfile,
    job: JobProfile,
    assignments: list[Assignment],
    earliest: float,
    fault_windows: list[tuple[float, float]] | None = None,
) -> Window | None:
    duration = job.duration_seconds
    candidate_starts = {float(earliest)}
    for assignment in assignments:
        if assignment.node_id == node.node_id and assignment.end_time >= earliest - EPS:
            candidate_starts.add(float(assignment.end_time))
    for fault_start, fault_end in fault_windows or []:
        if fault_end >= earliest - EPS:
            candidate_starts.add(float(fault_end))
        if fault_start >= earliest - EPS:
            candidate_starts.add(float(fault_start))

    for start in sorted(candidate_starts):
        if start < earliest - EPS:
            continue
        ok, _, _, _, window = check_window(node, job, assignments, start, start + duration, fault_windows)
        if ok and window is not None:
            return window
    return None


def node_selection_rank(job: JobProfile, node: NodeProfile, window: Window) -> tuple[Any, ...]:
    prefer_cpu_only = 0 if job.gpu_count == 0 and node.gpu_count == 0 else 1
    cpu_slack_ratio = max(0.0, node.cpu_cores - window.peak_cpu - job.cpu_cores) / max(node.cpu_cores, 1.0)
    memory_slack_ratio = max(0.0, node.memory_mb - window.peak_memory_mb - job.memory_mb) / max(node.memory_mb, 1.0)
    storage_slack_ratio = max(0.0, node.storage_mb - window.peak_storage_mb - job.storage_mb) / max(node.storage_mb, 1.0)
    if job.gpu_count > 0:
        selected_memory = sum(
            next((device.memory_mb for device in node.gpu_devices if device.gpu_id == gpu_id), 0.0)
            for gpu_id in window.gpu_ids
        )
        gpu_slack_ratio = max(0.0, selected_memory - job.gpu_memory_total_mb) / max(node.gpu_memory_mb, 1.0)
    else:
        gpu_slack_ratio = 0.0 if node.gpu_count == 0 else 0.25
    return (
        prefer_cpu_only,
        gpu_slack_ratio,
        cpu_slack_ratio,
        memory_slack_ratio,
        storage_slack_ratio,
        node.node_id,
    )


class Planner:
    def __init__(self, nodes: list[NodeProfile]) -> None:
        self.nodes = nodes
        self.nodes_by_id = {node.node_id: node for node in nodes}

    def best_window(
        self,
        job: JobProfile,
        assignments: list[Assignment],
        earliest: float,
        fault_map: dict[str, list[tuple[float, float]]] | None = None,
    ) -> BestWindow:
        candidates: list[tuple[float, tuple[Any, ...], NodeProfile, Window]] = []
        attempts: list[NodeAttempt] = []
        for node in self.nodes:
            faults = (fault_map or {}).get(node.node_id, [])
            window = find_earliest_window(node, job, assignments, earliest, faults)
            if window is None:
                ok, bottleneck, requested, capacity, _ = check_window(
                    node, job, assignments, earliest, earliest + job.duration_seconds, faults
                )
                attempts.append(
                    NodeAttempt(
                        node_id=node.node_id,
                        ok=False,
                        bottleneck=bottleneck or "no_feasible_window",
                        requested=requested,
                        capacity=capacity,
                        message=f"节点 {node.node_id} 无满足 {job.job_id} 的连续可行区间",
                    )
                )
                continue
            rank = node_selection_rank(job, node, window)
            candidates.append((window.start_time, rank, node, window))
        if not candidates:
            return BestWindow(node=None, window=None, attempts=attempts)
        candidates.sort(key=lambda item: (item[0], item[1]))
        start, rank, node, window = candidates[0]
        return BestWindow(node=node, window=window, rank=rank, attempts=attempts)

    def check_immediate(
        self,
        job: JobProfile,
        node: NodeProfile,
        assignments: list[Assignment],
        start: float,
        fault_windows: list[tuple[float, float]] | None = None,
    ) -> tuple[bool, str | None, float | None, float | None, Window | None]:
        return check_window(node, job, assignments, start, start + job.duration_seconds, fault_windows)
