from __future__ import annotations

from typing import Any

from .accounting import is_accounted
from .capacity import Window, find_earliest_window, node_selection_rank
from .models import Assignment


def build_wait_statistics(dataset: Any, runtimes: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for job in dataset.jobs:
        runtime = runtimes.get(job.job_id)
        assignments = runtime.assignments if runtime is not None else []
        ordered = sorted(assignments, key=lambda item: (item.attempt_no, item.assignment_id))
        first_start = runtime.first_start if runtime is not None else None
        arrival = job.arrival_time
        requeue_wait = 0.0
        disruption_wait = 0.0
        for previous, current in zip(ordered, ordered[1:]):
            gap = max(0.0, current.start_time - previous.end_time)
            requeue_wait += gap
            if previous.status in {"preempted", "node_failed", "cancelled_replan", "cancelled_node_failure"}:
                disruption_wait += gap
        running_seconds = sum(max(0.0, item.end_time - item.start_time) for item in ordered if item.status not in {"cancelled_replan", "cancelled_node_failure"})
        status = runtime.status if runtime is not None else "unassigned"
        rows.append(
            {
                "job_id": job.job_id,
                "batch_id": job.batch_id,
                "name": job.name,
                "priority": job.priority,
                "arrival_time": arrival,
                "first_start_time": first_start,
                "wait_to_first_start_seconds": round(first_start - arrival, 6) if first_start is not None else None,
                "initial_planned_start_time": ordered[0].start_time if ordered else None,
                "initial_planned_delay_seconds": round(ordered[0].start_time - arrival, 6) if ordered else None,
                "requeue_wait_seconds": round(requeue_wait, 6),
                "disruption_wait_seconds": round(disruption_wait, 6),
                "running_seconds": round(running_seconds, 6),
                "attempt_count": len(ordered),
                "business_failures": runtime.business_failures if runtime is not None else 0,
                "preempt_count": runtime.preempt_count if runtime is not None else 0,
                "node_failure_restarts": runtime.node_failure_restarts if runtime is not None else 0,
                "final_status": status,
                "assignment_reason_chain": [
                    {
                        "assignment_id": item.assignment_id,
                        "attempt_no": item.attempt_no,
                        "node_id": item.node_id,
                        "start_time": item.start_time,
                        "end_time": item.end_time,
                        "status": item.status,
                        "reason_code": item.reason_code,
                        "reason_detail": item.reason_detail,
                    }
                    for item in ordered
                ],
            }
        )
    return sorted(rows, key=lambda row: row["job_id"])


def _release_evidence(job: Any, node_id: str, gap_start: float, assignments: list[Assignment], fault_map: dict[str, list[tuple[float, float]]]) -> dict[str, Any]:
    released_by: list[str] = []
    released_job_ids: list[str] = []
    release_time = gap_start
    for fault_start, fault_end in fault_map.get(node_id, []):
        if abs(fault_end - gap_start) <= 1e-6:
            released_by.append(f"node_fault_recovery:{node_id}")
            release_time = fault_end
    for assignment in assignments:
        if assignment.node_id != node_id:
            continue
        if abs(assignment.end_time - gap_start) <= 1e-6:
            released_by.append(assignment.assignment_id)
            released_job_ids.append(assignment.job_id)
    if not released_by:
        released_by.append(f"arrival_or_horizon_boundary:{job.job_id}")
    return {
        "release_time": round(release_time, 6),
        "released_by": released_by,
        "released_job_ids": sorted(set(released_job_ids)),
    }


def analyze_hunger(
    dataset: Any,
    wait_rows: list[dict[str, Any]],
    assignments: list[Assignment],
    fault_map: dict[str, list[tuple[float, float]]],
    threshold_seconds: float,
) -> list[dict[str, Any]]:
    reports: list[dict[str, Any]] = []
    wait_by_job = {row["job_id"]: row for row in wait_rows}
    for job in dataset.jobs:
        row = wait_by_job.get(job.job_id)
        if row is None:
            continue
        first_start = row["first_start_time"]
        observed_wait = row["wait_to_first_start_seconds"]
        if first_start is None:
            observed_wait = max(0.0, threshold_seconds + 1)
            cutoff = float(dataset.horizon if hasattr(dataset, "horizon") else job.arrival_time + threshold_seconds * 2)
        else:
            cutoff = float(first_start)
        if observed_wait is None or observed_wait < threshold_seconds - 1e-9:
            continue

        effective_assignments = [assignment for assignment in assignments if is_accounted(assignment)]
        other_assignments = [assignment for assignment in effective_assignments if assignment.job_id != job.job_id]
        candidates: list[tuple[float, tuple[Any, ...], Any, Window]] = []
        for node in dataset.nodes:
            window = find_earliest_window(
                node,
                job,
                other_assignments,
                earliest=job.arrival_time,
                fault_windows=fault_map.get(node.node_id, []),
            )
            if window is None or window.start_time >= cutoff - 1e-6:
                continue
            rank = node_selection_rank(job, node, window)
            candidates.append((window.start_time, rank, node, window))
        if not candidates:
            continue
        candidates.sort(key=lambda item: (item[0], item[1]))
        gap_start, _rank, node, window = candidates[0]
        release = _release_evidence(job, node.node_id, gap_start, other_assignments, fault_map)
        priority_target = min(100, max(job.priority, 80))
        reports.append(
            {
                "report_id": f"HUNGER-{job.job_id}",
                "job_id": job.job_id,
                "batch_id": job.batch_id,
                "priority": job.priority,
                "arrival_time": job.arrival_time,
                "first_start_time": first_start,
                "wait_seconds": round(observed_wait, 6),
                "hunger_threshold_seconds": threshold_seconds,
                "classification": "FEASIBLE_GAP_EXISTS_BUT_JOB_DELAYED",
                "recommended_action": "BACKFILL_INTO_GAP",
                "alternative_action": "RAISE_PRIORITY_AND_REBACKFILL",
                "priority_recommendation": priority_target,
                "candidate_node_id": node.node_id,
                "gap_start_time": round(gap_start, 6),
                "gap_end_time": round(window.end_time, 6),
                "required_duration_seconds": job.duration_seconds,
                "gap_capacity": {
                    "cpu_peak_existing": window.peak_cpu,
                    "cpu_requested": job.cpu_cores,
                    "cpu_capacity": node.cpu_cores,
                    "memory_peak_existing_mb": window.peak_memory_mb,
                    "memory_requested_mb": job.memory_mb,
                    "memory_capacity_mb": node.memory_mb,
                    "gpu_ids": window.gpu_ids,
                },
                "release_time": release["release_time"],
                "released_by": release["released_by"],
                "released_job_ids": release["released_job_ids"],
                "recommendation": (
                    f"作业 {job.job_id} 等待 {observed_wait:g}s；节点 {node.node_id} 在逻辑时刻 {gap_start:g} 存在可容纳该作业的连续空隙 "
                    f"[{gap_start:g}, {window.end_time:g})，该空隙于 {release['release_time']:g} 由 {', '.join(release['released_by'])} 释放。"
                    f" 建议立即回填该空隙；若调度策略要求优先级顺序，可将优先级从 {job.priority} 提升至 {priority_target} 后触发同一回填。"
                ),
            }
        )
    return sorted(reports, key=lambda report: (report["gap_start_time"], report["job_id"]))
