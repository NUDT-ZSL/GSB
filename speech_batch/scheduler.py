"""Deterministic batch-window planner, cost accounting, and recomputation comparison."""

from __future__ import annotations

import copy
import hashlib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .config import SchedulerConfig
from .models import (
    Batch,
    BatchMember,
    BatchMetrics,
    Candidate,
    ConservationCheck,
    Decision,
    Deferral,
    Job,
    RunResult,
    ValidationIssue,
)
from .util import (
    ZERO,
    as_decimal,
    canonical_json,
    decimal_text,
    json_number,
    ratio,
    reason_text,
    safe_json_value,
)
from .validation import validate_events


class ReuseError(RuntimeError):
    """Raised when a requested prefix cannot be reused without changing prior state."""


@dataclass
class _Pending:
    job: Job
    history: list[Deferral] = field(default_factory=list)

    @property
    def last_reason(self) -> str | None:
        return self.history[-1].reason_code if self.history else None


def _window_start(window_no: int, width: Decimal) -> Decimal:
    return Decimal(window_no - 1) * width


def _window_end(window_no: int, width: Decimal) -> Decimal:
    return Decimal(window_no) * width


def _run_id(seed: int | None, config: SchedulerConfig, events: list[Any]) -> str:
    payload = {
        "seed": seed,
        "config": config.to_dict(),
        "events": safe_json_value(events),
    }
    digest = hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()
    return f"run-{digest[:20]}"


def _decision_for_scheduled(
    job: Job,
    pending: _Pending | None,
    target_window_no: int,
    batch_id: str,
    chunk_index: int,
    split: bool,
) -> Decision:
    details: dict[str, Any] = {
        "capacity_chunk_index": chunk_index,
        "assigned_after_cost_split": split,
    }
    if pending is not None and pending.history:
        return Decision(
            event_seq=job.event_seq,
            job_id=job.job_id,
            outcome="DEFERRED_THEN_SCHEDULED",
            reason_code=pending.last_reason,
            reason=reason_text(pending.last_reason),
            origin_window_no=job.origin_window_no,
            target_window_no=target_window_no,
            target_batch_id=batch_id,
            original_arrival_time=job.arrival_time,
            priority=job.priority,
            deferred=True,
            defer_history=list(pending.history),
            details=details,
        )

    if chunk_index > 1:
        return Decision(
            event_seq=job.event_seq,
            job_id=job.job_id,
            outcome="SCHEDULED_AFTER_SPLIT" if split else "SCHEDULED",
            reason_code="CAPACITY_SHORTAGE",
            reason=reason_text("CAPACITY_SHORTAGE"),
            origin_window_no=job.origin_window_no,
            target_window_no=target_window_no,
            target_batch_id=batch_id,
            original_arrival_time=job.arrival_time,
            priority=job.priority,
            deferred=False,
            details=details,
        )

    return Decision(
        event_seq=job.event_seq,
        job_id=job.job_id,
        outcome="SCHEDULED_AFTER_SPLIT" if split else "SCHEDULED",
        reason_code=None,
        reason=None,
        origin_window_no=job.origin_window_no,
        target_window_no=target_window_no,
        target_batch_id=batch_id,
        original_arrival_time=job.arrival_time,
        priority=job.priority,
        deferred=False,
        details=details,
    )


def _build_batch_members(
    jobs: list[Job],
    metrics: BatchMetrics,
    config: SchedulerConfig,
    pending_ids: set[str],
) -> list[BatchMember]:
    members: list[BatchMember] = []
    for position, job in enumerate(sorted(jobs, key=lambda item: item.order_key()), start=1):
        members.append(
            BatchMember.build(
                job=job,
                position=position,
                occupied_duration=metrics.occupied_duration,
                fill_duration=metrics.fill_duration,
                unit_price=config.cost_unit_price,
                carried_over=job.job_id in pending_ids,
            )
        )
    return members


class Scheduler:
    """Runs deterministic batching over a logical event stream."""

    def __init__(self, config: SchedulerConfig):
        self.config = config

    def run(
        self,
        raw_events: list[Any],
        seed: int | None = None,
        *,
        reuse_result: RunResult | None = None,
        reuse_through_window_no: int | None = None,
    ) -> RunResult:
        jobs, issue_list = validate_events(raw_events, self.config)
        safe_events = safe_json_value(raw_events)

        jobs_by_origin: dict[int, list[Job]] = defaultdict(list)
        for job in jobs:
            jobs_by_origin[job.origin_window_no].append(job)
        for window_jobs in jobs_by_origin.values():
            window_jobs.sort(key=lambda item: item.order_key())

        if jobs:
            first_window_no = min(job.origin_window_no for job in jobs)
            last_window_no = max(job.origin_window_no for job in jobs) + self.config.drain_windows
        else:
            first_window_no = 1
            last_window_no = 0

        batches: list[Batch] = []
        candidates: list[Candidate] = []
        decisions: list[Decision] = []
        reused_through = 0
        reused_windows: list[int] = []
        recomputed_windows: list[int] = []

        if reuse_result is not None:
            if reuse_through_window_no is None:
                raise ValueError("reuse_through_window_no is required when reusing a prior result")
            reused_through = reuse_through_window_no
            unsafe = [
                decision
                for decision in reuse_result.decisions
                if decision.origin_window_no is not None
                and decision.origin_window_no <= reused_through
                and not (
                    decision.outcome == "REJECTED"
                    and decision.reason_code == "WINDOW_CLOSED"
                )
                and (decision.target_window_no or 0) > reused_through
            ]
            if unsafe:
                first_unsafe = min((item.origin_window_no or 1) for item in unsafe)
                raise ReuseError(
                    f"prefix through window {reused_through} is not stable; "
                    f"job {unsafe[0].job_id} from window {first_unsafe} crosses the boundary"
                )
            batches.extend(
                copy.deepcopy(batch)
                for batch in reuse_result.batches
                if batch.window_no <= reused_through
            )
            candidates.extend(
                copy.deepcopy(candidate)
                for candidate in reuse_result.candidates
                if candidate.window_no <= reused_through
            )
            decisions.extend(
                copy.deepcopy(decision)
                for decision in reuse_result.decisions
                if decision.origin_window_no is not None
                and decision.origin_window_no <= reused_through
            )
            reused_windows = list(range(first_window_no, reused_through + 1))

        start_window_no = reused_through + 1 if reuse_result is not None else first_window_no
        if last_window_no >= start_window_no:
            recomputed_windows = list(range(start_window_no, last_window_no + 1))
        pending: dict[str, _Pending] = {}

        for window_no in range(start_window_no, last_window_no + 1):
            window_start = _window_start(window_no, self.config.window_length)
            window_end = _window_end(window_no, self.config.window_length)
            incoming = list(jobs_by_origin.get(window_no, []))

            pending_jobs = sorted(pending.values(), key=lambda item: item.job.order_key())
            pending.clear()
            pending_meta: dict[str, _Pending] = {item.job.job_id: item for item in pending_jobs}

            cohort = [item.job for item in pending_jobs] + incoming
            cohort.sort(key=lambda item: item.order_key())

            if not cohort:
                continue

            for offset in range(0, len(cohort), self.config.capacity):
                chunk = cohort[offset : offset + self.config.capacity]
                chunk_index = offset // self.config.capacity + 1
                candidate_id = f"W{window_no:04d}-C{chunk_index:02d}"
                metrics = BatchMetrics.calculate(chunk, self.config.cost_unit_price)
                within_limit = metrics.fill_cost <= self.config.cost_limit
                contribution = {
                    job.job_id: ratio(job.effective_duration, metrics.fill_duration)
                    for job in chunk
                }
                ranked = sorted(
                    chunk,
                    key=lambda job: (
                        -job.priority,
                        -contribution[job.job_id],
                        job.arrival_time,
                        job.job_id,
                        job.event_seq,
                    ),
                )
                retention_rank = {
                    job.job_id: rank
                    for rank, job in enumerate(ranked, start=1)
                }
                contribution_details = [
                    {
                        "job_id": job.job_id,
                        "priority": json_number(job.priority),
                        "effective_duration": json_number(job.effective_duration),
                        "fill_contribution": json_number(contribution[job.job_id]),
                        "retention_rank": retention_rank[job.job_id],
                    }
                    for job in sorted(chunk, key=lambda item: item.order_key())
                ]
                candidate = Candidate(
                    candidate_id=candidate_id,
                    window_no=window_no,
                    window_start=window_start,
                    window_end=window_end,
                    metrics=metrics,
                    cost_limit=self.config.cost_limit,
                    within_cost_limit=within_limit,
                    status="SCHEDULED" if within_limit else "SPLIT",
                    member_job_ids=[job.job_id for job in sorted(chunk, key=lambda item: item.order_key())],
                    capacity_chunk_index=chunk_index,
                    contribution_details=contribution_details,
                    retention_order=[job.job_id for job in ranked],
                )
                candidates.append(candidate)

                if within_limit:
                    await_ids = {job.job_id for job in chunk if job.job_id in pending_meta}
                    batch = Batch(
                        batch_id=candidate_id,
                        window_no=window_no,
                        window_start=window_start,
                        window_end=window_end,
                        dispatch_start=window_start,
                        dispatch_end=window_start,
                        sequence_within_window=0,
                        parent_batch_id=None,
                        split_depth=0,
                        capacity=self.config.capacity,
                        metrics=metrics,
                        cost_limit=self.config.cost_limit,
                        within_cost_limit=True,
                        members=_build_batch_members(
                            chunk, metrics, self.config, await_ids
                        ),
                        capacity_chunk_index=chunk_index,
                        generated_by="within_limit",
                    )
                    batches.append(batch)
                    candidate.child_batch_ids.append(batch.batch_id)
                    for job in chunk:
                        decisions.append(
                            _decision_for_scheduled(
                                job,
                                pending_meta.get(job.job_id),
                                window_no,
                                batch.batch_id,
                                chunk_index,
                                split=False,
                            )
                        )
                    continue

                child_groups: list[list[Job]] = []
                deferred_jobs: list[Job] = []
                deferral_reasons: dict[str, str] = {}
                for job in ranked:
                    best_index: int | None = None
                    best_cost: Decimal | None = None
                    for child_index, child_jobs in enumerate(child_groups):
                        prospective = child_jobs + [job]
                        prospective_metrics = BatchMetrics.calculate(
                            prospective, self.config.cost_unit_price
                        )
                        if (
                            prospective_metrics.member_count <= self.config.capacity
                            and prospective_metrics.fill_cost <= self.config.cost_limit
                        ):
                            if best_cost is None or prospective_metrics.fill_cost < best_cost:
                                best_cost = prospective_metrics.fill_cost
                                best_index = child_index

                    if best_index is not None:
                        child_groups[best_index].append(job)
                        continue

                    has_higher_priority = any(
                        existing.priority > job.priority
                        for child_jobs in child_groups
                        for existing in child_jobs
                    )
                    if has_higher_priority:
                        deferred_jobs.append(job)
                        deferral_reasons[job.job_id] = "PRIORITY_EVICTION"
                    elif len(child_groups) < self.config.max_split_children:
                        child_groups.append([job])
                    else:
                        deferred_jobs.append(job)
                        deferral_reasons[job.job_id] = "COST_OVERFLOW_DEFERRED"

                candidate.status = "DEFERRED" if not child_groups else "SPLIT"
                candidate.deferred_job_ids = [job.job_id for job in deferred_jobs]

                for child_index, child_jobs in enumerate(child_groups, start=1):
                    child_id = f"{candidate_id}-S{child_index:02d}"
                    child_metrics = BatchMetrics.calculate(
                        child_jobs, self.config.cost_unit_price
                    )
                    if child_metrics.fill_cost > self.config.cost_limit:
                        raise AssertionError(
                            f"internal error: child batch {child_id} exceeds the cost limit"
                        )
                    child_pending_ids = {
                        job.job_id for job in child_jobs if job.job_id in pending_meta
                    }
                    child = Batch(
                        batch_id=child_id,
                        window_no=window_no,
                        window_start=window_start,
                        window_end=window_end,
                        dispatch_start=window_start,
                        dispatch_end=window_start,
                        sequence_within_window=0,
                        parent_batch_id=candidate_id,
                        split_depth=1,
                        capacity=self.config.capacity,
                        metrics=child_metrics,
                        cost_limit=self.config.cost_limit,
                        within_cost_limit=True,
                        members=_build_batch_members(
                            child_jobs, child_metrics, self.config, child_pending_ids
                        ),
                        capacity_chunk_index=chunk_index,
                        generated_by="cost_split",
                    )
                    batches.append(child)
                    candidate.child_batch_ids.append(child_id)
                    for job in child_jobs:
                        decisions.append(
                            _decision_for_scheduled(
                                job,
                                pending_meta.get(job.job_id),
                                window_no,
                                child_id,
                                chunk_index,
                                split=True,
                            )
                        )

                for job in deferred_jobs:
                    reason = deferral_reasons[job.job_id]
                    previous = pending_meta.get(job.job_id)
                    history = list(previous.history) if previous is not None else []
                    history.append(
                        Deferral(
                            from_window_no=window_no,
                            to_window_no=window_no + 1,
                            reason_code=reason,
                            reason_text=reason_text(reason) or reason,
                            candidate_id=candidate_id,
                            fill_cost_before=metrics.fill_cost,
                            cost_limit=self.config.cost_limit,
                            member_fill_contribution=contribution[job.job_id],
                            retention_rank=retention_rank[job.job_id],
                        )
                    )
                    pending[job.job_id] = _Pending(job=job, history=history)

        closed_target_window = last_window_no + 1
        for pending_item in sorted(pending.values(), key=lambda item: item.job.order_key()):
            decisions.append(
                Decision(
                    event_seq=pending_item.job.event_seq,
                    job_id=pending_item.job.job_id,
                    outcome="REJECTED",
                    reason_code="WINDOW_CLOSED",
                    reason=reason_text("WINDOW_CLOSED"),
                    origin_window_no=pending_item.job.origin_window_no,
                    target_window_no=closed_target_window,
                    target_batch_id=None,
                    original_arrival_time=pending_item.job.arrival_time,
                    priority=pending_item.job.priority,
                    deferred=True,
                    defer_history=list(pending_item.history),
                    details={
                        "last_open_window_no": last_window_no,
                        "closed_window_no": closed_target_window,
                    },
                )
            )

        batches.sort(key=lambda item: (item.window_no, item.dispatch_start, item.batch_id))
        self._assign_dispatch_timeline(batches)

        conservation_checks = self._build_conservation_checks(candidates, batches)
        summary = self._build_summary(
            raw_events=raw_events,
            jobs=jobs,
            batches=batches,
            candidates=candidates,
            decisions=decisions,
            validation_errors=issue_list,
            conservation_checks=conservation_checks,
            first_window_no=first_window_no,
            last_window_no=last_window_no,
        )
        recompute = {
            "mode": "local" if reuse_result is not None else "full",
            "reused_through_window_no": reused_through if reuse_result is not None else 0,
            "reused_window_numbers": reused_windows,
            "recomputed_window_numbers": recomputed_windows,
            "logical_window_range": (
                [first_window_no, last_window_no] if last_window_no >= first_window_no else []
            ),
        }
        decisions.sort(key=lambda item: (item.event_seq, item.job_id))
        candidates.sort(key=lambda item: (item.window_no, item.candidate_id))
        issue_list.sort(key=lambda item: (item.event_seq, item.error_code, item.field or ""))

        return RunResult(
            run_id=_run_id(seed, self.config, raw_events),
            seed=seed,
            config=self.config,
            input_events=safe_events,
            jobs=jobs,
            batches=batches,
            candidates=candidates,
            decisions=decisions,
            validation_errors=issue_list,
            conservation_checks=conservation_checks,
            summary=summary,
            recompute=recompute,
        )

    def _assign_dispatch_timeline(self, batches: list[Batch]) -> None:
        by_window: dict[int, list[Batch]] = defaultdict(list)
        for batch in batches:
            by_window[batch.window_no].append(batch)
        for window_no, window_batches in by_window.items():
            cursor = _window_start(window_no, self.config.window_length)
            for sequence, batch in enumerate(window_batches, start=1):
                batch.sequence_within_window = sequence
                batch.dispatch_start = cursor
                batch.dispatch_end = cursor + batch.metrics.occupied_duration
                cursor = batch.dispatch_end

    def _build_conservation_checks(
        self,
        candidates: list[Candidate],
        batches: list[Batch],
    ) -> list[ConservationCheck]:
        checks: list[ConservationCheck] = []
        batch_by_id = {batch.batch_id: batch for batch in batches}
        candidate_by_window: dict[int, list[Candidate]] = defaultdict(list)
        batch_by_window: dict[int, list[Batch]] = defaultdict(list)
        for candidate in candidates:
            candidate_by_window[candidate.window_no].append(candidate)
        for batch in batches:
            batch_by_window[batch.window_no].append(batch)

        for candidate in sorted(candidates, key=lambda item: (item.window_no, item.candidate_id)):
            child_batches = [
                batch_by_id[batch_id]
                for batch_id in candidate.child_batch_ids
                if batch_id in batch_by_id
            ]
            child_cost = sum((batch.metrics.fill_cost for batch in child_batches), ZERO)
            delta = candidate.metrics.fill_cost - child_cost
            conserved = abs(delta) <= self.config.cost_tolerance
            details: dict[str, Any] = {}
            if not conserved:
                details = {
                    "parent_occupied_duration": json_number(
                        candidate.metrics.occupied_duration
                    ),
                    "parent_fill_duration": json_number(candidate.metrics.fill_duration),
                    "child_batches": [
                        {
                            "batch_id": batch.batch_id,
                            "occupied_duration": json_number(
                                batch.metrics.occupied_duration
                            ),
                            "fill_duration": json_number(batch.metrics.fill_duration),
                            "fill_cost": json_number(batch.metrics.fill_cost),
                            "job_ids": batch.job_ids,
                            "job_cost_allocations": [
                                {
                                    "job_id": member.job.job_id,
                                    "cost_allocation": json_number(
                                        member.cost_allocation
                                    ),
                                    "hole_allocation": json_number(
                                        member.hole_allocation
                                    ),
                                }
                                for member in batch.members
                            ],
                        }
                        for batch in child_batches
                    ],
                    "deferred_jobs": [
                        {
                            "job_id": job_id,
                            "would_be_slot_cost_at_parent_duration": json_number(
                                candidate.metrics.occupied_duration
                                * self.config.cost_unit_price
                            ),
                        }
                        for job_id in candidate.deferred_job_ids
                    ],
                    "localization": "difference is caused by changed max-duration padding "
                    "or by members deferred out of the parent candidate",
                }
            checks.append(
                ConservationCheck(
                    check_id=f"CONS-{candidate.candidate_id}",
                    scope="candidate",
                    window_no=candidate.window_no,
                    reference_id=candidate.candidate_id,
                    parent_cost=candidate.metrics.fill_cost,
                    child_cost=child_cost,
                    delta=delta,
                    tolerance=self.config.cost_tolerance,
                    status="CONSERVED" if conserved else "MISMATCH",
                    child_batch_ids=list(candidate.child_batch_ids),
                    deferred_job_ids=list(candidate.deferred_job_ids),
                    details=details,
                )
            )

        for window_no in sorted(set(candidate_by_window) | set(batch_by_window)):
            parent_cost = sum(
                (candidate.metrics.fill_cost for candidate in candidate_by_window[window_no]),
                ZERO,
            )
            child_cost = sum(
                (batch.metrics.fill_cost for batch in batch_by_window[window_no]),
                ZERO,
            )
            delta = parent_cost - child_cost
            conserved = abs(delta) <= self.config.cost_tolerance
            details: dict[str, Any] = {}
            if not conserved:
                details = {
                    "candidate_ids": [
                        candidate.candidate_id
                        for candidate in candidate_by_window[window_no]
                    ],
                    "batch_ids": [
                        batch.batch_id for batch in batch_by_window[window_no]
                    ],
                    "candidate_checks": [
                        f"CONS-{candidate.candidate_id}"
                        for candidate in candidate_by_window[window_no]
                        if abs(
                            candidate.metrics.fill_cost
                            - sum(
                                (
                                    batch_by_id[batch_id].metrics.fill_cost
                                    for batch_id in candidate.child_batch_ids
                                    if batch_id in batch_by_id
                                ),
                                ZERO,
                            )
                        )
                        > self.config.cost_tolerance
                    ],
                }
            checks.append(
                ConservationCheck(
                    check_id=f"CONS-W{window_no:04d}",
                    scope="window",
                    window_no=window_no,
                    reference_id=f"W{window_no:04d}",
                    parent_cost=parent_cost,
                    child_cost=child_cost,
                    delta=delta,
                    tolerance=self.config.cost_tolerance,
                    status="CONSERVED" if conserved else "MISMATCH",
                    child_batch_ids=[batch.batch_id for batch in batch_by_window[window_no]],
                    deferred_job_ids=sorted(
                        {
                            job_id
                            for candidate in candidate_by_window[window_no]
                            for job_id in candidate.deferred_job_ids
                        }
                    ),
                    details=details,
                )
            )
        return checks

    def _build_summary(
        self,
        *,
        raw_events: list[Any],
        jobs: list[Job],
        batches: list[Batch],
        candidates: list[Candidate],
        decisions: list[Decision],
        validation_errors: list[ValidationIssue],
        conservation_checks: list[ConservationCheck],
        first_window_no: int,
        last_window_no: int,
    ) -> dict[str, Any]:
        scheduled = [
            decision
            for decision in decisions
            if decision.outcome in {"SCHEDULED", "SCHEDULED_AFTER_SPLIT"}
        ]
        deferred_then_scheduled = [
            decision
            for decision in decisions
            if decision.outcome == "DEFERRED_THEN_SCHEDULED"
        ]
        rejected = [
            decision for decision in decisions if decision.outcome == "REJECTED"
        ]
        reason_counts = Counter(
            decision.reason_code
            for decision in decisions
            if decision.reason_code is not None
        )
        error_counts = Counter(issue.error_code for issue in validation_errors)
        total_effective = sum(
            (batch.metrics.effective_duration for batch in batches), ZERO
        )
        total_fill = sum((batch.metrics.fill_duration for batch in batches), ZERO)
        total_hole = sum((batch.metrics.hole_duration for batch in batches), ZERO)
        total_cost = sum((batch.metrics.fill_cost for batch in batches), ZERO)
        mismatches = [
            check for check in conservation_checks if check.status == "MISMATCH"
        ]
        return {
            "status": "COMPLETED_WITH_VALIDATION_ERRORS"
            if validation_errors
            else "OK",
            "total_events": len(raw_events),
            "valid_jobs": len(jobs),
            "validated_out_jobs": len(validation_errors),
            "scheduled_jobs": len(scheduled),
            "deferred_then_scheduled_jobs": len(deferred_then_scheduled),
            "rejected_jobs": len(rejected),
            "jobs_with_defer_history": sum(
                1 for decision in decisions if decision.deferred
            ),
            "window_count": (
                len(range(first_window_no, last_window_no + 1))
                if last_window_no >= first_window_no
                else 0
            ),
            "batch_count": len(batches),
            "candidate_count": len(candidates),
            "total_effective_duration": json_number(total_effective),
            "total_fill_duration": json_number(total_fill),
            "total_hole_duration": json_number(total_hole),
            "average_hole_rate": json_number(ratio(total_hole, total_fill)),
            "total_fill_cost": json_number(total_cost),
            "reason_counts": dict(sorted(reason_counts.items())),
            "validation_error_counts": dict(sorted(error_counts.items())),
            "conservation_mismatch_count": len(mismatches),
            "conservation_mismatch_check_ids": [
                check.check_id for check in mismatches
            ],
        }


def _batch_signature(batch: Batch) -> tuple[Any, ...]:
    return (
        batch.batch_id,
        batch.window_no,
        batch.parent_batch_id,
        tuple(batch.job_ids),
        decimal_text(batch.metrics.occupied_duration),
        decimal_text(batch.metrics.effective_duration),
        decimal_text(batch.metrics.fill_duration),
        decimal_text(batch.metrics.hole_duration),
        decimal_text(batch.metrics.hole_rate),
        decimal_text(batch.metrics.fill_cost),
        batch.metrics.member_count,
        batch.within_cost_limit,
    )


def _decision_signature(decision: Decision) -> tuple[Any, ...]:
    return (
        decision.job_id,
        decision.outcome,
        decision.reason_code,
        decision.origin_window_no,
        decision.target_window_no,
        decision.target_batch_id,
        decision.deferred,
    )


def compare_runs(local: RunResult, full: RunResult) -> dict[str, Any]:
    """Compare local replay against a full recomputation, window by window."""
    local_by_window: dict[int, list[Batch]] = defaultdict(list)
    full_by_window: dict[int, list[Batch]] = defaultdict(list)
    local_decisions: dict[int, list[Decision]] = defaultdict(list)
    full_decisions: dict[int, list[Decision]] = defaultdict(list)
    for batch in local.batches:
        local_by_window[batch.window_no].append(batch)
    for batch in full.batches:
        full_by_window[batch.window_no].append(batch)
    for decision in local.decisions:
        if decision.origin_window_no is not None:
            local_decisions[decision.origin_window_no].append(decision)
    for decision in full.decisions:
        if decision.origin_window_no is not None:
            full_decisions[decision.origin_window_no].append(decision)

    all_windows = sorted(
        set(local_by_window)
        | set(full_by_window)
        | set(local_decisions)
        | set(full_decisions)
    )
    first_mismatch: int | None = None
    mismatch_details: dict[str, Any] | None = None
    for window_no in all_windows:
        local_batches = sorted(
            local_by_window.get(window_no, []),
            key=lambda item: (item.batch_id, item.job_ids),
        )
        full_batches = sorted(
            full_by_window.get(window_no, []),
            key=lambda item: (item.batch_id, item.job_ids),
        )
        local_sig = [_batch_signature(batch) for batch in local_batches]
        full_sig = [_batch_signature(batch) for batch in full_batches]
        local_dsig = [
            _decision_signature(item)
            for item in sorted(
                local_decisions.get(window_no, []),
                key=lambda item: (item.event_seq, item.job_id),
            )
        ]
        full_dsig = [
            _decision_signature(item)
            for item in sorted(
                full_decisions.get(window_no, []),
                key=lambda item: (item.event_seq, item.job_id),
            )
        ]
        if local_sig != full_sig or local_dsig != full_dsig:
            first_mismatch = window_no
            mismatch_details = {
                "window_no": window_no,
                "local_batch_signatures": local_sig,
                "full_batch_signatures": full_sig,
                "local_decision_signatures": local_dsig,
                "full_decision_signatures": full_dsig,
            }
            break

    total_local = (
        len(local.batches),
        len(local.decisions),
        decimal_text(
            sum((batch.metrics.fill_cost for batch in local.batches), ZERO)
        ),
        decimal_text(
            sum((batch.metrics.fill_duration for batch in local.batches), ZERO)
        ),
    )
    total_full = (
        len(full.batches),
        len(full.decisions),
        decimal_text(sum((batch.metrics.fill_cost for batch in full.batches), ZERO)),
        decimal_text(
            sum((batch.metrics.fill_duration for batch in full.batches), ZERO)
        ),
    )
    status = "CONSISTENT" if first_mismatch is None and total_local == total_full else "MISMATCH"
    return {
        "status": status,
        "first_mismatch_window_no": first_mismatch,
        "mismatch": mismatch_details,
        "compared_window_numbers": all_windows,
        "reused_window_numbers": local.recompute.get("reused_window_numbers", []),
        "recomputed_window_numbers": local.recompute.get(
            "recomputed_window_numbers", []
        ),
        "affected_from_window_no": (
            local.recompute.get("recomputed_window_numbers", [None])[0]
            if local.recompute.get("recomputed_window_numbers")
            else None
        ),
        "totals": {
            "local": list(total_local),
            "full": list(total_full),
        },
        "message": (
            "逐批一致"
            if status == "CONSISTENT"
            else f"首个不一致批窗：W{first_mismatch:04d}"
        ),
    }


def _first_window(result: RunResult) -> int:
    windows = [
        job.origin_window_no for job in result.jobs
    ] + [batch.window_no for batch in result.batches]
    return min(windows) if windows else 1


def _last_window(result: RunResult) -> int:
    windows = [job.origin_window_no for job in result.jobs] + [
        batch.window_no for batch in result.batches
    ]
    if not windows:
        return 0
    return max(windows) + result.config.drain_windows


def affected_from_window(
    old_result: RunResult,
    new_config: SchedulerConfig,
) -> int | None:
    """Find the first window whose local result can differ after a config change."""
    old_config = old_result.config
    if (
        new_config.window_length != old_config.window_length
        or new_config.capacity != old_config.capacity
        or new_config.cost_unit_price != old_config.cost_unit_price
        or new_config.drain_windows != old_config.drain_windows
        or new_config.max_split_children != old_config.max_split_children
    ):
        return _first_window(old_result)
    if new_config.cost_limit == old_config.cost_limit:
        return None

    affected: list[int] = []
    for batch in old_result.batches:
        if batch.metrics.fill_cost > new_config.cost_limit:
            affected.append(batch.window_no)
    for candidate in old_result.candidates:
        if (
            candidate.status in {"SPLIT", "DEFERRED"}
            or candidate.metrics.fill_cost > new_config.cost_limit
        ):
            affected.append(candidate.window_no)
    for decision in old_result.decisions:
        if decision.reason_code in {"COST_OVERFLOW_DEFERRED", "PRIORITY_EVICTION"}:
            if decision.origin_window_no is not None:
                affected.append(decision.origin_window_no)
        if (
            decision.outcome == "REJECTED"
            and decision.reason_code == "WINDOW_CLOSED"
            and decision.origin_window_no is not None
        ):
            affected.append(decision.origin_window_no)

    old_cost_errors = {
        issue.job_id
        for issue in old_result.validation_errors
        if issue.error_code == "E_COST_LIMIT_BELOW_THEORETICAL_COST"
    }
    new_jobs, new_errors = validate_events(old_result.input_events, new_config)
    new_cost_errors = {
        issue.job_id
        for issue in new_errors
        if issue.error_code == "E_COST_LIMIT_BELOW_THEORETICAL_COST"
    }
    if old_cost_errors != new_cost_errors:
        changed_ids = old_cost_errors ^ new_cost_errors
        for raw in old_result.input_events:
            if not isinstance(raw, dict):
                continue
            if str(raw.get("job_id")) in changed_ids:
                arrival = raw.get("arrival_time")
                try:
                    arrival_decimal = as_decimal(arrival, "arrival_time")
                    if arrival_decimal >= 0:
                        affected.append(
                            int(arrival_decimal / new_config.window_length) + 1
                        )
                except Exception:
                    pass

    return min(affected) if affected else None


def run_with_comparison(
    scheduler: Scheduler,
    raw_events: list[Any],
    seed: int | None,
    old_result: RunResult,
) -> RunResult:
    """Run a local replay from the first affected window and compare to a full run."""
    first_affected = affected_from_window(old_result, scheduler.config)
    first_window = _first_window(old_result)
    if first_affected is None:
        reuse_through = _last_window(old_result)
    else:
        reuse_through = max(0, first_affected - 1)
        if reuse_through < first_window - 1:
            reuse_through = first_window - 1

    local_result = scheduler.run(
        raw_events,
        seed=seed,
        reuse_result=old_result if reuse_through > 0 else None,
        reuse_through_window_no=reuse_through if reuse_through > 0 else None,
    )
    full_result = scheduler.run(raw_events, seed=seed)
    comparison = compare_runs(local_result, full_result)
    local_result.comparison = comparison
    local_result.recompute["old_run_id"] = old_result.run_id
    local_result.recompute["full_run_id"] = full_result.run_id
    return local_result

