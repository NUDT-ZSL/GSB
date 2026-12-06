"""Domain models and JSON projections for the batch planner."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from .util import json_number, ratio, reason_text


@dataclass(frozen=True)
class Job:
    event_seq: int
    job_id: str
    arrival_time: Decimal
    audio_duration: Decimal
    target_text_length: Decimal
    priority: Decimal
    origin_window_no: int

    @property
    def effective_duration(self) -> Decimal:
        return self.audio_duration

    def order_key(self) -> tuple[Decimal, str, int]:
        return (self.arrival_time, self.job_id, self.event_seq)

    def to_dict(self, config: Any | None = None) -> dict[str, Any]:
        value = {
            "event_seq": self.event_seq,
            "job_id": self.job_id,
            "arrival_time": json_number(self.arrival_time),
            "audio_duration": json_number(self.audio_duration),
            "effective_duration": json_number(self.effective_duration),
            "target_text_length": json_number(self.target_text_length),
            "priority": json_number(self.priority),
            "origin_window_no": self.origin_window_no,
        }
        if config is not None:
            value["original_arrival_time"] = json_number(self.arrival_time)
        return value


@dataclass(frozen=True)
class BatchMetrics:
    member_count: int
    occupied_duration: Decimal
    effective_duration: Decimal
    fill_duration: Decimal
    hole_duration: Decimal
    hole_rate: Decimal
    fill_utilization: Decimal
    fill_cost: Decimal

    @classmethod
    def calculate(cls, jobs: list[Job], unit_price: Decimal) -> "BatchMetrics":
        if not jobs:
            return cls(0, Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0))
        occupied = max(job.audio_duration for job in jobs)
        effective = sum((job.effective_duration for job in jobs), Decimal(0))
        fill = Decimal(len(jobs)) * occupied
        hole = fill - effective
        return cls(
            member_count=len(jobs),
            occupied_duration=occupied,
            effective_duration=effective,
            fill_duration=fill,
            hole_duration=hole,
            hole_rate=ratio(hole, fill),
            fill_utilization=ratio(effective, fill),
            fill_cost=fill * unit_price,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "member_count": self.member_count,
            "occupied_duration": json_number(self.occupied_duration),
            "effective_duration": json_number(self.effective_duration),
            "fill_duration": json_number(self.fill_duration),
            "hole_duration": json_number(self.hole_duration),
            "hole_rate": json_number(self.hole_rate),
            "fill_utilization": json_number(self.fill_utilization),
            "fill_cost": json_number(self.fill_cost),
        }


@dataclass
class BatchMember:
    job: Job
    position: int
    cost_allocation: Decimal
    hole_allocation: Decimal
    fill_contribution: Decimal
    carried_over: bool

    @classmethod
    def build(
        cls,
        job: Job,
        position: int,
        occupied_duration: Decimal,
        fill_duration: Decimal,
        unit_price: Decimal,
        carried_over: bool,
    ) -> "BatchMember":
        return cls(
            job=job,
            position=position,
            cost_allocation=occupied_duration * unit_price,
            hole_allocation=(occupied_duration - job.effective_duration) * unit_price,
            fill_contribution=ratio(job.effective_duration, fill_duration),
            carried_over=carried_over,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "position": self.position,
            "job_id": self.job.job_id,
            "event_seq": self.job.event_seq,
            "original_arrival_time": json_number(self.job.arrival_time),
            "origin_window_no": self.job.origin_window_no,
            "audio_duration": json_number(self.job.audio_duration),
            "effective_duration": json_number(self.job.effective_duration),
            "target_text_length": json_number(self.job.target_text_length),
            "priority": json_number(self.job.priority),
            "cost_allocation": json_number(self.cost_allocation),
            "hole_allocation": json_number(self.hole_allocation),
            "fill_contribution": json_number(self.fill_contribution),
            "carried_over": self.carried_over,
        }


@dataclass
class Batch:
    batch_id: str
    window_no: int
    window_start: Decimal
    window_end: Decimal
    dispatch_start: Decimal
    dispatch_end: Decimal
    sequence_within_window: int
    parent_batch_id: str | None
    split_depth: int
    capacity: int
    metrics: BatchMetrics
    cost_limit: Decimal
    within_cost_limit: bool
    members: list[BatchMember]
    capacity_chunk_index: int = 1
    generated_by: str = "within_limit"

    @property
    def member_count(self) -> int:
        return self.metrics.member_count

    @property
    def job_ids(self) -> list[str]:
        return [member.job.job_id for member in self.members]

    def to_dict(self) -> dict[str, Any]:
        value = {
            "batch_id": self.batch_id,
            "window_no": self.window_no,
            "window_start": json_number(self.window_start),
            "window_end": json_number(self.window_end),
            "dispatch_start": json_number(self.dispatch_start),
            "dispatch_end": json_number(self.dispatch_end),
            "sequence_within_window": self.sequence_within_window,
            "parent_batch_id": self.parent_batch_id,
            "split_depth": self.split_depth,
            "capacity": self.capacity,
            "capacity_chunk_index": self.capacity_chunk_index,
            "cost_limit": json_number(self.cost_limit),
            "within_cost_limit": self.within_cost_limit,
            "generated_by": self.generated_by,
        }
        value.update(self.metrics.to_dict())
        value["job_order"] = self.job_ids
        value["members"] = [member.to_dict() for member in self.members]
        return value


@dataclass
class Candidate:
    candidate_id: str
    window_no: int
    window_start: Decimal
    window_end: Decimal
    metrics: BatchMetrics
    cost_limit: Decimal
    within_cost_limit: bool
    status: str
    member_job_ids: list[str]
    child_batch_ids: list[str] = field(default_factory=list)
    deferred_job_ids: list[str] = field(default_factory=list)
    contribution_details: list[dict[str, Any]] = field(default_factory=list)
    retention_order: list[str] = field(default_factory=list)
    capacity_chunk_index: int = 1

    def to_dict(self) -> dict[str, Any]:
        value = {
            "candidate_id": self.candidate_id,
            "window_no": self.window_no,
            "window_start": json_number(self.window_start),
            "window_end": json_number(self.window_end),
            "cost_limit": json_number(self.cost_limit),
            "within_cost_limit": self.within_cost_limit,
            "status": self.status,
            "capacity_chunk_index": self.capacity_chunk_index,
            "member_job_ids": self.member_job_ids,
            "child_batch_ids": self.child_batch_ids,
            "deferred_job_ids": self.deferred_job_ids,
            "contribution_details": self.contribution_details,
            "retention_order": self.retention_order,
        }
        value.update(self.metrics.to_dict())
        return value


@dataclass
class Deferral:
    from_window_no: int
    to_window_no: int
    reason_code: str
    reason_text: str
    candidate_id: str
    fill_cost_before: Decimal
    cost_limit: Decimal
    member_fill_contribution: Decimal | None = None
    retention_rank: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "from_window_no": self.from_window_no,
            "to_window_no": self.to_window_no,
            "reason_code": self.reason_code,
            "reason": self.reason_text,
            "candidate_id": self.candidate_id,
            "fill_cost_before": json_number(self.fill_cost_before),
            "cost_limit": json_number(self.cost_limit),
            "member_fill_contribution": (
                json_number(self.member_fill_contribution)
                if self.member_fill_contribution is not None
                else None
            ),
            "retention_rank": self.retention_rank,
        }


@dataclass
class Decision:
    event_seq: int
    job_id: str
    outcome: str
    reason_code: str | None
    reason: str | None
    origin_window_no: int | None
    target_window_no: int | None
    target_batch_id: str | None
    original_arrival_time: Decimal | None
    priority: Decimal | None
    deferred: bool
    defer_history: list[Deferral] = field(default_factory=list)
    validation_error_code: str | None = None
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_seq": self.event_seq,
            "job_id": self.job_id,
            "outcome": self.outcome,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "origin_window_no": self.origin_window_no,
            "target_window_no": self.target_window_no,
            "target_batch_id": self.target_batch_id,
            "original_arrival_time": (
                json_number(self.original_arrival_time)
                if self.original_arrival_time is not None
                else None
            ),
            "priority": json_number(self.priority) if self.priority is not None else None,
            "deferred": self.deferred,
            "defer_history": [item.to_dict() for item in self.defer_history],
            "validation_error_code": self.validation_error_code,
            "details": self.details,
            "reason_text": self.reason,
        }


@dataclass
class ValidationIssue:
    error_code: str
    job_id: str
    event_seq: int
    field: str | None
    value: Any
    message: str
    stage: str = "event"

    def to_dict(self) -> dict[str, Any]:
        return {
            "error_code": self.error_code,
            "job_id": self.job_id,
            "event_seq": self.event_seq,
            "field": self.field,
            "value": self.value,
            "message": self.message,
            "stage": self.stage,
        }


@dataclass
class ConservationCheck:
    check_id: str
    scope: str
    window_no: int
    reference_id: str
    parent_cost: Decimal
    child_cost: Decimal
    delta: Decimal
    tolerance: Decimal
    status: str
    child_batch_ids: list[str]
    deferred_job_ids: list[str]
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "scope": self.scope,
            "window_no": self.window_no,
            "reference_id": self.reference_id,
            "parent_cost": json_number(self.parent_cost),
            "child_cost": json_number(self.child_cost),
            "delta": json_number(self.delta),
            "tolerance": json_number(self.tolerance),
            "status": self.status,
            "child_batch_ids": self.child_batch_ids,
            "deferred_job_ids": self.deferred_job_ids,
            "details": self.details,
        }


@dataclass
class RunResult:
    run_id: str
    seed: int | None
    config: Any
    input_events: list[dict[str, Any]]
    jobs: list[Job]
    batches: list[Batch]
    candidates: list[Candidate]
    decisions: list[Decision]
    validation_errors: list[ValidationIssue]
    conservation_checks: list[ConservationCheck]
    summary: dict[str, Any]
    recompute: dict[str, Any]
    comparison: dict[str, Any] | None = None

    def window_numbers(self) -> list[int]:
        return sorted({batch.window_no for batch in self.batches})

    def timeline(self) -> list[dict[str, Any]]:
        windows: list[dict[str, Any]] = []
        by_window: dict[int, list[Batch]] = {}
        for batch in self.batches:
            by_window.setdefault(batch.window_no, []).append(batch)
        for window_no in sorted(by_window):
            batches = sorted(by_window[window_no], key=lambda item: item.sequence_within_window)
            first = batches[0]
            windows.append(
                {
                    "window_no": window_no,
                    "window_start": json_number(first.window_start),
                    "window_end": json_number(first.window_end),
                    "batch_count": len(batches),
                    "batches": [
                        {
                            "batch_id": batch.batch_id,
                            "sequence_within_window": batch.sequence_within_window,
                            "dispatch_start": json_number(batch.dispatch_start),
                            "dispatch_end": json_number(batch.dispatch_end),
                            "occupied_duration": json_number(batch.metrics.occupied_duration),
                            "member_count": batch.metrics.member_count,
                            "fill_cost": json_number(batch.metrics.fill_cost),
                            "job_order": batch.job_ids,
                            "members": [member.job.job_id for member in batch.members],
                        }
                        for batch in batches
                    ],
                }
            )
        return windows

    def cost_ledger(self) -> list[dict[str, Any]]:
        ledger: list[dict[str, Any]] = []
        for batch in sorted(self.batches, key=lambda item: (item.window_no, item.sequence_within_window)):
            record = {
                "batch_id": batch.batch_id,
                "window_no": batch.window_no,
                "window_start": json_number(batch.window_start),
                "window_end": json_number(batch.window_end),
                "dispatch_start": json_number(batch.dispatch_start),
                "dispatch_end": json_number(batch.dispatch_end),
                "parent_batch_id": batch.parent_batch_id,
            }
            record.update(batch.metrics.to_dict())
            record["cost_limit"] = json_number(batch.cost_limit)
            record["within_cost_limit"] = batch.within_cost_limit
            record["job_cost_allocation"] = [
                {
                    "job_id": member.job.job_id,
                    "position": member.position,
                    "cost_allocation": json_number(member.cost_allocation),
                    "hole_allocation": json_number(member.hole_allocation),
                    "fill_contribution": json_number(member.fill_contribution),
                }
                for member in batch.members
            ]
            ledger.append(record)
        return ledger

    def to_dict(self) -> dict[str, Any]:
        value = {
            "schema_version": "1.0",
            "status": self.summary.get("status", "OK"),
            "run_id": self.run_id,
            "seed": self.seed,
            "config": self.config.to_dict(),
            "summary": self.summary,
            "timeline": self.timeline(),
            "batches": [batch.to_dict() for batch in self.batches],
            "cost_ledger": self.cost_ledger(),
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "decisions": [decision.to_dict() for decision in self.decisions],
            "validation_errors": [issue.to_dict() for issue in self.validation_errors],
            "conservation": [check.to_dict() for check in self.conservation_checks],
            "recompute": self.recompute,
            "events": self.input_events,
        }
        if self.comparison is not None:
            value["comparison"] = self.comparison
        return value

