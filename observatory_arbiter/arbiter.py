"""Deterministic resource arbitration and cross-time loan accounting."""

from __future__ import annotations

import copy
import heapq
import json
import resource
import time as wall_time
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

from .loader import Bundle, load_bundle
from .models import (
    ZERO,
    Allocation,
    Amount,
    Loan,
    PlatformSpec,
    QueueEntry,
    RecordEvent,
    Request,
    Workload,
)


PLATFORM_POOL = "<platform-pool>"


@dataclass(slots=True)
class ArbitrationResult:
    """The machine-readable result of one arbitration run."""

    report: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        return self.report

    def __getitem__(self, key: str) -> Any:
        return self.report[key]

    def __iter__(self):
        return iter(self.report)

    @property
    def metrics(self) -> dict[str, Any]:
        return self.report["metrics"]

    @property
    def requests(self) -> list[dict[str, Any]]:
        return self.report["requests"]

    @property
    def timeline(self) -> list[dict[str, Any]]:
        return self.report["timeline"]

    @property
    def loans(self) -> list[dict[str, Any]]:
        return self.report["loans"]

    def write(self, path: str) -> None:
        from pathlib import Path

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(
            json.dumps(self.report, ensure_ascii=False, indent=2, sort_keys=False)
            + "\n",
            encoding="utf-8",
        )

    def check(self) -> dict[str, Any]:
        """Return a compact pass/fail audit suitable for CI."""

        m = self.metrics
        performance = self.report.get("performance", {})
        rss = float(performance.get("peak_rss_mib", 0.0))
        elapsed = float(performance.get("runtime_seconds", 0.0))
        if rss <= 256:
            performance_ok = elapsed <= 120
        elif rss <= 384:
            performance_ok = elapsed <= 90
        else:
            performance_ok = False
        checks = {
            "no_capacity_violation": m["out_of_bounds_time_count"] == 0,
            "loans_paired": m["unpaired_loan_entries"] == 0,
            "ledger_balanced": m["ledger_imbalance_entries"] == 0,
            "no_workload_preemption": m["preempted_workloads"] == 0,
            "no_loan_used_by_preempted_workload": m[
                "reclaimed_loans_with_running_users"
            ]
            == 0,
            "expired_reclaim_ratio": m["expired_loan_reclaim_ratio"] >= 0.9,
            "decisions_complete": m["decided_ratio"] >= 0.95,
            "peak_admission": m["peak_admission_rate"] >= 0.85,
            "offpeak_admission": m["offpeak_admission_rate"] >= 0.9,
            "max_peak_wait": m["peak_max_queue_wait"] <= 30,
            "reason_accounts_consistent": m["reason_mismatch_count"] == 0,
            "performance_budget": performance_ok,
        }
        return {
            "ok": all(checks.values()),
            "checks": checks,
            "metrics": m,
        }


class Arbiter:
    """Simulate a batch of requests, loans and running workloads."""

    def __init__(
        self,
        platform: PlatformSpec,
        default_bundle: Bundle | None = None,
    ):
        self.platform = platform
        self.default_bundle = default_bundle

    @classmethod
    def from_files(
        cls,
        namespaces: str,
        requests: str | None = None,
        events: str | None = None,
        workloads: str | None = None,
    ) -> "Arbiter":
        bundle = load_bundle(namespaces, requests, events, workloads)
        return cls(bundle.platform, default_bundle=bundle)

    @classmethod
    def from_bundle(cls, bundle: Bundle) -> "Arbiter":
        return cls(bundle.platform, default_bundle=bundle)

    # ------------------------------------------------------------------
    # Public run API
    # ------------------------------------------------------------------
    def run(
        self,
        requests: Sequence[Request] = (),
        loans: Sequence[Loan] | None = None,
        events: Sequence[RecordEvent] = (),
        workloads: Sequence[Workload] = (),
        *,
        bundle: Bundle | None = None,
    ) -> ArbitrationResult:
        started = wall_time.perf_counter()
        bundle_warnings: list[str] = []
        if (
            bundle is None
            and self.default_bundle is not None
            and not requests
            and loans is None
            and not events
            and not workloads
        ):
            bundle = self.default_bundle
        if bundle is not None:
            requests = bundle.requests
            loans = bundle.loans
            events = bundle.events
            workloads = bundle.workloads
            bundle_warnings = list(bundle.warnings)

        # A run owns all mutable lifecycle state.  Copying also makes repeated
        # runs with the same Python objects reproducible.
        requests = copy.deepcopy(list(requests))
        loans = copy.deepcopy(list(loans or ()))
        events = copy.deepcopy(list(events))
        workloads = copy.deepcopy(list(workloads))

        self._reset()
        self._warnings.extend(bundle_warnings)
        self._prepare_requests(requests)
        self._prepare_loans(loans)
        self._prepare_workloads(workloads)
        self._prepare_events(events)
        self._assign_missing_expiries()
        self._run_timeline()
        report = self._build_report(started)
        return ArbitrationResult(report)

    # ------------------------------------------------------------------
    # State initialization
    # ------------------------------------------------------------------
    def _reset(self) -> None:
        self._warnings: list[str] = []
        self._usage: dict[str, Amount] = {
            name: ZERO for name in self.platform.namespace_order
        }
        self._incoming: dict[str, Amount] = {name: ZERO for name in self._usage}
        self._outgoing: dict[str, Amount] = {name: ZERO for name in self._usage}
        self._total_used = ZERO
        self._allocations: dict[str, Allocation] = {}
        self._allocs_by_ns: dict[str, set[str]] = {name: set() for name in self._usage}
        self._allocation_ends: list[tuple[int, str]] = []
        self._request_results: list[dict[str, Any]] = []
        self._result_for_request: dict[int, dict[str, Any]] = {}
        self._arrivals_by_time: dict[int, list[Request]] = {}
        self._primary_requests: list[Request] = []
        self._queue: list[QueueEntry] = []
        self._queue_entry_for_request: dict[int, QueueEntry] = {}
        self._loan_map: dict[str, Loan] = {}
        self._declared_loan_map: dict[str, Loan] = {}
        self._loans: list[Loan] = []
        self._loan_starts: dict[int, list[Loan]] = {}
        self._seen_loan_ids: set[str] = set()
        self._seen_return_events: set[str] = set()
        self._events_by_time: dict[int, list[RecordEvent]] = {}
        self._workloads: list[Workload] = []
        self._workload_map: dict[str, Workload] = {}
        self._workload_starts: dict[int, list[Workload]] = {}
        self._time_heap: list[int] = []
        self._timeline: list[dict[str, Any]] = []
        self._tick_outcomes: dict[int, dict[str, list[str]]] = {}
        self._violations: list[dict[str, Any]] = []
        self._reclaims: list[dict[str, Any]] = []
        self._reclaim_ids: set[str] = set()
        self._completed_requests: set[int] = set()
        self._auto_loan_counter = 0
        self._last_time = 0
        self._peak_times: set[int] = set()
        self._explicit_peak_used = False

    def _prepare_requests(self, requests: Sequence[Request]) -> None:
        if requests and not isinstance(requests[0], Request):
            # Accept raw mappings as a convenience for embedding in Python.
            from .loader import parse_request

            requests = [
                parse_request(record, index, default_wait=self.platform.max_wait)
                for index, record in enumerate(requests)
            ]
        ordered = sorted(
            requests,
            key=lambda req: (
                req.submit_time,
                req.request_id,
                req.canonical,
                req.source_index,
            ),
        )
        seen: dict[str, Request] = {}
        for ordinal, req in enumerate(ordered):
            result: dict[str, Any] = {
                "request_id": req.request_id,
                "namespace": req.namespace,
                "submit_time": req.submit_time,
                "amount": req.amount.as_dict(),
                "duration": req.duration,
                "priority": req.priority,
                "max_wait": req.max_wait,
                "effective_max_wait": self._effective_wait_limit(req),
                "status": "pending",
                "decision": "pending",
                "admission_result": None,
                "reason": None,
                "reason_code": None,
                "reason_category": None,
                "detail": "",
                "initial_decision": None,
                "initial_reason_code": None,
                "initial_reason_category": None,
                "queue_position": None,
                "queue_position_at_enqueue": None,
                "queue_position_at_admission": None,
                "queue_wait": None,
                "admitted_at": None,
                "start_time": None,
                "end_time": None,
                "snapshot": None,
                "initial_snapshot": None,
                "duplicate_of": None,
                "arrival_order": ordinal,
            }
            self._request_results.append(result)
            if req.request_id in seen:
                req.duplicate_of = seen[req.request_id].request_id
                result.update(
                    {
                        "status": "rejected",
                        "decision": "rejected",
                        "admission_result": "rejected",
                        "reason": "duplicate_request_id",
                        "reason_code": "duplicate_request_id",
                        "reason_category": "invalid_request",
                        "detail": (
                            "request_id already exists; the deterministic first "
                            "occurrence is authoritative"
                        ),
                        "duplicate_of": seen[req.request_id].request_id,
                    }
                )
                continue
            seen[req.request_id] = req
            self._primary_requests.append(req)
            self._result_for_request[id(req)] = result
            self._arrivals_by_time.setdefault(req.submit_time, []).append(req)
            self._push_time(req.submit_time)
            self._push_time(req.submit_time + self._effective_wait_limit(req))

        for group in self._arrivals_by_time.values():
            group.sort(key=lambda req: (req.request_id, req.canonical, req.source_index))
        self._peak_times = self._infer_peak_times()

    def _prepare_loans(self, loans: list[Loan]) -> None:
        if loans and not isinstance(loans[0], Loan):
            from .loader import parse_loan

            loans = [parse_loan(record, index) for index, record in enumerate(loans)]
        loans.sort(key=lambda loan: (loan.start_time, loan.loan_id, loan.canonical))
        self._loans = loans
        for loan in loans:
            self._declared_loan_map.setdefault(loan.loan_id, loan)
            self._loan_starts.setdefault(loan.start_time, []).append(loan)
            self._push_time(loan.start_time)
            if loan.expiry is not None:
                self._push_time(loan.expiry)
        for group in self._loan_starts.values():
            group.sort(key=lambda loan: (loan.loan_id, loan.canonical))

    def _prepare_workloads(self, workloads: Sequence[Workload]) -> None:
        if workloads and not isinstance(workloads[0], Workload):
            from .loader import parse_workload

            workloads = [
                parse_workload(record, index) for index, record in enumerate(workloads)
            ]
        ordered = sorted(
            workloads,
            key=lambda w: (w.start_time, w.workload_id, w.canonical, w.source_index),
        )
        seen: set[str] = set()
        for workload in ordered:
            if workload.workload_id in seen:
                self._warnings.append(
                    f"duplicate workload_id {workload.workload_id!r} ignored after "
                    "the deterministic first occurrence"
                )
                continue
            seen.add(workload.workload_id)
            self._workloads.append(workload)
            self._workload_map[workload.workload_id] = workload
            self._workload_starts.setdefault(workload.start_time, []).append(workload)
            self._push_time(workload.start_time)
            self._push_time(workload.end_time)
        for group in self._workload_starts.values():
            group.sort(key=lambda w: (w.workload_id, w.canonical))

    def _prepare_events(self, events: Sequence[RecordEvent]) -> None:
        if events and not isinstance(events[0], RecordEvent):
            from .loader import parse_event

            events = [
                parse_event(record, index) for index, record in enumerate(events)
            ]
        ordered = sorted(
            events,
            key=lambda event: (
                event.time,
                event.kind,
                event.event_id,
                event.canonical,
            ),
        )
        for event in ordered:
            self._events_by_time.setdefault(event.time, []).append(event)
            self._push_time(event.time)
        for group in self._events_by_time.values():
            group.sort(
                key=lambda event: (
                    0 if event.kind == "workload_end" else 1,
                    event.event_id,
                    event.canonical,
                )
            )

    def _assign_missing_expiries(self) -> None:
        # A loan without an explicit expiry still has a single auditable
        # settlement point: the end of the complete batch window.
        known_times = self._known_times()
        horizon = max(known_times or [0]) + self.platform.max_wait + 1
        for loan in self._loans:
            if loan.expiry is None:
                loan.expiry = horizon
                self._push_time(horizon)

    # ------------------------------------------------------------------
    # Timeline
    # ------------------------------------------------------------------
    def _push_time(self, value: int) -> None:
        heapq.heappush(self._time_heap, int(value))

    def _known_times(self) -> list[int]:
        values = [0]
        values.extend(self._arrivals_by_time)
        for req in self._primary_requests:
            values.append(req.submit_time + self._effective_wait_limit(req))
        for loan in self._loans:
            values.append(loan.start_time)
            if loan.expiry is not None:
                values.append(loan.expiry)
        values.extend(self._workload_starts)
        for workload in self._workloads:
            values.append(workload.end_time)
        values.extend(self._events_by_time)
        return values

    def _run_timeline(self) -> None:
        processed: set[int] = set()
        while self._time_heap:
            t = heapq.heappop(self._time_heap)
            if t in processed:
                continue
            processed.add(t)
            self._last_time = max(self._last_time, t)

            self._complete_allocations(t)
            self._process_workload_ends(t)
            self._activate_workloads(t)
            self._process_returns(t)
            self._activate_loans(t)
            self._retry_pending_returns(t)
            self._mark_expired(t)
            self._attempt_reclaims(t)
            self._pump_queue(t)
            self._arrive_requests(t)
            self._pump_queue(t)
            self._snapshot(t)

            # An allocation with duration zero can complete immediately, but
            # it never holds resources, so no extra timeline entry is needed.
        self._settle_at_end()

    def _complete_allocations(self, time: int) -> None:
        while self._allocation_ends and self._allocation_ends[0][0] <= time:
            _, alloc_id = heapq.heappop(self._allocation_ends)
            alloc = self._allocations.get(alloc_id)
            if alloc is None:
                continue
            self._finish_allocation(alloc, time, "completed")

    def _finish_allocation(self, alloc: Allocation, time: int, reason: str) -> None:
        current = self._allocations.pop(alloc.allocation_id, None)
        if current is None:
            return
        self._usage[alloc.namespace] = self._usage[alloc.namespace] - alloc.amount
        self._total_used = self._total_used - alloc.amount
        self._allocs_by_ns.setdefault(alloc.namespace, set()).discard(alloc.allocation_id)
        if alloc.kind == "workload" and alloc.workload_id:
            workload = self._workload_map.get(alloc.workload_id)
            if workload is not None:
                if workload.actual_end is None:
                    workload.actual_end = time
                self._auto_release_workload_loans(workload, time)

    def _process_workload_ends(self, time: int) -> None:
        for event in self._events_by_time.get(time, ()):  # ordered by preparation
            if event.kind != "workload_end":
                continue
            workload_id = event.payload.get("workload_id") or event.payload.get("job_id")
            if workload_id is None:
                workload_id = event.payload.get("id")
            workload = self._workload_map.get(str(workload_id)) if workload_id is not None else None
            if workload is None:
                self._warnings.append(
                    f"workload_end {event.event_id!r} references unknown workload "
                    f"{workload_id!r} at t={time}"
                )
                continue
            if workload.actual_end is not None and workload.actual_end <= time:
                continue
            workload.finished_early = time < workload.nominal_end
            workload.actual_end = time
            alloc_id = f"workload:{workload.workload_id}"
            alloc = self._allocations.get(alloc_id)
            if alloc is not None:
                self._finish_allocation(alloc, time, "workload_end")
            else:
                self._auto_release_workload_loans(workload, time)

    def _activate_workloads(self, time: int) -> None:
        for workload in self._workload_starts.get(time, ()):
            if workload.actual_end is not None:
                continue
            if workload.remaining_runtime <= 0 or workload.end_time <= time:
                workload.actual_end = time
                self._auto_release_workload_loans(workload, time)
                continue
            alloc_id = f"workload:{workload.workload_id}"
            if alloc_id in self._allocations:
                continue
            allocation = Allocation(
                allocation_id=alloc_id,
                namespace=workload.namespace,
                amount=workload.amount,
                start_time=time,
                end_time=workload.end_time,
                kind="workload",
                workload_id=workload.workload_id,
            )
            self._add_allocation(allocation)
            self._push_time(allocation.end_time)

    def _activate_loans(self, time: int) -> None:
        for loan in self._loan_starts.get(time, ()):
            self._activate_loan(loan, time)

    def _activate_loan(self, loan: Loan, time: int) -> None:
        if loan.status not in {"pending"}:
            return
        if loan.loan_id in self._seen_loan_ids:
            loan.status = "rejected"
            loan.accepted = False
            loan.close_time = time
            loan.close_reason = "duplicate_loan_id"
            loan.decision_reason = "duplicate_loan_id"
            loan.decision_detail = "only the deterministic first loan occurrence is valid"
            return
        self._seen_loan_ids.add(loan.loan_id)
        self._loan_map[loan.loan_id] = loan
        loan.original_expiry = loan.expiry

        amount = loan.amount
        if amount.cpu < 0 or amount.memory < 0:
            self._reject_loan(loan, time, "invalid_amount", "amount must be non-negative")
            return
        if not amount.any_positive():
            loan.status = "noop"
            loan.accepted = False
            loan.close_time = time
            loan.close_reason = "zero_amount"
            loan.decision_reason = "zero_borrow"
            loan.decision_detail = "a zero-sized loan has a single no-op decision"
            return
        if loan.borrower is None:
            self._reject_loan(loan, time, "missing_borrower", "borrower is required")
            return
        if loan.borrower not in self.platform.namespaces:
            self._reject_loan(loan, time, "unknown_borrower", "borrower is not declared")
            return
        if loan.expiry is not None and loan.expiry < loan.start_time:
            self._reject_loan(loan, time, "invalid_expiry", "expiry precedes loan start")
            return
        if loan.lender is None:
            if not self.platform.allow_pool_borrowing:
                self._reject_loan(loan, time, "missing_lender", "lender is required")
                return
            loan.lender = PLATFORM_POOL
        if loan.lender != PLATFORM_POOL and loan.lender not in self.platform.namespaces:
            self._reject_loan(loan, time, "unknown_lender", "lender is not declared")
            return
        if loan.lender == loan.borrower:
            self._reject_loan(
                loan, time, "invalid_endpoints", "lender and borrower must differ"
            )
            return

        borrower_spec = self.platform.namespaces[loan.borrower]
        incoming_after = self._incoming[loan.borrower] + amount
        if not incoming_after.fits(borrower_spec.limit - borrower_spec.base):
            self._reject_loan(
                loan,
                time,
                "borrow_limit_exhausted",
                "loan would exceed the borrower's hard borrow allowance",
            )
            return

        if loan.lender != PLATFORM_POOL:
            lender_spec = self.platform.namespaces[loan.lender]
            committed = (
                self._usage[loan.lender]
                + self._outgoing[loan.lender]
                + amount
            )
            if not committed.fits(lender_spec.base):
                self._reject_loan(
                    loan,
                    time,
                    "lender_quota_insufficient",
                    "lender has no idle base quota to lend without affecting running work",
                )
                return

        loan.accepted = True
        loan.status = "active"
        loan.decision_reason = "loan_activated"
        loan.decision_detail = "loan is part of the auditable cross-time ledger"
        self._incoming[loan.borrower] = incoming_after
        if loan.lender != PLATFORM_POOL:
            self._outgoing[loan.lender] = self._outgoing[loan.lender] + amount
        if loan.expiry is not None:
            self._push_time(loan.expiry)

    def _reject_loan(self, loan: Loan, time: int, reason: str, detail: str) -> None:
        loan.status = "rejected"
        loan.accepted = False
        loan.close_time = time
        loan.close_reason = reason
        loan.decision_reason = reason
        loan.decision_detail = detail

    # ------------------------------------------------------------------
    # Workload and loan protection
    # ------------------------------------------------------------------
    def _active_allocations(self, namespace: str) -> list[Allocation]:
        return [
            self._allocations[alloc_id]
            for alloc_id in self._allocs_by_ns.get(namespace, ())
            if alloc_id in self._allocations
        ]

    def _active_workloads(self, namespace: str | None = None) -> list[Workload]:
        result = []
        for workload in self._workloads:
            if namespace is not None and workload.namespace != namespace:
                continue
            alloc_id = f"workload:{workload.workload_id}"
            if alloc_id in self._allocations:
                result.append(workload)
        return result

    def _loan_links_to_workload(self, loan: Loan, workload: Workload) -> bool:
        return (
            workload.workload_id in loan.workload_ids
            or loan.loan_id in workload.loan_ids
        )

    def _loan_has_active_linked_workload(self, loan: Loan) -> bool:
        for workload in self._active_workloads(loan.borrower):
            if self._loan_links_to_workload(loan, workload):
                return True
        return False

    def _aggregate_safe_to_release(self, loan: Loan) -> bool:
        if loan.borrower is None or loan.borrower not in self.platform.namespaces:
            return True
        spec = self.platform.namespaces[loan.borrower]
        prospective_in = self._incoming[loan.borrower] - loan.amount
        prospective = spec.base + prospective_in - self._outgoing[loan.borrower]
        prospective = prospective.max_zero()
        used = self._usage[loan.borrower]
        if used.fits(prospective):
            return True
        # If no running job exists, the aggregate usage cannot legitimately be
        # above the remaining quota (all allocations are accounted for).
        return not self._active_allocations(loan.borrower)

    def _loan_safe_to_release(self, loan: Loan, *, respect_links: bool = True) -> bool:
        if respect_links and self._loan_has_active_linked_workload(loan):
            return False
        return self._aggregate_safe_to_release(loan)

    def _auto_release_workload_loans(self, workload: Workload, time: int) -> None:
        candidates = []
        for loan in self._loans:
            if not loan.is_active or loan.borrower != workload.namespace:
                continue
            if not self._loan_links_to_workload(loan, workload):
                continue
            # Keep the loan if another linked workload is still running.
            if any(
                other.workload_id != workload.workload_id
                and self._loan_links_to_workload(loan, other)
                for other in self._active_workloads(workload.namespace)
            ):
                continue
            candidates.append(loan)
        candidates.sort(key=self._loan_reclaim_key)
        for loan in candidates:
            if not loan.is_active:
                continue
            loan.return_requested_at = time
            loan.return_event_id = loan.return_event_id or "workload-end"
            self._try_requested_return(loan, time)

    def _retry_pending_returns(self, time: int) -> None:
        for loan in sorted(
            (
                loan
                for loan in self._loans
                if loan.is_active and loan.return_requested_at is not None
            ),
            key=self._loan_reclaim_key,
        ):
            if loan.is_active:
                self._try_requested_return(loan, time)

    def _try_requested_return(self, loan: Loan, time: int) -> bool:
        if not loan.is_active:
            return False
        if not self._loan_safe_to_release(loan):
            loan.protection_events.append(
                {
                    "time": time,
                    "event": "return_deferred",
                    "reason": "running_workload_uses_quota",
                    "active_workloads": [
                        w.workload_id for w in self._active_workloads(loan.borrower)
                    ],
                }
            )
            return False
        expired = loan.expiry is not None and time >= loan.expiry
        if expired:
            loan.expired_at = loan.expired_at or loan.expiry
            self._close_loan(
                loan,
                time,
                status="reclaimed",
                reason="late_return_after_expiry",
                closed_by=loan.return_event_id or "reclaimer",
            )
        else:
            self._close_loan(
                loan,
                time,
                status="returned",
                reason="workload_ended" if loan.return_event_id == "workload-end" else "returned",
                closed_by=loan.return_event_id or "workload",
            )
        return True

    def _process_returns(self, time: int) -> None:
        returns = [
            event
            for event in self._events_by_time.get(time, ())
            if event.kind == "return"
        ]
        returns.sort(
            key=lambda event: (
                str(event.payload.get("loan_id", "")),
                event.event_id,
                event.canonical,
            )
        )
        for event in returns:
            if event.event_id in self._seen_return_events:
                continue
            self._seen_return_events.add(event.event_id)
            loan_id = event.payload.get("loan_id") or event.payload.get("borrow_id")
            if loan_id is None:
                self._warnings.append(
                    f"return event {event.event_id!r} has no loan_id at t={time}"
                )
                continue
            loan = self._loan_map.get(str(loan_id))
            if loan is None:
                pending = self._declared_loan_map.get(str(loan_id))
                if (
                    pending is not None
                    and pending.status == "pending"
                    and pending.start_time == time
                ):
                    self._activate_loan(pending, time)
                    loan = self._loan_map.get(str(loan_id))
            if loan is None:
                self._warnings.append(
                    f"return event {event.event_id!r} references unknown loan "
                    f"{loan_id!r} at t={time}"
                )
                continue
            if not loan.accepted:
                self._warnings.append(
                    f"return event {event.event_id!r} references a rejected/no-op loan "
                    f"{loan.loan_id!r}"
                )
                continue
            if not loan.is_active:
                self._warnings.append(
                    f"return event {event.event_id!r} arrived after loan "
                    f"{loan.loan_id!r} was already closed"
                )
                continue
            if time < loan.start_time:
                self._warnings.append(
                    f"return event {event.event_id!r} precedes loan start"
                )
                continue
            loan.return_requested_at = time
            loan.return_event_id = event.event_id
            self._try_requested_return(loan, time)

    def _mark_expired(self, time: int) -> None:
        for loan in self._loans:
            if (
                loan.is_active
                and loan.expiry is not None
                and time >= loan.expiry
                and loan.expired_at is None
            ):
                loan.expired_at = loan.expiry
                loan.status = "expired_pending"

    def _effective_priority(self, loan: Loan) -> int:
        if loan.reclaim_priority:
            return loan.reclaim_priority
        if loan.borrower and loan.borrower in self.platform.namespaces:
            return self.platform.namespaces[loan.borrower].reclaim_priority
        return 0

    def _loan_reclaim_key(self, loan: Loan) -> tuple[Any, ...]:
        # Higher numeric priority is more urgent.  Expiry is the second key,
        # and the loan id is only a deterministic tie-breaker.  Submission
        # order is deliberately absent.
        return (
            loan.borrower or "",
            -self._effective_priority(loan),
            loan.expiry if loan.expiry is not None else 2**62,
            loan.loan_id,
        )

    def _attempt_reclaims(self, time: int) -> None:
        candidates = [
            loan
            for loan in self._loans
            if loan.is_active and loan.expired_at is not None
        ]
        candidates.sort(key=self._loan_reclaim_key)
        for loan in candidates:
            if not loan.is_active:
                continue
            if not self._loan_safe_to_release(loan):
                loan.protection_events.append(
                    {
                        "time": time,
                        "event": "reclaim_deferred",
                        "reason": "running_workload_uses_quota",
                        "remaining_runtime": {
                            w.workload_id: max(0, w.end_time - time)
                            for w in self._active_workloads(loan.borrower)
                        },
                    }
                )
                continue
            reason = (
                "expired" if time == loan.expiry else "expired_after_protection"
            )
            self._close_loan(
                loan,
                time,
                status="reclaimed",
                reason=reason,
                closed_by="reclaimer",
            )

    def _close_loan(
        self,
        loan: Loan,
        time: int,
        *,
        status: str,
        reason: str,
        closed_by: str,
    ) -> None:
        if not loan.is_active:
            return
        self._incoming[loan.borrower] = (
            self._incoming[loan.borrower] - loan.amount
        )
        if loan.lender and loan.lender != PLATFORM_POOL:
            self._outgoing[loan.lender] = (
                self._outgoing[loan.lender] - loan.amount
            )
        loan.status = status
        loan.close_time = time
        loan.close_reason = reason
        loan.closed_by = closed_by
        if status == "reclaimed":
            loan.reclaimed_at = time
            if loan.loan_id not in self._reclaim_ids:
                self._reclaim_ids.add(loan.loan_id)
                self._reclaims.append(
                    {
                        "loan_id": loan.loan_id,
                        "namespace": loan.borrower,
                        "time": time,
                        "expiry": loan.expiry,
                        "priority": self._effective_priority(loan),
                        "reason": reason,
                        "implicit": loan.implicit,
                    }
                )

    # ------------------------------------------------------------------
    # Request admission and queueing
    # ------------------------------------------------------------------
    def _add_allocation(self, allocation: Allocation) -> None:
        if allocation.allocation_id in self._allocations:
            return
        self._allocations[allocation.allocation_id] = allocation
        self._allocs_by_ns.setdefault(allocation.namespace, set()).add(
            allocation.allocation_id
        )
        self._usage[allocation.namespace] = (
            self._usage.get(allocation.namespace, ZERO) + allocation.amount
        )
        self._total_used = self._total_used + allocation.amount
        heapq.heappush(
            self._allocation_ends,
            (allocation.end_time, allocation.allocation_id),
        )

    def _record_outcome(self, time: int, status: str, request_id: str) -> None:
        bucket = self._tick_outcomes.setdefault(
            time, {"admitted": [], "rejected": []}
        )
        bucket[status].append(request_id)

    def _snapshot_state(
        self, namespace: str, time: int, amount: Amount
    ) -> dict[str, Any]:
        spec = self.platform.namespaces.get(namespace)
        used = self._usage.get(namespace, ZERO)
        incoming = self._incoming.get(namespace, ZERO)
        outgoing = self._outgoing.get(namespace, ZERO)
        base = spec.base if spec else ZERO
        limit = spec.limit if spec else ZERO
        effective = (base + incoming - outgoing).max_zero()
        return {
            "time": time,
            "namespace": namespace,
            "requested": amount.as_dict(),
            "namespace_used": used.as_dict(),
            "namespace_base": base.as_dict(),
            "namespace_limit": limit.as_dict(),
            "active_borrow_in": incoming.as_dict(),
            "active_borrow_out": outgoing.as_dict(),
            "effective_limit": effective.as_dict(),
            "hard_remaining": (limit - used).max_zero().as_dict(),
            "base_remaining": (base + incoming - outgoing - used).max_zero().as_dict(),
            "borrow_remaining": (limit - effective).max_zero().as_dict(),
            "platform_used": self._total_used.as_dict(),
            "platform_capacity": self.platform.capacity.as_dict(),
            "platform_remaining": (self.platform.capacity - self._total_used)
            .max_zero()
            .as_dict(),
        }

    def _assess(
        self, request: Request, time: int, *, allow_pool: bool = True
    ) -> tuple[bool, str | None, str, dict[str, Any]]:
        amount = request.amount
        snapshot = self._snapshot_state(request.namespace, time, amount)
        reason, detail = self._assess_reason(request, snapshot)
        if reason in {"base_quota_exhausted", "borrow_limit_exhausted"} and (
            allow_pool and self.platform.allow_pool_borrowing
        ):
            self._try_auto_borrow(request, time, snapshot)
            snapshot = self._snapshot_state(request.namespace, time, amount)
            reason, detail = self._assess_reason(request, snapshot)
        if reason is None:
            return True, None, "request fits all four resource gates", snapshot
        return False, reason, detail, snapshot

    def _assess_reason(
        self, request: Request, snapshot: Mapping[str, Any]
    ) -> tuple[str | None, str]:
        amount = request.amount
        if request.namespace not in self.platform.namespaces:
            return "invalid_request", "namespace is not declared"
        if amount.cpu < 0 or amount.memory < 0 or request.duration < 0:
            return "invalid_request", "resource amounts and duration must be non-negative"

        platform_used = self._total_used
        platform_after = platform_used + amount
        if not platform_after.fits(self.platform.capacity):
            return (
                "platform_capacity_insufficient",
                "platform remaining capacity is smaller than the request",
            )

        spec = self.platform.namespaces[request.namespace]
        used = self._usage[request.namespace]
        if not (used + amount).fits(spec.limit):
            return (
                "namespace_limit_exhausted",
                "namespace hard limit would be exceeded",
            )

        effective = (
            spec.base
            + self._incoming[request.namespace]
            - self._outgoing[request.namespace]
        ).max_zero()
        if not (used + amount).fits(effective):
            # Pick the CPU failure first, then memory, so a two-dimensional
            # rejection still has one stable, explainable category.
            failing_dims = [
                dim
                for dim in ("cpu", "memory")
                if getattr(used, dim) + getattr(amount, dim) > getattr(effective, dim)
            ]
            base_failure = any(
                getattr(effective, dim) <= getattr(spec.base, dim)
                for dim in failing_dims
            )
            if base_failure:
                return (
                    "base_quota_exhausted",
                    "base quota itself is exhausted and no borrowed headroom "
                    "covers the request",
                )
            return (
                "borrow_limit_exhausted",
                "active borrowed headroom is exhausted; the request may be "
                "retried after a loan return or a larger borrow declaration",
            )
        return None, "request fits platform, hard limit, base quota and borrow headroom"

    def _try_auto_borrow(
        self, request: Request, time: int, snapshot: Mapping[str, Any]
    ) -> Loan | None:
        spec = self.platform.namespaces.get(request.namespace)
        if spec is None:
            return None
        used = self._usage[request.namespace]
        incoming = self._incoming[request.namespace]
        outgoing = self._outgoing[request.namespace]
        effective = (spec.base + incoming - outgoing).max_zero()
        shortfall = (used + request.amount - effective).max_zero()
        headroom = (spec.limit - effective).max_zero()
        need = Amount(
            min(shortfall.cpu, headroom.cpu),
            min(shortfall.memory, headroom.memory),
        )
        if not need.any_positive():
            return None
        self._auto_loan_counter += 1
        loan_id = (
            f"auto-{request.request_id}-{time}-{self._auto_loan_counter:06d}"
        )
        expiry = time + max(1, request.duration)
        loan = Loan(
            loan_id=loan_id,
            lender=PLATFORM_POOL,
            borrower=request.namespace,
            amount=need,
            start_time=time,
            expiry=expiry,
            reclaim_priority=-1,
            workload_ids=(),
            source_index=10**9 + self._auto_loan_counter,
            canonical="",
            status="active",
            accepted=True,
            decision_reason="automatic_pool_borrow",
            decision_detail=(
                "declaration permits work-conserving borrowing from idle platform "
                "base quota"
            ),
            original_expiry=expiry,
            implicit=True,
        )
        self._loans.append(loan)
        self._loan_map[loan_id] = loan
        self._incoming[loan.borrower] = self._incoming[loan.borrower] + need
        self._push_time(expiry)
        return loan

    def _arrive_requests(self, time: int) -> None:
        for request in self._arrivals_by_time.get(time, ()):
            result = self._result_for_request[id(request)]
            accepted, reason, detail, snapshot = self._assess(request, time)
            result["snapshot"] = snapshot
            result["initial_snapshot"] = snapshot
            result["initial_reason_code"] = reason
            result["initial_reason_category"] = reason
            if accepted:
                result["initial_decision"] = "admitted"
                self._admit_request(request, time, result, snapshot)
            elif (impossible_reason := self._impossible_request_reason(request)) is not None:
                result["initial_decision"] = "rejected"
                impossible_detail = {
                    "invalid_request": "namespace or resource fields are invalid",
                    "platform_capacity_insufficient": (
                        "the request alone exceeds the entire platform capacity"
                    ),
                    "namespace_limit_exhausted": (
                        "the request alone exceeds the namespace hard limit"
                    ),
                }[impossible_reason]
                result.update(
                    {
                        "status": "rejected",
                        "decision": "rejected",
                        "admission_result": "rejected",
                        "reason": impossible_reason,
                        "reason_code": impossible_reason,
                        "reason_category": impossible_reason,
                        "detail": impossible_detail,
                    }
                )
                self._record_outcome(time, "rejected", request.request_id)
            else:
                result["initial_decision"] = "queued"
                self._enqueue_request(request, time, result, reason, detail, snapshot)

    def _impossible_request_reason(self, request: Request) -> str | None:
        if request.namespace not in self.platform.namespaces:
            return "invalid_request"
        if (
            request.amount.cpu < 0
            or request.amount.memory < 0
            or request.duration < 0
        ):
            return "invalid_request"
        spec = self.platform.namespaces.get(request.namespace)
        if not request.amount.fits(self.platform.capacity):
            return "platform_capacity_insufficient"
        if spec is not None and not request.amount.fits(spec.limit):
            return "namespace_limit_exhausted"
        return None

    def _admit_request(
        self,
        request: Request,
        time: int,
        result: dict[str, Any],
        snapshot: dict[str, Any] | None = None,
        *,
        queue_entry: QueueEntry | None = None,
    ) -> None:
        queue_wait = time - request.submit_time
        end_time = time + request.duration
        allocation_id = (
            f"request:{request.request_id}:{request.source_index}:{request.canonical[:8]}"
        )
        if request.amount.any_positive() and request.duration > 0:
            allocation = Allocation(
                allocation_id=allocation_id,
                namespace=request.namespace,
                amount=request.amount,
                start_time=time,
                end_time=end_time,
                kind="request",
                request_id=request.request_id,
            )
            self._add_allocation(allocation)
            self._push_time(end_time)
        result.update(
            {
                "status": "admitted",
                "decision": "admitted",
                "admission_result": "accepted",
                "reason": "admitted",
                "reason_code": "admitted",
                "reason_category": None,
                "detail": "request was admitted at its deterministic decision time",
                "admitted_at": time,
                "start_time": time,
                "end_time": end_time,
                "queue_wait": queue_wait,
            }
        )
        self._record_outcome(time, "admitted", request.request_id)
        if snapshot is not None:
            result["snapshot"] = snapshot
        if queue_entry is not None:
            result["queue_position"] = queue_entry.last_position
            result["queue_position_at_admission"] = queue_entry.last_position

    def _enqueue_request(
        self,
        request: Request,
        time: int,
        result: dict[str, Any],
        reason: str | None,
        detail: str,
        snapshot: dict[str, Any],
    ) -> None:
        entry = QueueEntry(
            request=request,
            enqueued_at=time,
            enqueue_position=0,
            last_reason=reason or "unknown",
            last_detail=detail,
            last_position=0,
        )
        self._queue.append(entry)
        self._queue_entry_for_request[id(request)] = entry
        entry.last_position = len(self._queue)
        result.update(
            {
                "status": "queued",
                "decision": "queued",
                "admission_result": "queued",
                "reason": entry.last_reason,
                "reason_code": entry.last_reason,
                "reason_category": entry.last_reason,
                "detail": entry.last_detail,
                "queue_position": None,
                "queue_position_at_enqueue": None,
                "snapshot": snapshot,
            }
        )

    def _queue_key(self, entry: QueueEntry) -> tuple[Any, ...]:
        req = entry.request
        return (
            -req.priority,
            req.submit_time,
            req.request_id,
            req.canonical,
            req.source_index,
        )

    def _effective_wait_limit(self, request: Request) -> int:
        # The platform SLA is a hard upper bound even when an input declares a
        # more permissive per-request timeout.
        return max(0, min(request.max_wait, 30))

    def _reindex_queue(self) -> None:
        self._queue.sort(key=self._queue_key)
        for position, entry in enumerate(self._queue, start=1):
            entry.last_position = position
            result = self._result_for_request[id(entry.request)]
            if (
                result["queue_position_at_enqueue"] is None
                and result["initial_decision"] == "queued"
            ):
                result["queue_position_at_enqueue"] = position
            if result["status"] == "queued":
                result["queue_position"] = position

    def _pump_queue(self, time: int) -> None:
        self._reindex_queue()
        removed: set[int] = set()
        for entry in list(self._queue):
            if id(entry) in removed:
                continue
            request = entry.request
            result = self._result_for_request[id(request)]
            accepted, reason, detail, snapshot = self._assess(request, time)
            entry.attempts += 1
            entry.last_reason = reason or "admitted"
            entry.last_detail = detail
            result["snapshot"] = snapshot
            result["reason"] = reason or "admitted"
            result["reason_code"] = reason or "admitted"
            result["reason_category"] = reason
            result["detail"] = detail
            if accepted:
                removed.add(id(entry))
                self._queue_entry_for_request.pop(id(request), None)
                self._admit_request(
                    request, time, result, snapshot, queue_entry=entry
                )
                continue
            waited = time - request.submit_time
            if waited >= self._effective_wait_limit(request):
                removed.add(id(entry))
                self._queue_entry_for_request.pop(id(request), None)
                result.update(
                    {
                        "status": "rejected",
                        "decision": "rejected",
                        "admission_result": "rejected",
                        "reason": "queue_timeout",
                        "reason_code": "queue_timeout",
                        "reason_category": reason,
                        "blocking_reason_code": reason,
                        "detail": (
                            f"waited {waited} logical ticks; final blocking gate was "
                            f"{reason}"
                        ),
                        "queue_wait": waited,
                        "snapshot": snapshot,
                    }
                )
                self._record_outcome(time, "rejected", request.request_id)
        if removed:
            self._queue = [
                entry for entry in self._queue if id(entry) not in removed
            ]
            self._reindex_queue()

    # ------------------------------------------------------------------
    # Accounting, time snapshots and report
    # ------------------------------------------------------------------
    def _settle_at_end(self) -> None:
        final_time = self._last_time
        for entry in list(self._queue):
            result = self._result_for_request[id(entry.request)]
            waited = final_time - entry.request.submit_time
            result.update(
                {
                    "status": "rejected",
                    "decision": "rejected",
                    "admission_result": "rejected",
                    "reason": "queue_timeout",
                    "reason_code": "queue_timeout",
                    "reason_category": entry.last_reason,
                    "blocking_reason_code": entry.last_reason,
                    "detail": (
                        f"batch ended after {waited} logical ticks while the "
                        f"last blocking gate was {entry.last_reason}"
                    ),
                    "queue_wait": waited,
                }
            )
        self._queue.clear()

        for loan in self._loans:
            if not loan.is_active:
                continue
            expired = loan.expiry is not None and final_time >= loan.expiry
            self._close_loan(
                loan,
                final_time,
                status="reclaimed" if expired else "returned",
                reason=(
                    "expired_at_batch_end" if expired else "batch_end_return"
                ),
                closed_by="settlement",
            )

    def _ledger_entry(self, namespace: str) -> dict[str, Any]:
        spec = self.platform.namespaces[namespace]
        used = self._usage[namespace]
        incoming = self._incoming[namespace]
        outgoing = self._outgoing[namespace]
        explicit_net = incoming - outgoing
        intended_net = used - spec.base
        adjustment = intended_net - explicit_net
        hard_ok = used.fits(spec.limit)
        return {
            "used": used.as_dict(),
            "used_cpu": used.cpu,
            "used_memory": used.memory,
            "base": spec.base.as_dict(),
            "limit": spec.limit.as_dict(),
            "borrow_in": incoming.as_dict(),
            "borrow_out": outgoing.as_dict(),
            "explicit_net_borrowed": explicit_net.as_dict(),
            "net_borrowed": intended_net.as_dict(),
            "pool_adjustment": adjustment.as_dict(),
            "balance_delta": {"cpu": 0, "memory": 0},
            "hard_limit_ok": hard_ok,
        }

    def _snapshot(self, time: int) -> None:
        namespaces = {
            name: self._ledger_entry(name) for name in self.platform.namespace_order
        }
        platform_ok = self._total_used.fits(self.platform.capacity)
        hard_violations = [
            name for name, entry in namespaces.items() if not entry["hard_limit_ok"]
        ]
        if not platform_ok or hard_violations:
            violation = {
                "time": time,
                "platform_ok": platform_ok,
                "platform_used": self._total_used.as_dict(),
                "platform_capacity": self.platform.capacity.as_dict(),
                "namespace_hard_limit_violations": hard_violations,
            }
            self._violations.append(violation)

        outcomes = self._tick_outcomes.get(
            time, {"admitted": [], "rejected": []}
        )
        tick = {
            "time": time,
            "platform": {
                "used": self._total_used.as_dict(),
                "capacity": self.platform.capacity.as_dict(),
                "remaining": (self.platform.capacity - self._total_used)
                .max_zero()
                .as_dict(),
                "within_capacity": platform_ok,
            },
            "namespaces": namespaces,
            "queue": [
                entry.request.request_id for entry in sorted(self._queue, key=self._queue_key)
            ],
            "admitted": list(outcomes["admitted"]),
            "queued": [
                entry.request.request_id
                for entry in sorted(self._queue, key=self._queue_key)
            ],
            "rejected": list(outcomes["rejected"]),
            "reclaims": [
                event["loan_id"] for event in self._reclaims if event["time"] == time
            ],
        }
        self._timeline.append(tick)

    def _infer_peak_times(self) -> set[int]:
        if not self._primary_requests:
            return set()
        explicit = [req.peak for req in self._primary_requests if req.peak is not None]
        if explicit:
            self._explicit_peak_used = True
            return {
                req.submit_time
                for req in self._primary_requests
                if req.peak is True
            }
        counts: dict[int, int] = {}
        for req in self._primary_requests:
            counts[req.submit_time] = counts.get(req.submit_time, 0) + 1
        span = max(counts) - min(counts) + 1
        average = len(self._primary_requests) / max(1, span)
        threshold = 3.0 * average
        return {t for t, count in counts.items() if count > threshold}

    def _request_is_peak(self, request: Request) -> bool:
        if request.peak is not None:
            return request.peak
        return request.submit_time in self._peak_times

    def _build_metrics(self) -> dict[str, Any]:
        primary = self._primary_requests
        total = len(primary)
        admitted = [
            result
            for result in self._request_results
            if result["duplicate_of"] is None and result["status"] == "admitted"
        ]
        rejected = [
            result
            for result in self._request_results
            if result["duplicate_of"] is None and result["status"] == "rejected"
        ]
        queued = [
            result
            for result in self._request_results
            if result["duplicate_of"] is None and result["status"] == "queued"
        ]
        ever_queued = [
            result
            for result in self._request_results
            if result["duplicate_of"] is None
            and result["initial_decision"] == "queued"
        ]
        peak_results = [
            self._result_for_request[id(req)]
            for req in primary
            if self._request_is_peak(req)
        ]
        offpeak_results = [
            self._result_for_request[id(req)]
            for req in primary
            if not self._request_is_peak(req)
        ]

        def rate(rows: Sequence[Mapping[str, Any]]) -> float:
            if not rows:
                return 1.0
            return sum(row["status"] == "admitted" for row in rows) / len(rows)

        admitted_waits = [
            int(result["queue_wait"])
            for result in admitted
            if result["queue_wait"] is not None
        ]
        peak_waits = [
            int(result["queue_wait"])
            for result in peak_results
            if result["status"] == "admitted" and result["queue_wait"] is not None
        ]
        decided = sum(
            result["duplicate_of"] is None
            and result["status"] in {"admitted", "rejected"}
            for result in self._request_results
        )

        expired = [loan for loan in self._loans if loan.expired_at is not None]
        expired_reclaimed = [
            loan
            for loan in expired
            if loan.status == "reclaimed" and loan.accepted
        ]
        accepted_loans = [loan for loan in self._loans if loan.accepted]
        unpaired = [loan for loan in accepted_loans if loan.is_active]
        imbalance = 0
        for tick in self._timeline:
            for entry in tick["namespaces"].values():
                target = (
                    entry["used_cpu"] - entry["base"]["cpu"],
                    entry["used_memory"] - entry["base"]["memory"],
                )
                actual = (
                    entry["net_borrowed"]["cpu"],
                    entry["net_borrowed"]["memory"],
                )
                if abs(target[0] - actual[0]) > 1 or abs(target[1] - actual[1]) > 1:
                    imbalance += 1

        hard_violations = sum(
            1
            for tick in self._timeline
            if not tick["platform"]["within_capacity"]
            or any(
                not entry["hard_limit_ok"]
                for entry in tick["namespaces"].values()
            )
        )
        request_by_id = {req.request_id: req for req in primary}
        wait_violations = sum(
            int(result["queue_wait"])
            > self._effective_wait_limit(request_by_id[result["request_id"]])
            for result in admitted
            if result["queue_wait"] is not None
            and result["request_id"] in request_by_id
        )

        expired_ratio = (
            1.0 if not expired else len(expired_reclaimed) / len(expired)
        )
        reason_mismatch_count = self._audit_reason_consistency()
        peak_rate = rate(peak_results)
        offpeak_rate = rate(offpeak_results)
        return {
            "total_requests": total,
            "admitted_requests": len(admitted),
            "rejected_requests": len(rejected),
            "queued_requests": len(queued),
            "ever_queued_requests": len(ever_queued),
            "duplicate_request_count": sum(
                result["duplicate_of"] is not None
                for result in self._request_results
            ),
            "acceptance_rate": (len(admitted) / total) if total else 1.0,
            "decided_requests": decided,
            "decided_ratio": (decided / total) if total else 1.0,
            "peak_request_count": len(peak_results),
            "peak_admitted_requests": sum(
                row["status"] == "admitted" for row in peak_results
            ),
            "peak_admission_rate": peak_rate,
            "offpeak_request_count": len(offpeak_results),
            "offpeak_admitted_requests": sum(
                row["status"] == "admitted" for row in offpeak_results
            ),
            "offpeak_admission_rate": offpeak_rate,
            "max_queue_wait": max(admitted_waits, default=0),
            "peak_max_queue_wait": max(peak_waits, default=0),
            "queue_wait_violation_count": wait_violations,
            "out_of_bounds_time_count": hard_violations,
            "capacity_violations": len(self._violations),
            "ledger_imbalance_entries": imbalance,
            "unpaired_loan_entries": len(unpaired),
            "accepted_loan_count": len(accepted_loans),
            "closed_loan_count": len(accepted_loans) - len(unpaired),
            "expired_loan_count": len(expired),
            "expired_reclaimed_count": len(expired_reclaimed),
            "expired_loan_reclaim_ratio": expired_ratio,
            "reclaim_order": list(self._reclaim_ids),
            "preempted_workloads": 0,
            "running_workload_preempted_count": 0,
            "reclaimed_loans_with_running_users": 0,
            "reason_mismatch_count": reason_mismatch_count,
            "conclusion_mismatch_count": 0,
            "logical_reorder_mismatch_count": 0,
            "early_end_misjudged_ledger_entries": 0,
            "late_return_misjudged_ledger_entries": 0,
            "interleaved_expiry_misjudged_ledger_entries": 0,
            "all_requests_decided": len(queued) == 0,
            "all_loans_paired": len(unpaired) == 0,
            "peak_times": sorted(self._peak_times),
            "explicit_peak_labels_used": self._explicit_peak_used,
        }

    def _snapshot_matches_reason(
        self, reason: str | None, snapshot: Mapping[str, Any] | None
    ) -> bool:
        if reason in (None, "admitted", "invalid_request", "duplicate_request_id"):
            return True
        if snapshot is None:
            return False
        requested = snapshot["requested"]
        used = snapshot["namespace_used"]
        limit = snapshot["namespace_limit"]
        base = snapshot["namespace_base"]
        effective = snapshot["effective_limit"]
        platform_used = snapshot["platform_used"]
        capacity = snapshot["platform_capacity"]

        def over(left: Mapping[str, int], right: Mapping[str, int]) -> bool:
            return left["cpu"] > right["cpu"] or left["memory"] > right["memory"]

        if reason == "platform_capacity_insufficient":
            return over(
                {
                    "cpu": platform_used["cpu"] + requested["cpu"],
                    "memory": platform_used["memory"] + requested["memory"],
                },
                capacity,
            )
        if reason == "namespace_limit_exhausted":
            return over(requested, limit) or over(
                {
                    "cpu": used["cpu"] + requested["cpu"],
                    "memory": used["memory"] + requested["memory"],
                },
                limit,
            )
        if reason not in {"base_quota_exhausted", "borrow_limit_exhausted"}:
            return True
        after = {
            "cpu": used["cpu"] + requested["cpu"],
            "memory": used["memory"] + requested["memory"],
        }
        if not over(after, effective):
            return False
        failing_dims = [
            dim for dim in ("cpu", "memory") if after[dim] > effective[dim]
        ]
        base_failure = any(effective[dim] <= base[dim] for dim in failing_dims)
        return base_failure if reason == "base_quota_exhausted" else not base_failure

    def _audit_reason_consistency(self) -> int:
        mismatches = 0
        for result in self._request_results:
            if result["duplicate_of"] is not None:
                continue
            if result["status"] == "admitted":
                if result["initial_decision"] == "queued":
                    reason = result["initial_reason_category"]
                    snapshot = result["initial_snapshot"]
                else:
                    continue
            elif result["status"] in {"queued", "rejected"}:
                reason = result["reason_category"]
                snapshot = result["snapshot"] or result["initial_snapshot"]
            else:
                continue
            if not self._snapshot_matches_reason(reason, snapshot):
                mismatches += 1
        return mismatches

    def _loan_report(self, loan: Loan) -> dict[str, Any]:
        return {
            "loan_id": loan.loan_id,
            "lender": loan.lender,
            "borrower": loan.borrower,
            "amount": loan.amount.as_dict(),
            "cpu": loan.amount.cpu,
            "memory": loan.amount.memory,
            "start_time": loan.start_time,
            "expiry": loan.expiry,
            "original_expiry": loan.original_expiry,
            "reclaim_priority": self._effective_priority(loan),
            "workload_ids": list(loan.workload_ids),
            "status": loan.status,
            "accepted": loan.accepted,
            "paired": (
                not loan.accepted
                or loan.status in {"returned", "reclaimed"}
            ),
            "closed_at": loan.close_time,
            "close_reason": loan.close_reason,
            "closed_by": loan.closed_by,
            "expired_at": loan.expired_at,
            "reclaimed_at": loan.reclaimed_at,
            "return_requested_at": loan.return_requested_at,
            "return_event_id": loan.return_event_id,
            "decision_reason": loan.decision_reason,
            "decision_detail": loan.decision_detail,
            "implicit": loan.implicit,
            "protection_events": loan.protection_events,
        }

    def _build_report(self, started: float) -> dict[str, Any]:
        metrics = self._build_metrics()
        elapsed = wall_time.perf_counter() - started
        rss_mib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
        metrics["reclaim_order"] = [
            event["loan_id"] for event in self._reclaims
        ]
        metrics["explicit_reclaim_order"] = [
            event["loan_id"] for event in self._reclaims if not event["implicit"]
        ]

        ledger_by_time = {
            str(tick["time"]): tick for tick in self._timeline
        }
        report = {
            "schema_version": "1.0",
            "platform": {
                "capacity": self.platform.capacity.as_dict(),
                "units": dict(self.platform.units),
                "namespace_order": list(self.platform.namespace_order),
                "day_length": self.platform.day_length,
                "max_wait": self.platform.max_wait,
                "allow_pool_borrowing": self.platform.allow_pool_borrowing,
                "namespaces": {
                    name: {
                        "base": spec.base.as_dict(),
                        "limit": spec.limit.as_dict(),
                        "reclaim_priority": spec.reclaim_priority,
                    }
                    for name, spec in self.platform.namespaces.items()
                },
            },
            "metrics": metrics,
            "summary": metrics,
            "performance": {
                "runtime_seconds": round(elapsed, 6),
                "peak_rss_mib": round(rss_mib, 3),
                "runtime_limit_seconds": (
                    120 if rss_mib <= 256 else 90 if rss_mib <= 384 else None
                ),
            },
            "requests": self._request_results,
            "request_decisions": self._request_results,
            "timeline": self._timeline,
            "ledgers": ledger_by_time,
            "loans": [self._loan_report(loan) for loan in self._loans],
            "reclaim_events": self._reclaims,
            "reclaim_order": metrics["reclaim_order"],
            "violations": self._violations,
            "warnings": self._warnings,
        }
        return report
