"""Core data structures for the observatory admission arbiter.

All resource quantities are integer, quantised units.  The scheduler never
assumes a particular unit name; the unit labels are copied into the report.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


@dataclass(frozen=True, order=True, slots=True)
class Amount:
    """A CPU/memory quantity."""

    cpu: int
    memory: int

    def __add__(self, other: "Amount") -> "Amount":
        return Amount(self.cpu + other.cpu, self.memory + other.memory)

    def __sub__(self, other: "Amount") -> "Amount":
        return Amount(self.cpu - other.cpu, self.memory - other.memory)

    def fits(self, other: "Amount") -> bool:
        return self.cpu <= other.cpu and self.memory <= other.memory

    def max_zero(self) -> "Amount":
        return Amount(max(0, self.cpu), max(0, self.memory))

    def any_positive(self) -> bool:
        return self.cpu > 0 or self.memory > 0

    def as_dict(self) -> dict[str, int]:
        return {"cpu": self.cpu, "memory": self.memory}


ZERO = Amount(0, 0)


@dataclass(frozen=True, slots=True)
class NamespaceSpec:
    name: str
    base: Amount
    limit: Amount
    reclaim_priority: int = 0


@dataclass(frozen=True, slots=True)
class PlatformSpec:
    capacity: Amount
    namespace_order: tuple[str, ...]
    units: dict[str, str]
    day_length: int
    max_wait: int
    allow_pool_borrowing: bool
    namespaces: dict[str, NamespaceSpec]

    def ordered_names(self) -> tuple[str, ...]:
        return self.namespace_order


@dataclass(slots=True)
class Request:
    request_id: str
    namespace: str
    amount: Amount
    submit_time: int
    duration: int
    priority: int = 0
    max_wait: int = 30
    peak: bool | None = None
    source_index: int = 0
    canonical: str = ""
    duplicate_of: str | None = None


@dataclass(slots=True)
class Loan:
    loan_id: str
    lender: str | None
    borrower: str | None
    amount: Amount
    start_time: int
    expiry: int | None
    reclaim_priority: int = 0
    workload_ids: tuple[str, ...] = ()
    source_index: int = 0
    canonical: str = ""
    # Lifecycle fields.
    status: str = "pending"
    accepted: bool = False
    close_time: int | None = None
    close_reason: str = ""
    closed_by: str | None = None
    expired_at: int | None = None
    reclaimed_at: int | None = None
    protection_events: list[dict[str, Any]] = field(default_factory=list)
    decision_reason: str = ""
    decision_detail: str = ""
    original_expiry: int | None = None
    return_requested_at: int | None = None
    return_event_id: str | None = None
    implicit: bool = False

    @property
    def is_active(self) -> bool:
        return self.accepted and self.status in {
            "active",
            "expired_pending",
        }


@dataclass(slots=True)
class Workload:
    workload_id: str
    namespace: str
    amount: Amount
    start_time: int
    remaining_runtime: int
    loan_ids: tuple[str, ...] = ()
    source_index: int = 0
    canonical: str = ""
    actual_end: int | None = None
    finished_early: bool = False

    @property
    def nominal_end(self) -> int:
        return self.start_time + self.remaining_runtime

    @property
    def end_time(self) -> int:
        return self.nominal_end if self.actual_end is None else self.actual_end

    def active_at(self, time: int) -> bool:
        return self.start_time <= time < self.end_time


@dataclass(slots=True)
class Allocation:
    allocation_id: str
    namespace: str
    amount: Amount
    start_time: int
    end_time: int
    kind: str
    request_id: str | None = None
    workload_id: str | None = None

    def active_at(self, time: int) -> bool:
        return self.start_time <= time < self.end_time


@dataclass(frozen=True, slots=True)
class RecordEvent:
    """A non-request event (borrow, return, workload finish)."""

    kind: str
    time: int
    event_id: str
    payload: dict[str, Any]
    source_index: int
    canonical: str


@dataclass(slots=True)
class QueueEntry:
    request: Request
    enqueued_at: int
    enqueue_position: int
    last_reason: str
    last_detail: str
    last_position: int
    attempts: int = 0
    peak_label: bool = False


def total_amount(items: Iterable[Amount]) -> Amount:
    result = ZERO
    for item in items:
        result = result + item
    return result
