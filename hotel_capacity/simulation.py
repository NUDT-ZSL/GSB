from __future__ import annotations

import heapq
import itertools
from dataclasses import dataclass
from typing import Any, Callable

from .config import AppConfig
from .metrics import summarize_categories
from .models import Agent, Request, ServiceJob, Shift, SimulationResult


@dataclass
class AgentState:
    agent: Agent
    job: ServiceJob | None = None
    completion_time: float | None = None


def build_agents(shifts: list[Shift]) -> list[Agent]:
    agents: list[Agent] = []
    for shift in sorted(shifts, key=lambda item: (item.start_minutes, item.shift_id)):
        for index in range(1, shift.headcount + 1):
            agents.append(
                Agent(
                    agent_id=f"{shift.shift_id}#{index:03d}",
                    shift_id=shift.shift_id,
                    start_minutes=shift.start_minutes,
                    end_minutes=shift.end_minutes,
                    skills=frozenset(shift.skills),
                )
            )
    return agents


def apply_additions(shifts: list[Shift], additions: dict[str, int]) -> list[Shift]:
    expanded: list[Shift] = []
    for shift in shifts:
        extra = int(additions.get(shift.shift_id, 0))
        if extra < 0:
            raise ValueError(f"negative addition for shift {shift.shift_id}")
        expanded.append(
            Shift(
                shift_id=shift.shift_id,
                start_minutes=shift.start_minutes,
                end_minutes=shift.end_minutes,
                headcount=shift.headcount + extra,
                skills=shift.skills,
                source_index=shift.source_index,
            )
        )
    return expanded


def policy_text(config: AppConfig) -> dict[str, Any]:
    return {
        "event_order": [
            "all events at the same timestamp are collected before assignment",
            "completion releases are applied first",
            "arrivals are enqueued second",
            "highest category priority is assigned first; FIFO then request_id breaks ties",
            "agent selection: earliest shift end, then agent_id",
        ],
        "preemption_enabled": config.preemption_enabled,
        "in_service_preemption": (
            "a newly arrived higher-priority request may displace the lowest-priority "
            "in-service job when all suitable agents are busy; displaced work retains "
            "its remaining service time"
            if config.preemption_enabled
            else "not enabled; priority governs queue arbitration only"
        ),
        "shift_boundary": (
            "agents do not accept new work at or after shift end, but a job already "
            "started is allowed to finish"
        ),
        "abandonment": "not modeled",
    }


def _choose_agent(
    idle_states: list[AgentState], request: Request, policy: str
) -> AgentState:
    eligible = [
        state for state in idle_states if request.required_skill in state.agent.skills
    ]
    if policy == "lowest_id":
        return min(eligible, key=lambda state: state.agent.agent_id)
    return min(
        eligible,
        key=lambda state: (state.agent.end_minutes, state.agent.agent_id),
    )


def run_simulation(
    requests: list[Request],
    shifts: list[Shift],
    config: AppConfig,
    additions: dict[str, int] | None = None,
) -> SimulationResult:
    additions = additions or {}
    effective_shifts = apply_additions(shifts, additions)
    agents = build_agents(effective_shifts)
    states = {
        agent.agent_id: AgentState(agent=agent)
        for agent in agents
    }
    heap: list[tuple[float, int, int, Any]] = []
    sequence = itertools.count()
    job_counter = itertools.count(1)

    def push(time: float, kind: int, payload: Any) -> None:
        heapq.heappush(heap, (time, kind, next(sequence), payload))

    for request in sorted(
        requests, key=lambda item: (item.arrival_minutes, -item.priority, item.request_id)
    ):
        push(request.arrival_minutes, 2, request)
    for shift in effective_shifts:
        push(shift.start_minutes, 0, shift.shift_id)

    waiting: list[ServiceJob] = []
    jobs: dict[int, ServiceJob] = {}
    assignments: dict[str, dict[str, Any]] = {}
    preemption_count = 0
    max_waiting = 0
    event_count = 0
    last_event_time = 0.0

    def active(state: AgentState, time: float) -> bool:
        return (
            state.agent.start_minutes <= time < state.agent.end_minutes
            and state.agent.shift_id in {
                shift.shift_id for shift in effective_shifts
            }
        )

    def dispatch(time: float) -> None:
        nonlocal max_waiting
        while True:
            idle = [
                state
                for state in states.values()
                if state.job is None and active(state, time)
            ]
            if not idle or not waiting:
                break
            ordered = sorted(
                waiting,
                key=lambda job: (
                    -job.request.priority,
                    job.request.arrival_minutes,
                    job.request.request_id,
                ),
            )
            selected_job: ServiceJob | None = None
            selected_agent: AgentState | None = None
            for job in ordered:
                eligible = [
                    state
                    for state in idle
                    if job.request.required_skill in state.agent.skills
                ]
                if eligible:
                    selected_job = job
                    selected_agent = _choose_agent(
                        eligible, job.request, config.agent_selection
                    )
                    break
            if selected_job is None or selected_agent is None:
                break
            waiting.remove(selected_job)
            selected_agent.job = selected_job
            selected_agent.completion_time = time + selected_job.remaining_minutes
            assignments[selected_job.request.request_id] = {
                "agent_id": selected_agent.agent.agent_id,
                "shift_id": selected_agent.agent.shift_id,
                "assigned_time_minutes": time,
                "wait_minutes": time - selected_job.request.arrival_minutes,
                "preempted_count": selected_job.preempted_count,
            }
            push(
                selected_agent.completion_time,
                1,
                (
                    selected_agent.agent.agent_id,
                    selected_job.job_id,
                    selected_agent.completion_time,
                ),
            )
        max_waiting = max(max_waiting, len(waiting))

    def preempt_for_arrivals(time: float, arrivals: list[ServiceJob]) -> int:
        nonlocal preemption_count
        count = 0
        ordered_arrivals = sorted(
            arrivals,
            key=lambda job: (
                -job.request.priority,
                job.request.arrival_minutes,
                job.request.request_id,
            ),
        )
        for high_job in ordered_arrivals:
            candidates: list[tuple[tuple[Any, ...], AgentState, ServiceJob]] = []
            for state in states.values():
                if state.job is None or state.completion_time is None:
                    continue
                victim = state.job
                if victim.request.priority >= high_job.request.priority:
                    continue
                if high_job.request.required_skill not in state.agent.skills:
                    continue
                key = (
                    victim.request.priority,
                    -(state.completion_time - time),
                    state.agent.agent_id,
                )
                candidates.append((key, state, victim))
            if not candidates:
                continue
            _, victim_state, victim_job = min(candidates, key=lambda item: item[0])
            victim_job.remaining_minutes = max(
                0.0, victim_state.completion_time - time
            )
            victim_job.preempted_count += 1
            victim_state.job = None
            victim_state.completion_time = None
            waiting.append(victim_job)
            preemption_count += 1
            count += 1
        return count

    while heap:
        time = heap[0][0]
        batch: list[tuple[float, int, int, Any]] = []
        while heap and heap[0][0] == time:
            batch.append(heapq.heappop(heap))
        event_count += len(batch)
        last_event_time = max(last_event_time, time)
        arrivals: list[ServiceJob] = []

        completions = [item for item in batch if item[1] == 1]
        for _, _, _, payload in completions:
            agent_id, job_id, completion_time = payload
            if completion_time != time:
                continue
            state = states[agent_id]
            if state.job is not None and state.job.job_id == job_id:
                state.job = None
                state.completion_time = None
        completions = [item for item in batch if item[1] == 0]
        for _ in completions:
            pass

        arrival_events = [item for item in batch if item[1] == 2]
        for _, _, _, request in arrival_events:
            job = ServiceJob(
                request=request,
                queued_since_minutes=request.arrival_minutes,
                remaining_minutes=request.service_minutes,
                job_id=next(job_counter),
            )
            jobs[job.job_id] = job
            waiting.append(job)
            arrivals.append(job)

        dispatch(time)
        if config.preemption_enabled and arrivals:
            before = preemption_count
            preempt_for_arrivals(time, arrivals)
            if preemption_count > before:
                dispatch(time)

    unresolved: list[dict[str, Any]] = []
    if waiting:
        pending = sorted(
            waiting,
            key=lambda job: (
                -job.request.priority,
                job.request.arrival_minutes,
                job.request.request_id,
            ),
        )
        for job in pending:
            unresolved.append(
                {
                    "request_id": job.request.request_id,
                    "category": job.request.category,
                    "arrival_minutes": job.request.arrival_minutes,
                    "queued_minutes_at_horizon": last_event_time
                    - job.request.arrival_minutes,
                    "reason": "no future on-shift agent with the required skill",
                    "preempted_count": job.preempted_count,
                }
            )

    served_all = len(requests) - len(unresolved)
    stats = {
        "engine": "event_heap_full_trace",
        "seed": int(config.sensitivity.get("seed", 0)),
        "agents": len(agents),
        "events_processed": event_count,
        "requests_total": len(requests),
        "requests_served": served_all,
        "requests_unresolved": len(unresolved),
        "preemptions": preemption_count,
        "max_waiting": max_waiting,
        "last_event_time_minutes": last_event_time,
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


SimulationFunction = Callable[
    [list[Request], list[Shift], AppConfig, dict[str, int] | None],
    SimulationResult,
]
