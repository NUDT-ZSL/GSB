from __future__ import annotations

import hashlib
import heapq
import resource
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np

from .models import Artifact, NormalizedInputs, ParseRequest, ServiceLane, SwapRecord
from .storage import (
    assignment_stats,
    connect,
    insert_assignment_batch,
    insert_artifacts,
    insert_replicas,
    insert_requests,
    insert_swaps,
    segment_summaries,
    set_run_status,
    store_metrics,
    update_progress,
    update_swap_budget,
)
from .topology import build_topology


CATEGORIES = (
    "no_defect",
    "crack",
    "corrosion",
    "deformation",
    "loose_connection",
)


def _stable_u64(text: str) -> int:
    digest = hashlib.blake2b(text.encode("utf-8"), digest_size=8).digest()
    return int.from_bytes(digest, "big")


def _base_conclusion(request: ParseRequest) -> str:
    if request.conclusion:
        return request.conclusion
    value = _stable_u64(
        f"{request.request_id}|{request.segment_id}|{request.terminal_id}|{request.size_bytes}"
    )
    if value % 100 < 64:
        return CATEGORIES[0]
    return CATEGORIES[1 + (value // 97) % (len(CATEGORIES) - 1)]


def _artifact_references(
    artifacts: list[Artifact],
    swaps: list[SwapRecord],
) -> tuple[dict[str, str], dict[str, str]]:
    reference: dict[str, str] = {}
    role: dict[str, str] = {}
    ordered = sorted(swaps, key=lambda item: (item.end_s, item.swap_id))
    for swap in ordered:
        if swap.new_artifact_id:
            if swap.old_artifact_id:
                reference[swap.new_artifact_id] = swap.old_artifact_id
            role[swap.new_artifact_id] = "new"
        if swap.old_artifact_id:
            reference.setdefault(swap.old_artifact_id, swap.new_artifact_id)
            role.setdefault(swap.old_artifact_id, "old")
    valid = [artifact for artifact in artifacts if artifact.serviceable]
    for index, artifact in enumerate(valid):
        if artifact.artifact_id not in reference:
            if index > 0:
                reference[artifact.artifact_id] = valid[index - 1].artifact_id
            elif len(valid) > 1:
                reference[artifact.artifact_id] = valid[1].artifact_id
    return reference, role


def _conclusion_for(
    request: ParseRequest,
    artifact: Artifact,
    role: str,
) -> str:
    if role == "new" and request.new_conclusion:
        return request.new_conclusion
    if role == "old" and request.old_conclusion:
        return request.old_conclusion
    if request.conclusion:
        return request.conclusion
    base = _base_conclusion(request)
    mutation = _stable_u64(f"{request.request_id}|{request.segment_id}|{artifact.artifact_id}")
    if mutation % 100 >= 7:
        return base
    shift = 1 + ((mutation // 101) % (len(CATEGORIES) - 1))
    base_index = CATEGORIES.index(base) if base in CATEGORIES else 0
    return CATEGORIES[(base_index + shift) % len(CATEGORIES)]


def _processing_duration_s(request: ParseRequest) -> float:
    size_mb = max(0.0, request.size_bytes / (1024.0**2))
    return 0.008 + min(0.12, size_mb / 12000.0)


def _p95(values: list[float]) -> float:
    if not values:
        return 0.0
    return float(np.percentile(np.asarray(values, dtype=np.float64), 95))


def _peak_rss_mib() -> float:
    usage = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    if usage > 10_000_000:
        return usage / (1024.0**2)
    return usage / 1024.0


def _memory_audit(lanes: list[ServiceLane]) -> tuple[float, int, dict[str, float]]:
    by_replica: dict[str, list[ServiceLane]] = defaultdict(list)
    for lane in lanes:
        by_replica[lane.replica.replica_id].append(lane)
    peak_by_replica: dict[str, float] = {}
    over_budget_moments = 0
    for replica_id, replica_lanes in by_replica.items():
        points = sorted({point for lane in replica_lanes for point in (lane.start_s, lane.end_s)})
        peak = 0.0
        for point in points:
            active = [
                lane for lane in replica_lanes
                if lane.start_s <= point < lane.end_s
            ]
            footprint = sum(lane.footprint_mb for lane in active)
            peak = max(peak, footprint)
            budget = active[0].replica.vram_budget_mb if active else 0.0
            if budget > 0 and footprint > budget + 1e-6:
                over_budget_moments += 1
        peak_by_replica[replica_id] = peak
    return max(peak_by_replica.values(), default=0.0), over_budget_moments, peak_by_replica


def _assignment_dict(
    request: ParseRequest,
    lane: ServiceLane | None,
    status: str,
    reason_code: str = "",
    reason_detail: str = "",
    queue_wait_s: float = 0.0,
    started_at_s: float | None = None,
    completed_at_s: float | None = None,
    conclusion: str = "",
    reference_conclusion: str = "",
    reference_artifact: Artifact | None = None,
    inconsistent: bool = False,
) -> dict[str, Any]:
    within_deadline = bool(
        status == "concluded"
        and completed_at_s is not None
        and completed_at_s <= request.deadline_at_s + 1e-9
    )
    return {
        "request_id": request.request_id,
        "segment_id": request.segment_id,
        "terminal_id": request.terminal_id,
        "replica_id": lane.replica.replica_id if lane else None,
        "artifact_id": lane.artifact.artifact_id if lane else None,
        "artifact_version": lane.artifact.version if lane else None,
        "status": status,
        "reason_code": reason_code or None,
        "reason_detail": reason_detail or None,
        "conclusion": conclusion or None,
        "reference_conclusion": reference_conclusion or None,
        "reference_artifact_id": reference_artifact.artifact_id if reference_artifact else None,
        "reference_artifact_version": reference_artifact.version if reference_artifact else None,
        "inconsistent": inconsistent,
        "adopted_version": lane.artifact.version if lane else None,
        "arrival_s": request.arrival_s,
        "deadline_s": request.deadline_s,
        "deadline_at_s": request.deadline_at_s,
        "queue_wait_s": max(0.0, queue_wait_s),
        "started_at_s": started_at_s,
        "completed_at_s": completed_at_s,
        "within_deadline": within_deadline,
        "ready_at_s": lane.start_s if lane else None,
        "exit_at_s": lane.end_s if lane else None,
        "vram_mb": lane.footprint_mb if lane else None,
        "swap_id": lane.swap_id if lane else None,
        "size_bytes": request.size_bytes,
    }


def _choose_lane(
    request: ParseRequest,
    lanes: list[ServiceLane],
    promise_swaps: list[SwapRecord],
) -> tuple[ServiceLane | None, float, float, float]:
    candidates: list[tuple[float, float, float, int, int, str, ServiceLane]] = []
    promise_lanes: set[str] = set()
    for swap in promise_swaps:
        if (
            swap.serviceable
            and swap.first_request_at_s is None
            and swap.end_s <= request.arrival_s <= swap.end_s + 1.5 + 1e-9
            and swap.lane_id
        ):
            promise_lanes.add(swap.lane_id)
    for lane in lanes:
        if not (lane.start_s <= request.arrival_s + 1e-9 < lane.end_s):
            continue
        available_at = lane.next_slots[0]
        started_at = max(request.arrival_s, available_at)
        priority = 0 if lane.lane_id in promise_lanes else 1
        candidates.append((
            priority,
            started_at,
            available_at,
            sum(1 for slot in lane.next_slots if slot > request.arrival_s + 1e-9),
            -lane.artifact.rank,
            lane.lane_id,
            lane,
        ))
    if not candidates:
        return None, 0.0, 0.0, 0.0
    candidates.sort(key=lambda item: (item[0], item[1], item[2], item[3], item[4], item[5]))
    _, started_at, _, _, _, _, lane = candidates[0]
    duration = _processing_duration_s(request)
    heapq.heapreplace(lane.next_slots, started_at + duration)
    return lane, started_at, duration, max(0.0, started_at - request.arrival_s)


def process_run(
    db_path: str | Path,
    result_dir: str | Path,
    run_id: str,
    inputs: NormalizedInputs,
    created_at: float | None = None,
    batch_size: int = 1000,
) -> dict[str, Any]:
    conn = connect(db_path)
    wall_start = time.perf_counter()
    try:
        set_run_status(conn, run_id, "running")
        insert_artifacts(conn, run_id, inputs.artifacts)
        insert_replicas(conn, run_id, inputs.replicas)
        insert_requests(conn, run_id, inputs.requests)
        conn.commit()

        max_arrival = max((request.arrival_s for request in inputs.requests), default=0.0)
        lanes, swaps, artifacts_by_id = build_topology(inputs, max_arrival)
        insert_artifacts(conn, run_id, artifacts_by_id.values())
        insert_replicas(conn, run_id, inputs.replicas)
        artifacts = list(artifacts_by_id.values())
        reference_by_artifact, role_by_artifact = _artifact_references(artifacts, swaps)
        batch: list[dict[str, Any]] = []
        processed = 0
        concluded = 0
        failed = 0
        queue_waits_all: list[float] = []
        queue_waits_swap: list[float] = []
        swap_window_requests = 0
        swap_window_deadline_misses = 0
        deadline_misses_all = 0
        unlisted_divergence = 0
        assignment_after_exit = 0
        assignment_before_ready = 0
        inconsistent_count = 0
        current_swap_windows = sorted(
            ((swap.start_s, swap.end_s) for swap in swaps),
            key=lambda item: item[0],
        )
        window_pointer = 0

        for request in inputs.requests:
            while (
                window_pointer < len(current_swap_windows)
                and current_swap_windows[window_pointer][1] < request.arrival_s
            ):
                window_pointer += 1
            in_swap_window = (
                window_pointer < len(current_swap_windows)
                and current_swap_windows[window_pointer][0] <= request.arrival_s
                <= current_swap_windows[window_pointer][1]
            )
            if in_swap_window:
                swap_window_requests += 1
            replica_swaps = [
                swap
                for swap in swaps
                if swap.start_s <= request.arrival_s <= swap.end_s + 1.5 + 1e-9
            ]
            all_ready_lanes = [
                lane
                for lane in lanes
                if lane.start_s <= request.arrival_s + 1e-9 < lane.end_s
            ]
            lane, started_at, duration, queue_wait = _choose_lane(
                request, all_ready_lanes, replica_swaps
            )
            if lane is None:
                reason = "NO_READY_ARTIFACT" if lanes else "ALL_ARTIFACTS_UNAVAILABLE"
                detail = (
                    "no serviceable artifact version was ready at request arrival"
                    if lanes
                    else "no artifact can be served on any replica"
                )
                row = _assignment_dict(
                    request,
                    None,
                    "failed",
                    reason_code=reason,
                    reason_detail=detail,
                )
                failed += 1
                deadline_misses_all += 1
                if in_swap_window:
                    swap_window_deadline_misses += 1
            else:
                if started_at > lane.end_s + 1e-9:
                    row = _assignment_dict(
                        request,
                        None,
                        "failed",
                        reason_code="SERVICE_WINDOW_CLOSED",
                        reason_detail="queue slot would start after the artifact service window closed",
                    )
                    failed += 1
                    deadline_misses_all += 1
                    if in_swap_window:
                        swap_window_deadline_misses += 1
                    lane = None
                else:
                    completed_at = started_at + duration
                    role = role_by_artifact.get(lane.artifact.artifact_id, "new")
                    conclusion = _conclusion_for(request, lane.artifact, role)
                    reference_id = reference_by_artifact.get(lane.artifact.artifact_id)
                    reference_artifact = artifacts_by_id.get(reference_id) if reference_id else None
                    reference_conclusion = conclusion
                    if reference_artifact is not None:
                        reference_role = role_by_artifact.get(reference_artifact.artifact_id, "old")
                        reference_conclusion = _conclusion_for(
                            request, reference_artifact, reference_role
                        )
                    inconsistent = conclusion != reference_conclusion
                    if inconsistent:
                        inconsistent_count += 1
                    row = _assignment_dict(
                        request,
                        lane,
                        "concluded",
                        queue_wait_s=queue_wait,
                        started_at_s=started_at,
                        completed_at_s=completed_at,
                        conclusion=conclusion,
                        reference_conclusion=reference_conclusion,
                        reference_artifact=reference_artifact,
                        inconsistent=inconsistent,
                    )
                    concluded += 1
                    if row["within_deadline"]:
                        pass
                    else:
                        deadline_misses_all += 1
                        if in_swap_window:
                            swap_window_deadline_misses += 1
                    if lane.first_request_at_s is None:
                        lane.first_request_at_s = started_at
                        lane.first_request_id = request.request_id
                    if lane.swap_id:
                        for swap in swaps:
                            if swap.swap_id == lane.swap_id:
                                if swap.first_request_at_s is None:
                                    swap.first_request_at_s = started_at
                                    swap.first_request_id = request.request_id
                                break
                    for swap in replica_swaps:
                        if swap.replica_id != lane.replica.replica_id:
                            continue
                        if swap.start_s <= request.arrival_s <= swap.end_s:
                            swap.requests_during_window += 1
                        elif request.arrival_s > swap.end_s:
                            swap.requests_after_activation += 1
                if lane is not None:
                    if (
                        reference_by_artifact.get(lane.artifact.artifact_id)
                        and row["reference_conclusion"]
                        and row["conclusion"] != row["reference_conclusion"]
                        and not row["inconsistent"]
                    ):
                        unlisted_divergence += 1
                    if request.arrival_s < lane.start_s - 1e-9:
                        assignment_before_ready += 1
                    if request.arrival_s >= lane.end_s - 1e-9:
                        assignment_after_exit += 1

            queue_waits_all.append(queue_wait)
            if in_swap_window:
                queue_waits_swap.append(queue_wait)
            batch.append(row)
            processed += 1
            if len(batch) >= batch_size:
                insert_assignment_batch(conn, run_id, batch)
                update_progress(conn, run_id, request.arrival_s, processed, concluded, failed)
                conn.commit()
                batch.clear()
                time.sleep(0)

        if batch:
            insert_assignment_batch(conn, run_id, batch)
            update_progress(
                conn,
                run_id,
                inputs.requests[-1].arrival_s if inputs.requests else None,
                processed,
                concluded,
                failed,
            )
            conn.commit()

        insert_swaps(conn, run_id, swaps, artifacts_by_id)
        update_swap_budget(conn, run_id)
        conn.commit()

        stats = assignment_stats(conn, run_id)
        invalid_swaps_served = conn.execute(
            """
            SELECT COUNT(*)
            FROM assignments a
            JOIN swaps s
              ON s.run_id=a.run_id
             AND s.replica_id=a.replica_id
             AND s.new_artifact_id=a.artifact_id
            WHERE a.run_id=? AND s.serviceable=0
            """,
            (run_id,),
        ).fetchone()[0]
        segment_rows = segment_summaries(conn, run_id, include_request_ids=True)
        segment_consistency_mismatches = sum(
            1
            for segment in segment_rows
            if (segment["inconsistent_count"] > 0) == bool(segment["credible"])
        )
        peak_vram, vram_over_budget_moments, peak_vram_by_replica = _memory_audit(lanes)
        serviceable_swaps = [swap for swap in swaps if swap.serviceable]
        activation_checked = 0
        activation_met = 0
        activation_gaps: list[float] = []
        for swap in serviceable_swaps:
            if swap.first_request_at_s is None:
                continue
            activation_checked += 1
            gap = max(0.0, swap.first_request_at_s - swap.end_s)
            activation_gaps.append(gap)
            if gap <= 1.5 + 1e-9:
                activation_met += 1
        p95_queue_all = _p95(queue_waits_all)
        p95_queue_swap = _p95(queue_waits_swap) if queue_waits_swap else p95_queue_all
        deadline_miss_ratio = deadline_misses_all / processed if processed else 1.0
        swap_deadline_miss_ratio = (
            swap_window_deadline_misses / swap_window_requests
            if swap_window_requests
            else deadline_miss_ratio
        )
        wall_s = time.perf_counter() - wall_start
        if created_at is not None:
            end_to_end_s = max(wall_s, time.time() - created_at)
        else:
            end_to_end_s = wall_s
        peak_rss_mib = _peak_rss_mib()
        if p95_queue_swap <= 0.8 + 1e-9:
            allowed_deadline_ratio = 0.01
        elif p95_queue_swap <= 1.6 + 1e-9:
            allowed_deadline_ratio = 0.015
        else:
            allowed_deadline_ratio = 0.0
        missing_outcomes = max(
            0,
            len(inputs.requests) - int(stats["assignments"] or 0),
        )
        duplicate_assignments = max(
            0,
            int(stats["assignments"] or 0) - int(stats["unique_requests"] or 0),
        )
        metrics = {
            "run_id": run_id,
            "status": "completed",
            "request_count": len(inputs.requests),
            "replica_count": len(inputs.replicas),
            "artifact_count": len(artifacts),
            "swap_count": len(swaps),
            "concluded_count": concluded,
            "failed_count": failed,
            "pending_count": missing_outcomes,
            "assignment_count": int(stats["assignments"] or 0),
            "unique_request_assignments": int(stats["unique_requests"] or 0),
            "duplicate_assignment_count": duplicate_assignments,
            "missing_outcome_count": missing_outcomes,
            "inconsistent_count": inconsistent_count,
            "unlisted_version_divergence_count": unlisted_divergence,
            "assignment_before_ready_count": assignment_before_ready,
            "assignment_after_exit_count": assignment_after_exit,
            "invalid_artifact_served_request_count": invalid_swaps_served,
            "segment_consistency_mismatch_count": segment_consistency_mismatches,
            "vram_over_budget_replica_moments": vram_over_budget_moments,
            "peak_active_vram_mb": peak_vram,
            "peak_active_vram_by_replica_mb": peak_vram_by_replica,
            "activation_sla_checked_count": activation_checked,
            "activation_sla_met_count": activation_met,
            "activation_sla_max_gap_s": max(activation_gaps, default=0.0),
            "activation_sla_all_met": activation_checked == len(serviceable_swaps)
            and activation_met == activation_checked,
            "deadline_miss_count": deadline_misses_all,
            "deadline_miss_ratio": deadline_miss_ratio,
            "swap_window_request_count": swap_window_requests,
            "swap_window_deadline_miss_count": swap_window_deadline_misses,
            "swap_window_deadline_miss_ratio": swap_deadline_miss_ratio,
            "p95_queue_wait_s": p95_queue_all,
            "p95_queue_wait_swap_window_s": p95_queue_swap,
            "allowed_deadline_miss_ratio": allowed_deadline_ratio,
            "queue_deadline_constraint_met": swap_deadline_miss_ratio
            <= allowed_deadline_ratio + 1e-12,
            "peak_rss_mib": peak_rss_mib,
            "end_to_end_s": end_to_end_s,
            "processing_s": wall_s,
            "memory_1024_time_240_met": peak_rss_mib <= 1024.0 and end_to_end_s <= 240.0,
            "memory_700_time_400_met": peak_rss_mib <= 700.0 and end_to_end_s <= 400.0,
            "uniqueness_zero_violation": duplicate_assignments == 0
            and missing_outcomes == 0,
            "readiness_zero_violation": assignment_before_ready == 0
            and assignment_after_exit == 0,
            "consistency_zero_violation": unlisted_divergence == 0
            and invalid_swaps_served == 0,
            "segment_list_zero_violation": segment_consistency_mismatches == 0,
            "vram_zero_violation": vram_over_budget_moments == 0,
            "all_zero_violation_checks_met": (
                duplicate_assignments == 0
                and missing_outcomes == 0
                and assignment_before_ready == 0
                and assignment_after_exit == 0
                and unlisted_divergence == 0
                and invalid_swaps_served == 0
                and segment_consistency_mismatches == 0
                and vram_over_budget_moments == 0
            ),
            "swap_outcomes": [
                {
                    "swap_id": swap.swap_id,
                    "replica_id": swap.replica_id,
                    "old_artifact_id": swap.old_artifact_id,
                    "new_artifact_id": swap.new_artifact_id,
                    "serviceable": swap.serviceable,
                    "retry_recovered": swap.retry_recovered,
                    "reason_code": swap.reason_code or None,
                    "first_request_at_s": swap.first_request_at_s,
                    "ready_gap_s": (
                        max(0.0, swap.first_request_at_s - swap.end_s)
                        if swap.first_request_at_s is not None
                        else None
                    ),
                }
                for swap in swaps
            ],
            "warnings": inputs.warnings,
        }
        store_metrics(conn, run_id, metrics)
        set_run_status(conn, run_id, "completed")
        conn.commit()
        return metrics
    except Exception as exc:
        conn.rollback()
        set_run_status(conn, run_id, "failed", f"{type(exc).__name__}: {exc}")
        raise
    finally:
        conn.close()
