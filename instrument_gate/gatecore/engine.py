"""Inference, task readiness, admission gate, and blindspot ranking."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .common import unique_preserving_order
from .timeline import (
    BLOCKING_SLOT_STATUSES,
    CONFIDENCE_ORDER,
    NOT_READY,
    PROBE_GAP_SLOT_STATUSES,
    READY,
    SLOT_CONFLICT,
    SLOT_COVERED_ONLY,
    SLOT_MISSING,
    SLOT_UNOBSERVED,
    SLOT_UPLOADED,
    SLOT_UPLOAD_INCOMPLETE,
    UNKNOWN,
    affected_tasks_for_endpoint,
    all_probe_missing_intervals,
    analyze_endpoint_dependency,
    evaluation_horizon_ms,
    gap_crosses_admission,
    resolve_slot,
)


def _slot_ready(bundle: dict[str, Any], endpoint_id: str, logical_ms: int, evaluation_ms: int) -> dict[str, Any]:
    slot = resolve_slot(bundle, endpoint_id, logical_ms, evaluation_ms)
    if slot["status"] == SLOT_UPLOADED:
        readiness = READY
    elif slot["status"] in {
        SLOT_MISSING,
        SLOT_COVERED_ONLY,
        SLOT_UPLOAD_INCOMPLETE,
        SLOT_CONFLICT,
    }:
        readiness = NOT_READY
    else:
        readiness = UNKNOWN
    return {"slot": slot, "readiness": readiness}


def _near_admission(dep: dict[str, Any], task: dict[str, Any], near_ms: int) -> bool:
    for gap in dep["missing_intervals"]:
        if (
            gap["start_logical_ms"] <= task["admission_ms"] + near_ms
            and gap["end_logical_ms_exclusive"] >= task["admission_ms"] - near_ms
        ):
            return True
    return False


def _best_neighbor_source(
    bundle: dict[str, Any],
    source_endpoint_id: str,
    target_logical_ms: int,
    evaluation_ms: int,
    max_offset_ms: int,
) -> dict[str, Any] | None:
    step = bundle["logic_step_ms"]
    candidates: list[tuple[int, int]] = []
    max_steps = max_offset_ms // step
    candidates.append((0, target_logical_ms))
    for distance in range(1, max_steps + 1):
        candidates.append((-distance, target_logical_ms - distance * step))
        candidates.append((distance, target_logical_ms + distance * step))
    for distance, logical_ms in candidates:
        resolved = _slot_ready(bundle, source_endpoint_id, logical_ms, evaluation_ms)
        if resolved["readiness"] != UNKNOWN:
            return {
                "readiness": resolved["readiness"],
                "source_logical_ms": logical_ms,
                "offset_ms": abs(distance) * step,
                "source_slot": resolved["slot"],
            }
    return None


def infer_dependency(
    bundle: dict[str, Any],
    task: dict[str, Any],
    dep: dict[str, Any],
    evaluation_ms: int,
) -> dict[str, Any] | None:
    gap_slots = [
        slot for slot in dep["slots"] if slot["status"] in PROBE_GAP_SLOT_STATUSES
    ]
    direct_hard_failure = any(
        slot["status"] in {SLOT_UPLOAD_INCOMPLETE, SLOT_CONFLICT}
        for slot in dep["slots"]
    )
    if not gap_slots or direct_hard_failure:
        return None
    if not _near_admission(dep, task, bundle["near_admission_ms"]):
        return None

    target_endpoint_id = dep["endpoint_id"]
    relations = bundle["relations_by_target"].get(target_endpoint_id, [])
    if not relations:
        return {
            "mode": "NO_SUPPORT_DEFAULT",
            "support_type": "UNSUPPORTED_DEFAULT",
            "inferred_status": UNKNOWN,
            "confidence": "LOW",
            "relation_id": None,
            "source_endpoint_id": None,
            "reason": "NO_DECLARED_CAPABILITY_RELATION",
            "basis": [],
            "gap_tick_count": len(gap_slots),
            "supported_tick_count": 0,
            "total_offset_ms": 0,
            "inference_applied": False,
        }

    best: dict[str, Any] | None = None
    for relation in relations:
        source_endpoint_id = relation["source_endpoint_id"]
        max_offset_ms = relation["max_offset_ms"]
        support = []
        unsupported = []
        for gap_slot in gap_slots:
            source = _best_neighbor_source(
                bundle,
                source_endpoint_id,
                gap_slot["logical_ms"],
                evaluation_ms,
                max_offset_ms,
            )
            if source is None:
                unsupported.append(gap_slot["logical_ms"])
            else:
                support.append(source)
        source_statuses = {item["readiness"] for item in support}
        max_offset = max([item["offset_ms"] for item in support], default=0)
        if len(support) == len(gap_slots) and source_statuses == {READY}:
            inferred_status = READY
            confidence = relation["supported_confidence"]
            if max_offset > 0 and CONFIDENCE_ORDER[confidence] > CONFIDENCE_ORDER["MEDIUM"]:
                confidence = "MEDIUM"
        elif len(support) == len(gap_slots) and source_statuses == {NOT_READY}:
            inferred_status = NOT_READY
            confidence = relation["supported_confidence"]
            if max_offset > 0 and CONFIDENCE_ORDER[confidence] > CONFIDENCE_ORDER["MEDIUM"]:
                confidence = "MEDIUM"
        else:
            inferred_status = UNKNOWN
            confidence = relation["fallback_confidence"]
            if CONFIDENCE_ORDER[confidence] > CONFIDENCE_ORDER["LOW"]:
                confidence = "LOW"

        is_supported = inferred_status in {READY, NOT_READY} and len(support) == len(gap_slots)
        result = {
            "mode": "NEIGHBOR_MEASURED" if is_supported else "NO_SUPPORT_DEFAULT",
            "support_type": "MEASURED_NEIGHBOR" if is_supported else "UNSUPPORTED_DEFAULT",
            "inferred_status": inferred_status,
            "confidence": confidence,
            "relation_id": relation["relation_id"],
            "source_endpoint_id": source_endpoint_id,
            "max_offset_ms": max_offset_ms,
            "max_observed_offset_ms": max_offset,
            "reason": (
                "ALL_GAP_TICKS_HAVE_NEIGHBOR_EVIDENCE"
                if is_supported
                else "NEIGHBOR_EVIDENCE_DOES_NOT_COVER_ALL_GAP_TICKS"
            ),
            "gap_tick_count": len(gap_slots),
            "supported_tick_count": len(support),
            "unsupported_logical_ms": unsupported,
            "total_offset_ms": sum(item["offset_ms"] for item in support),
            "basis": [
                {
                    "target_logical_ms": gap_slot["logical_ms"],
                    "source_endpoint_id": source_endpoint_id,
                    "source_logical_ms": item["source_logical_ms"],
                    "offset_ms": item["offset_ms"],
                    "source_readiness": item["readiness"],
                    "source_slot_status": item["source_slot"]["status"],
                    "source_winner_record_id": item["source_slot"]["winner_record_id"],
                    "source_upload_id": item["source_slot"]["upload_id"],
                }
                for gap_slot, item in zip(
                    [slot for slot in gap_slots if slot["logical_ms"] not in unsupported],
                    support,
                )
            ],
            "inference_applied": False,
        }
        if best is None or CONFIDENCE_ORDER[result["confidence"]] > CONFIDENCE_ORDER[best["confidence"]]:
            best = result
        elif (
            best is not None
            and CONFIDENCE_ORDER[result["confidence"]] == CONFIDENCE_ORDER[best["confidence"]]
            and result["relation_id"] < best["relation_id"]
        ):
            best = result
    if best is None:
        return None

    # The unsupported fallback is deliberately capped at LOW.
    if best["mode"] == "NO_SUPPORT_DEFAULT" and best["confidence"] != "LOW":
        best["confidence"] = "LOW"
    if best["inferred_status"] == READY:
        min_rank = CONFIDENCE_ORDER[bundle["gate_min_confidence"]]
        if CONFIDENCE_ORDER[best["confidence"]] >= min_rank:
            best["inference_applied"] = True
            dep["effective_status"] = READY
            dep["confidence"] = best["confidence"]
    elif best["inferred_status"] == NOT_READY:
        dep["effective_status"] = NOT_READY
        dep["confidence"] = best["confidence"]
    return best


def evaluate_endpoint_dependencies(
    bundle: dict[str, Any],
    task: dict[str, Any],
    evaluation_ms: int,
) -> list[dict[str, Any]]:
    dependencies = []
    for requirement in bundle["requirements_by_task"].get(task["task_id"], []):
        dep = analyze_endpoint_dependency(bundle, task, requirement, evaluation_ms)
        dep["inference"] = infer_dependency(bundle, task, dep, evaluation_ms)
        dependencies.append(dep)
    return dependencies


def _aggregate_status(dependencies: list[dict[str, Any]]) -> str:
    required = [dep for dep in dependencies if dep["required"]]
    statuses = [dep["effective_status"] for dep in required]
    if not statuses:
        return READY
    if any(status == NOT_READY for status in statuses):
        return NOT_READY
    if any(status == UNKNOWN for status in statuses):
        return UNKNOWN
    return READY


def evaluate_task_dependencies(
    bundle: dict[str, Any],
    task_id: str,
    evaluation_ms: int,
    cache: dict[tuple[str, int], dict[str, Any]] | None = None,
    stack: tuple[str, ...] = (),
) -> dict[str, Any]:
    key = (task_id, evaluation_ms)
    if cache is not None and key in cache:
        return cache[key]
    if task_id in stack:
        raise RuntimeError(f"Task dependency cycle at runtime: {' -> '.join(stack + (task_id,))}")
    if task_id not in bundle["reservations_by_task"]:
        raise KeyError(task_id)

    task = bundle["reservations_by_task"][task_id]
    dependencies = evaluate_endpoint_dependencies(bundle, task, evaluation_ms)
    next_stack = stack + (task_id,)
    for edge in bundle["edges"]:
        if edge["task_id"] != task_id:
            continue
        upstream_id = edge["depends_on_task_id"]
        try:
            upstream = evaluate_task_dependencies(
                bundle, upstream_id, evaluation_ms, cache, next_stack
            )
            upstream_status = _aggregate_status(upstream["dependencies"])
            upstream_dep_view = [
                {
                    "dep_id": dep["dep_id"],
                    "effective_status": dep["effective_status"],
                    "confidence": dep["confidence"],
                }
                for dep in upstream["dependencies"]
                if dep["required"]
            ]
            source = {
                "kind": "TASK_DEPENDENCY_PROPAGATION",
                "depends_on_task_id": upstream_id,
                "upstream_dependency_status": upstream_dep_view,
                "evaluation_ms": evaluation_ms,
            }
            confidence = (
                "HIGH"
                if upstream_status in {READY, NOT_READY}
                else "LOW"
            )
        except RuntimeError:
            upstream_status = UNKNOWN
            source = {
                "kind": "TASK_DEPENDENCY_PROPAGATION",
                "depends_on_task_id": upstream_id,
                "error": "GRAPH_CYCLE",
            }
            confidence = "LOW"
        dependencies.append(
            {
                "dep_id": edge["dep_id"],
                "dep_kind": "TASK_DEPENDENCY",
                "required": edge["required"],
                "depends_on_task_id": upstream_id,
                "endpoint_id": None,
                "instrument_id": None,
                "observed_status": upstream_status,
                "effective_status": upstream_status,
                "confidence": confidence,
                "observation_source": source,
                "inference": None,
                "missing_intervals": [],
                "slots": [],
            }
        )

    result = {
        "task_id": task_id,
        "evaluation_ms": evaluation_ms,
        "dependencies": dependencies,
        "required_ready": all(
            dep["effective_status"] == READY
            for dep in dependencies
            if dep["required"]
        ),
        "graph": {
            "is_acyclic": bundle["graph"]["is_acyclic"],
            "cyclic_tasks": bundle["graph"]["cyclic_tasks"],
        },
    }
    if cache is not None:
        cache[key] = result
    return result


def _candidate_times(bundle: dict[str, Any], task: dict[str, Any]) -> list[int]:
    admission = task["admission_ms"]
    deadline = task["deadline_ms"]
    step = bundle["logic_step_ms"]
    values = {admission, deadline}
    first_tick = admission + step - (admission % step)
    current = first_tick
    while current <= deadline:
        values.add(current)
        current += step
    for record in bundle["probes"]:
        if admission < record["client_ms"] <= deadline:
            values.add(record["client_ms"])
    for upload in bundle["uploads"]:
        if admission < upload["client_ms"] <= deadline:
            values.add(upload["client_ms"])
    return sorted(values)


def _decision_view(dep: dict[str, Any]) -> dict[str, Any]:
    return {
        "dep_id": dep["dep_id"],
        "dep_kind": dep["dep_kind"],
        "required": dep["required"],
        "endpoint_id": dep.get("endpoint_id"),
        "depends_on_task_id": dep.get("depends_on_task_id"),
        "observed_status": dep["observed_status"],
        "effective_status": dep["effective_status"],
        "confidence": dep["confidence"],
        "observation_source": dep["observation_source"],
        "inference": dep["inference"],
        "missing_intervals": dep["missing_intervals"],
    }


def _reason_for(dependencies: list[dict[str, Any]]) -> tuple[str, dict[str, Any] | None]:
    required = [dep for dep in dependencies if dep["required"]]
    first_not_ready = next(
        (dep for dep in required if dep["effective_status"] == NOT_READY), None
    )
    if first_not_ready is not None:
        return "DEPENDENCY_NOT_READY", _decision_view(first_not_ready)
    first_unknown = next(
        (dep for dep in required if dep["effective_status"] == UNKNOWN), None
    )
    if first_unknown is not None:
        return "INSUFFICIENT_EVIDENCE", _decision_view(first_unknown)
    return "READY", None


def run_gate(
    bundle: dict[str, Any],
    task_id: str,
    admission_ms: int | None = None,
) -> dict[str, Any]:
    task = dict(bundle["reservations_by_task"][task_id])
    if admission_ms is not None:
        task["admission_ms"] = admission_ms
        task["deadline_ms"] = admission_ms + task["gate_wait_ms"]
    if not bundle["graph"]["is_acyclic"]:
        dependencies = evaluate_task_dependencies(bundle, task_id, task["admission_ms"])
        return {
            "task_id": task_id,
            "result": "BLOCKED",
            "reason_code": "GRAPH_CYCLE",
            "reason_text": "任务依赖图含环，证据链不可闭合",
            "admission_ms": task["admission_ms"],
            "deadline_ms": task["deadline_ms"],
            "decided_at_ms": task["admission_ms"],
            "wait_time_ms": 0,
            "dependencies": dependencies["dependencies"],
            "first_blocking_dependency": None,
            "gate_evaluations": [],
            "reservation": task,
        }

    evaluations = []
    cache: dict[tuple[str, int], dict[str, Any]] = {}
    final_dependencies: list[dict[str, Any]] = []
    for at_ms in _candidate_times(bundle, task):
        evaluated = evaluate_task_dependencies(bundle, task_id, at_ms, cache)
        final_dependencies = evaluated["dependencies"]
        required_deps = [dep for dep in final_dependencies if dep["required"]]
        blocking = [dep["dep_id"] for dep in required_deps if dep["effective_status"] == NOT_READY]
        unknown = [dep["dep_id"] for dep in required_deps if dep["effective_status"] == UNKNOWN]
        ready = all(dep["effective_status"] == READY for dep in required_deps)
        evaluations.append(
            {
                "at_ms": at_ms,
                "ready": ready,
                "blocking_dep_ids": blocking,
                "unknown_dep_ids": unknown,
                "horizon_ms": evaluation_horizon_ms(task, at_ms),
            }
        )
        if ready:
            reason_code = "READY"
            first_blocking = None
            result = "ALLOWED"
            decided_at = at_ms
            break
    else:
        decided_at = task["deadline_ms"]
        reason_code, first_blocking = _reason_for(final_dependencies)
        result = "BLOCKED"
        if reason_code == "READY":
            # Defensive: candidate list always includes the deadline.
            reason_code = "INSUFFICIENT_EVIDENCE"

    reason_text = {
        "READY": "所有必需依赖在等待时限内就绪",
        "DEPENDENCY_NOT_READY": "等待时限耗尽且存在未就绪依赖",
        "INSUFFICIENT_EVIDENCE": "等待时限耗尽但依赖证据不足",
        "GRAPH_CYCLE": "任务依赖图含环",
    }[reason_code]
    return {
        "task_id": task_id,
        "result": result,
        "reason_code": reason_code,
        "reason_text": reason_text,
        "admission_ms": task["admission_ms"],
        "deadline_ms": task["deadline_ms"],
        "decided_at_ms": decided_at,
        "wait_time_ms": decided_at - task["admission_ms"],
        "dependencies": final_dependencies,
        "first_blocking_dependency": first_blocking,
        "gate_evaluations": evaluations,
        "reservation": task,
        "graph": bundle["graph"],
    }


def latest_decisions_by_task(decisions: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        result[decision["task_id"]] = decision
    return result


def build_blindspot_report(
    bundle: dict[str, Any],
    latest_decisions: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    latest_decisions = latest_decisions or {}
    raw_gaps = all_probe_missing_intervals(bundle)
    endpoint_groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for gap in raw_gaps:
        endpoint_groups[gap["endpoint_id"]].append(gap)

    report_items = []
    for endpoint_id, gaps in endpoint_groups.items():
        direct_tasks = affected_tasks_for_endpoint(bundle, endpoint_id, False)
        downstream_tasks = affected_tasks_for_endpoint(bundle, endpoint_id, True)
        blocked_tasks = [
            task_id
            for task_id in downstream_tasks
            if latest_decisions.get(task_id, {}).get("result") == "BLOCKED"
        ]
        crossing_task_ids: list[str] = []
        priority_gaps: list[dict[str, Any]] = []
        for gap in gaps:
            crossing = [
                task_id
                for task_id in direct_tasks
                if gap_crosses_admission(gap, bundle["reservations_by_task"][task_id])
            ]
            gap["crosses_admission_task_ids"] = crossing
            gap["affected_direct_task_ids"] = direct_tasks
            gap["affected_downstream_task_ids"] = downstream_tasks
            crossing_task_ids.extend(crossing)
            requires_priority = bool(crossing) and bool(blocked_tasks)
            gap["requires_priority_inspection"] = requires_priority
            if requires_priority:
                gap["priority_reason"] = (
                    "MISSING_CROSSES_ADMISSION_BOUNDARY_WITH_BLOCKED_DOWNSTREAM"
                )
                priority_gaps.append(gap)

        total_missing = sum(gap["duration_ms"] for gap in gaps)
        rank_score = (
            len(blocked_tasks) * 1_000_000
            + len(direct_tasks) * 10_000
            + total_missing
        )
        priorities = []
        if priority_gaps:
            priorities.append("CROSSES_ADMISSION_WITH_BLOCKED_DOWNSTREAM")
        if blocked_tasks:
            priorities.append("BLOCKED_DOWNSTREAM_PRESENT")
        if not priorities:
            priorities.append("MISSING_DURATION_ONLY")
        report_items.append(
            {
                "endpoint_id": endpoint_id,
                "instrument_id": bundle["endpoint_by_id"][endpoint_id]["instrument_id"],
                "total_missing_duration_ms": total_missing,
                "supporting_task_count": len(direct_tasks),
                "downstream_task_count": len(downstream_tasks),
                "blocked_task_count": len(blocked_tasks),
                "blocked_task_ids": blocked_tasks,
                "supporting_task_ids": direct_tasks,
                "downstream_task_ids": downstream_tasks,
                "crossing_admission_task_ids": unique_preserving_order(crossing_task_ids),
                "gaps": gaps,
                "priority_flags": priorities,
                "priority_reason": (
                    "缺失区间跨越受理时刻且其下游任务被拦截，优先巡检"
                    if priority_gaps
                    else "按被拦截任务数、支撑任务数、累计缺失时长排序"
                ),
                "rank_score": rank_score,
                "ranking_basis": (
                    "blocked_task_count desc, supporting_task_count desc, "
                    "total_missing_duration_ms desc, endpoint_id asc"
                ),
            }
        )

    report_items.sort(
        key=lambda item: (
            -item["blocked_task_count"],
            -item["supporting_task_count"],
            -item["total_missing_duration_ms"],
            item["endpoint_id"],
        )
    )
    for rank, item in enumerate(report_items, start=1):
        item["rank"] = rank
    return {
        "generated_for_latest_decisions": sorted(latest_decisions),
        "ranking_basis": {
            "primary": "blocked_task_count (descending)",
            "secondary": "supporting_task_count (descending)",
            "tertiary": "total_missing_duration_ms (descending)",
            "tie_breaker": "endpoint_id (ascending)",
        },
        "endpoints": report_items,
    }
