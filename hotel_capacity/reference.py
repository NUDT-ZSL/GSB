from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from .config import AppConfig
from .metrics import summarize_categories
from .models import Agent, Request, ServiceJob, Shift, SimulationResult
from .simulation import apply_additions, build_agents, policy_text


@dataclass
class _RefAgent:
    agent: Agent
    job: ServiceJob | None = None
    finishes_at: float | None = None


def _ref_choose_agent(
    candidates: list[_RefAgent], request: Request, policy: str
) -> _RefAgent:
    if policy == "lowest_id":
        return min(candidates, key=lambda state: state.agent.agent_id)
    return min(
        candidates,
        key=lambda state: (state.agent.end_minutes, state.agent.agent_id),
    )


def run_reference_simulation(
    requests: list[Request],
    shifts: list[Shift],
    config: AppConfig,
    additions: dict[str, int] | None = None,
) -> SimulationResult:
    """Independent naive event scan; intentionally avoids the main event heap."""
    additions = additions or {}
    effective_shifts = apply_additions(shifts, additions)
    states = [
        _RefAgent(agent=agent) for agent in build_agents(effective_shifts)
    ]
    arrivals = sorted(
        requests, key=lambda item: (item.arrival_minutes, -item.priority, item.request_id)
    )
    starts = sorted(
        (shift.start_minutes, shift.shift_id) for shift in effective_shifts
    )
    arrival_index = 0
    start_index = 0
    waiting: list[ServiceJob] = []
    assignments: dict[str, dict[str, Any]] = {}
    next_job_id = 1
    preemptions = 0
    max_waiting = 0
    last_time = 0.0

    def is_active(state: _RefAgent, time: float) -> bool:
        return state.agent.start_minutes <= time < state.agent.end_minutes

    def assign(time: float) -> None:
        nonlocal max_waiting
        changed = True
        while changed:
            changed = False
            idle = [
                state
                for state in states
                if state.job is None and is_active(state, time)
            ]
            ordered = sorted(
                waiting,
                key=lambda job: (
                    -job.request.priority,
                    job.request.arrival_minutes,
                    job.request.request_id,
                ),
            )
            for job in ordered:
                candidates = [
                    state
                    for state in idle
                    if job.request.required_skill in state.agent.skills
                ]
                if not candidates:
                    continue
                chosen = _ref_choose_agent(candidates, job.request, config.agent_selection)
                waiting.remove(job)
                chosen.job = job
                chosen.finishes_at = time + job.remaining_minutes
                assignments[job.request.request_id] = {
                    "agent_id": chosen.agent.agent_id,
                    "shift_id": chosen.agent.shift_id,
                    "assigned_time_minutes": time,
                    "wait_minutes": time - job.request.arrival_minutes,
                    "preempted_count": job.preempted_count,
                }
                changed = True
                break
        max_waiting = max(max_waiting, len(waiting))

    def preempt(time: float, new_jobs: list[ServiceJob]) -> int:
        nonlocal preemptions
        made = 0
        for high in sorted(
            new_jobs,
            key=lambda job: (
                -job.request.priority,
                job.request.arrival_minutes,
                job.request.request_id,
            ),
        ):
            possible = []
            for state in states:
                if state.job is None or state.finishes_at is None:
                    continue
                if state.job.request.priority >= high.request.priority:
                    continue
                if high.request.required_skill not in state.agent.skills:
                    continue
                possible.append((state.job.request.priority, -state.finishes_at, state))
            if not possible:
                continue
            _, _, victim_state = min(
                possible,
                key=lambda item: (
                    item[0],
                    item[1],
                    item[2].agent.agent_id,
                ),
            )
            victim = victim_state.job
            assert victim is not None
            victim.remaining_minutes = max(0.0, victim_state.finishes_at - time)
            victim.preempted_count += 1
            victim_state.job = None
            victim_state.finishes_at = None
            waiting.append(victim)
            preemptions += 1
            made += 1
        return made

    while True:
        candidates: list[tuple[float, int]] = []
        if arrival_index < len(arrivals):
            candidates.append((arrivals[arrival_index].arrival_minutes, 2))
        if start_index < len(starts):
            candidates.append((starts[start_index][0], 0))
        completion_times = [
            state.finishes_at
            for state in states
            if state.finishes_at is not None
        ]
        if completion_times:
            candidates.append((min(completion_times), 1))
        if not candidates:
            break
        time = min(item[0] for item in candidates)
        last_time = max(last_time, time)

        for state in states:
            if state.finishes_at is not None and state.finishes_at == time:
                state.job = None
                state.finishes_at = None

        while start_index < len(starts) and starts[start_index][0] == time:
            start_index += 1

        new_jobs: list[ServiceJob] = []
        while (
            arrival_index < len(arrivals)
            and arrivals[arrival_index].arrival_minutes == time
        ):
            request = arrivals[arrival_index]
            job = ServiceJob(
                request=request,
                queued_since_minutes=request.arrival_minutes,
                remaining_minutes=request.service_minutes,
                job_id=next_job_id,
            )
            next_job_id += 1
            waiting.append(job)
            new_jobs.append(job)
            arrival_index += 1

        assign(time)
        if config.preemption_enabled and new_jobs:
            if preempt(time, new_jobs):
                assign(time)

    unresolved = [
        {
            "request_id": job.request.request_id,
            "category": job.request.category,
            "arrival_minutes": job.request.arrival_minutes,
            "queued_minutes_at_horizon": last_time - job.request.arrival_minutes,
            "reason": "no future on-shift agent with the required skill",
            "preempted_count": job.preempted_count,
        }
        for job in sorted(waiting, key=lambda job: job.request.request_id)
    ]
    stats = {
        "engine": "naive_full_event_scan",
        "agents": len(states),
        "requests_total": len(requests),
        "requests_served": len(requests) - len(unresolved),
        "requests_unresolved": len(unresolved),
        "preemptions": preemptions,
        "max_waiting": max_waiting,
        "last_event_time_minutes": last_time,
        "additions_per_shift": additions,
        "policy": policy_text(config),
    }
    peak_requests = [
        request
        for request in requests
        if config.analysis_origin_minutes
        <= request.arrival_minutes
        < config.analysis_end_minutes
    ]
    category_metrics = summarize_categories(peak_requests, assignments, config)
    per_request = []
    for request in sorted(
        requests, key=lambda item: (item.arrival_minutes, item.request_id)
    ):
        assignment = assignments.get(request.request_id)
        per_request.append(
            {
                "request_id": request.request_id,
                "category": request.category,
                "arrival_minutes": request.arrival_minutes,
                "service_minutes": request.service_minutes,
                "required_skill": request.required_skill,
                "agent_id": assignment["agent_id"] if assignment else None,
                "assigned_time_minutes": (
                    assignment["assigned_time_minutes"] if assignment else None
                ),
                "wait_minutes": assignment["wait_minutes"] if assignment else None,
                "served": assignment is not None,
                "in_analysis_window": (
                    config.analysis_origin_minutes
                    <= request.arrival_minutes
                    < config.analysis_end_minutes
                ),
            }
        )
    return SimulationResult(
        category_metrics=category_metrics,
        assignments=assignments,
        per_request=per_request,
        unresolved_requests=unresolved,
        stats=stats,
    )


def _equal_metric(left: Any, right: Any, tolerance: float) -> bool:
    if left is None or right is None:
        return left is right
    if isinstance(left, float) and isinstance(right, float):
        if math.isinf(left) or math.isinf(right):
            return left == right
        return abs(left - right) <= tolerance
    return left == right


def compare_simulations(
    main: SimulationResult,
    reference: SimulationResult,
    config: AppConfig,
) -> dict[str, Any]:
    tolerance = config.reference_tolerance_minutes
    category_diffs: list[dict[str, Any]] = []
    passed = True
    for category_name, main_metrics in main.category_metrics.items():
        ref_metrics = reference.category_metrics.get(category_name, {})
        checks = {
            "requests": main_metrics.get("requests") == ref_metrics.get("requests"),
            "unresolved_requests": (
                main_metrics.get("unresolved_requests")
                == ref_metrics.get("unresolved_requests")
            ),
            "mean_wait_minutes": _equal_metric(
                main_metrics.get("mean_wait_minutes"),
                ref_metrics.get("mean_wait_minutes"),
                tolerance,
            ),
            "p50": _equal_metric(
                main_metrics.get("wait_quantiles_minutes", {}).get("p50"),
                ref_metrics.get("wait_quantiles_minutes", {}).get("p50"),
                tolerance,
            ),
            "p90": _equal_metric(
                main_metrics.get("wait_quantiles_minutes", {}).get("p90"),
                ref_metrics.get("wait_quantiles_minutes", {}).get("p90"),
                tolerance,
            ),
            "p95": _equal_metric(
                main_metrics.get("wait_quantiles_minutes", {}).get("p95"),
                ref_metrics.get("wait_quantiles_minutes", {}).get("p95"),
                tolerance,
            ),
            "sla_attainment": _equal_metric(
                main_metrics.get("sla_attainment"),
                ref_metrics.get("sla_attainment"),
                tolerance,
            ),
        }
        if not all(checks.values()):
            passed = False
            category_diffs.append(
                {
                    "category": category_name,
                    "failed_checks": [key for key, value in checks.items() if not value],
                    "main": main_metrics,
                    "reference": ref_metrics,
                }
            )

    request_diffs: list[dict[str, Any]] = []
    main_by_id = {row["request_id"]: row for row in main.per_request}
    ref_by_id = {row["request_id"]: row for row in reference.per_request}
    for request_id, main_row in main_by_id.items():
        ref_row = ref_by_id.get(request_id)
        if ref_row is None:
            request_diffs.append(
                {
                    "request_id": request_id,
                    "reason": "missing from reference output",
                }
            )
            continue
        main_wait = main_row.get("wait_minutes")
        ref_wait = ref_row.get("wait_minutes")
        main_assigned = main_row.get("assigned_time_minutes")
        ref_assigned = ref_row.get("assigned_time_minutes")
        if not (
            _equal_metric(main_wait, ref_wait, tolerance)
            and _equal_metric(main_assigned, ref_assigned, tolerance)
            and main_row.get("agent_id") == ref_row.get("agent_id")
        ):
            request_diffs.append(
                {
                    "request_id": request_id,
                    "category": main_row.get("category"),
                    "main_wait_minutes": main_wait,
                    "reference_wait_minutes": ref_wait,
                    "main_agent_id": main_row.get("agent_id"),
                    "reference_agent_id": ref_row.get("agent_id"),
                }
            )
    if request_diffs:
        passed = False
    return {
        "passed": passed,
        "engine_pair": {
            "main": main.stats["engine"],
            "reference": reference.stats["engine"],
        },
        "wait_tolerance_minutes": tolerance,
        "category_comparison": "passed" if not category_diffs else "failed",
        "request_comparison": {
            "passed": not request_diffs,
            "difference_count": len(request_diffs),
            "differences": request_diffs[:20],
        },
        "category_differences": category_diffs,
        "allowed_difference_source": (
            "Only deterministic event-order conventions are allowed. Both engines use "
            "completion-before-arrival batching, category-priority assignment, and the "
            "same agent selection key."
        ),
    }
