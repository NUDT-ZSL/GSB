from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import __version__
from .errors import InputError
from .model import Cycle, DeviceGroup, Event, Scenario, Tenant


def _available(state: "TenantCycleState") -> int:
    return (
        state.tenant.base_quota
        + state.borrowed_in_outstanding
        - state.lend_out_outstanding
        - state.admitted_usage_units
    )


@dataclass
class TenantCycleState:
    tenant: Tenant
    cycle: Cycle
    reported_units: int = 0
    admitted_usage_units: int = 0
    suppressed_units: int = 0
    messages: int = 0
    report_event_count: int = 0
    borrowed_in_outstanding: int = 0
    lend_out_outstanding: int = 0
    has_lent: bool = False
    channel_stats: dict[str, dict[str, int]] = field(default_factory=dict)
    admitted_lots: list[list[Any]] = field(default_factory=list)
    suppression_active: bool = False
    suppression_activation_count: int = 0
    first_suppressed_at: int | None = None
    last_suppressed_at: int | None = None
    first_suppression_event_seq: int | str | None = None
    restored_at: int | None = None
    restore_event_seq: int | str | None = None
    restore_reason: str | None = None
    last_event_at: int = 0
    last_event_seq: int | str | None = None


@dataclass
class LoanState:
    loan_id: str
    application_id: str
    cycle_id: str
    lender_id: str
    borrower_id: str
    amount: int
    guarantee_return: int
    priority: int
    start_at: int
    end_at: int
    granted_at: int
    grant_event_seq: int | str
    loan_order: int
    remaining: int
    recovered: int = 0
    returned: int = 0
    status: str = "active"
    recovery_ids: list[str] = field(default_factory=list)
    return_event_seqs: list[int | str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "loan_id": self.loan_id,
            "application_id": self.application_id,
            "cycle_id": self.cycle_id,
            "lender_id": self.lender_id,
            "borrower_id": self.borrower_id,
            "amount_units": self.amount,
            "guarantee_return_units": self.guarantee_return,
            "priority": self.priority,
            "start_at": self.start_at,
            "end_at": self.end_at,
            "granted_at": self.granted_at,
            "grant_event_seq": self.grant_event_seq,
            "remaining_units": self.remaining,
            "recovered_units": self.recovered,
            "returned_units": self.returned,
            "status": self.status,
            "recovery_ids": list(self.recovery_ids),
            "return_event_seqs": list(self.return_event_seqs),
        }


class ReplayEngine:
    """Pure, deterministic replay of one parsed scenario."""

    def __init__(self, scenario: Scenario):
        self.scenario = scenario
        self.states: dict[tuple[str, str], TenantCycleState] = {}
        for cycle in scenario.cycles:
            for tenant_id in scenario.tenant_order:
                tenant = scenario.tenants[tenant_id]
                state = TenantCycleState(tenant=tenant, cycle=cycle)
                state.last_event_at = cycle.start_at
                self.states[(cycle.cycle_id, tenant_id)] = state

        self.loans: dict[str, LoanState] = {}
        self.loan_order: list[str] = []
        self.borrow_grants: list[dict[str, Any]] = []
        self.borrow_rejections: list[dict[str, Any]] = []
        self.loan_returns: list[dict[str, Any]] = []
        self.recoveries: list[dict[str, Any]] = []
        self.guarantee_checks: list[dict[str, Any]] = []
        self.suppression_events: list[dict[str, Any]] = []
        self.suppression_deductions: list[dict[str, Any]] = []
        self.lendable_history: list[dict[str, Any]] = []
        self._event_txn_counters: dict[tuple[str, str], int] = {}

    def run(self) -> dict[str, Any]:
        scheduled: list[tuple[int, int, int, dict[str, Any]]] = []
        for event in self.scenario.events:
            scheduled.append(
                (
                    event.at,
                    1,
                    event.input_order,
                    {"kind": "input", "event": event},
                )
            )
        for cycle in self.scenario.cycles:
            scheduled.append(
                (
                    cycle.end_at,
                    0,
                    cycle.order,
                    {"kind": "auto_settle", "cycle": cycle},
                )
            )
        scheduled.sort(key=lambda item: (item[0], item[1], item[2]))

        for at, _, _, item in scheduled:
            if item["kind"] == "auto_settle":
                cycle: Cycle = item["cycle"]
                affected = self._settle_cycle(
                    cycle,
                    at,
                    event_seq=f"AUTO-SETTLE-{cycle.cycle_id}",
                    tenant_id=None,
                )
                self._record_snapshots(
                    affected,
                    at,
                    f"AUTO-SETTLE-{cycle.cycle_id}",
                    "after_auto_settlement",
                )
                continue

            event: Event = item["event"]
            affected = self._process_event(event)
            self._record_snapshots(
                affected,
                event.at,
                event.event_seq,
                "after_event",
            )

        self._record_cycle_resets()
        for cycle in self.scenario.cycles:
            for tenant_id in self.scenario.tenant_order:
                state = self.states[(cycle.cycle_id, tenant_id)]
                self._record_snapshot(
                    state,
                    state.cycle.end_at,
                    f"FINAL-{cycle.cycle_id}",
                    "final",
                )
        return self._build_result()

    def _state(self, cycle_id: str, tenant_id: str) -> TenantCycleState:
        try:
            return self.states[(cycle_id, tenant_id)]
        except KeyError as exc:
            raise InputError(
                f"missing tenant-cycle state: {tenant_id}/{cycle_id}"
            ) from exc

    def _process_event(self, event: Event) -> set[tuple[str, str]]:
        cycle = self.scenario.cycle_by_id[event.cycle_id]
        if event.event_type == "report":
            return self._process_report(event, cycle)
        if event.event_type == "borrow_apply":
            return self._process_borrow_apply(event, cycle)
        if event.event_type == "borrow_return":
            return self._process_borrow_return(event, cycle)
        if event.event_type == "recovery":
            return self._process_recovery(event, cycle)
        if event.event_type == "settle":
            tenant_id = event.raw.get("tenant_id")
            return self._settle_cycle(
                cycle,
                event.at,
                event.event_seq,
                tenant_id,
            )
        raise InputError(f"unsupported event type: {event.event_type}")

    def _touch(
        self,
        state: TenantCycleState,
        at: int,
        event_seq: int | str,
    ) -> None:
        state.last_event_at = at
        state.last_event_seq = event_seq

    def _process_report(
        self,
        event: Event,
        cycle: Cycle,
    ) -> set[tuple[str, str]]:
        raw = event.raw
        group: DeviceGroup = self.scenario.device_groups[raw["group_id"]]
        state = self._state(cycle.cycle_id, group.tenant_id)
        messages = raw["messages"]
        units = messages * group.units_per_message
        state.messages += messages
        state.report_event_count += 1
        state.reported_units += units
        self._touch(state, event.at, event.event_seq)

        channel = state.channel_stats.setdefault(
            group.group_id,
            {
                "messages": 0,
                "reported_units": 0,
                "admitted_units": 0,
                "suppressed_units": 0,
                "event_count": 0,
                "first_event_seq": event.event_seq,
                "last_event_seq": event.event_seq,
            },
        )
        channel["messages"] += messages
        channel["reported_units"] += units
        channel["event_count"] += 1
        channel["last_event_seq"] = event.event_seq

        credit_cap = max(
            0,
            state.tenant.base_quota
            + state.borrowed_in_outstanding
            - state.lend_out_outstanding,
        )
        allowance = max(0, credit_cap - state.admitted_usage_units)
        admitted = min(units, allowance)
        excess = units - admitted
        state.admitted_usage_units += admitted
        channel["admitted_units"] += admitted
        if admitted:
            state.admitted_lots.append([group.group_id, admitted])

        if excess:
            channel["suppressed_units"] += excess
            self._apply_suppression_delta(
                state,
                excess,
                event.at,
                event.event_seq,
                "report_exceeds_available_quota",
            )

        affected: set[tuple[str, str]] = {(cycle.cycle_id, state.tenant.tenant_id)}
        if (
            state.lend_out_outstanding > 0
            and _available(state) < state.tenant.guarantee_min
        ):
            affected.update(
                self._recover(
                    state,
                    event.at,
                    event.event_seq,
                    reason="lender_burst_report",
                    target=None,
                    settlement=False,
                )
            )
        return affected

    def _process_borrow_apply(
        self,
        event: Event,
        cycle: Cycle,
    ) -> set[tuple[str, str]]:
        raw = event.raw
        lender_id = raw["lender_id"]
        borrower_id = raw["borrower_id"]
        lender = self._state(cycle.cycle_id, lender_id)
        borrower = self._state(cycle.cycle_id, borrower_id)
        self._touch(lender, event.at, event.event_seq)
        self._touch(borrower, event.at, event.event_seq)

        amount = raw["amount"]
        guarantee_return = raw.get("guarantee_return", amount)
        start_at = raw.get("start_at", event.at)
        end_at = raw["end_at"]
        priority = raw.get("priority", 0)
        application_id = raw.get("application_id", f"APP-{event.event_seq}")
        loan_id = raw.get("loan_id", f"LN-{application_id}")

        term = end_at - start_at
        lender_snapshot = self._lendable_snapshot(
            lender,
            event.at,
            event.event_seq,
            "before_application",
        )
        borrower_remaining = max(
            0, borrower.tenant.borrow_limit - borrower.borrowed_in_outstanding
        )
        reason_code: str | None = None
        reason: str | None = None
        if lender_id == borrower_id:
            reason_code = "same_tenant"
            reason = "lender and borrower must be different tenants"
        elif term > self.scenario.max_lease:
            reason_code = "lease_term_exceeds_max"
            reason = (
                f"lease term {term} exceeds max_lease "
                f"{self.scenario.max_lease}"
            )
        elif start_at < cycle.start_at or end_at > cycle.end_at:
            reason_code = "lease_crosses_cycle"
            reason = "lease must stay inside one settlement cycle"
        elif guarantee_return > amount:
            reason_code = "invalid_guarantee_return"
            reason = "guarantee_return cannot exceed borrowed amount"
        elif amount > borrower_remaining:
            reason_code = "borrower_borrow_limit_exceeded"
            reason = (
                f"amount {amount} exceeds borrower remaining "
                f"{borrower_remaining}"
            )
        elif amount > lender_snapshot["lendable_upper_units"]:
            reason_code = "lender_lendable_exhausted"
            reason = (
                f"amount {amount} exceeds lender lendable upper "
                f"{lender_snapshot['lendable_upper_units']}"
            )

        base_record: dict[str, Any] = {
            "application_id": application_id,
            "proposed_loan_id": loan_id,
            "event_seq": event.event_seq,
            "at": event.at,
            "cycle_id": cycle.cycle_id,
            "lender_id": lender_id,
            "borrower_id": borrower_id,
            "amount_units": amount,
            "guarantee_return_units": guarantee_return,
            "priority": priority,
            "start_at": start_at,
            "end_at": end_at,
            "term_units": term,
            "lender_lendable_upper_units": lender_snapshot[
                "lendable_upper_units"
            ],
            "borrower_remaining_units": borrower_remaining,
        }

        if reason_code is not None:
            rejection = dict(base_record)
            rejection.update(
                {
                    "status": "rejected",
                    "reason_code": reason_code,
                    "reason": reason,
                }
            )
            self.borrow_rejections.append(rejection)
            return {
                (cycle.cycle_id, lender_id),
                (cycle.cycle_id, borrower_id),
            }

        if loan_id in self.loans:
            raise InputError(f"duplicate loan_id: {loan_id}")

        loan = LoanState(
            loan_id=loan_id,
            application_id=application_id,
            cycle_id=cycle.cycle_id,
            lender_id=lender_id,
            borrower_id=borrower_id,
            amount=amount,
            guarantee_return=guarantee_return,
            priority=priority,
            start_at=start_at,
            end_at=end_at,
            granted_at=event.at,
            grant_event_seq=event.event_seq,
            loan_order=len(self.loan_order) + 1,
            remaining=amount,
        )
        self.loans[loan_id] = loan
        self.loan_order.append(loan_id)
        lender.lend_out_outstanding += amount
        lender.has_lent = True
        borrower.borrowed_in_outstanding += amount

        grant = dict(base_record)
        grant.update(
            {
                "loan_id": loan_id,
                "status": "granted",
                "lender_lendable_after_units": self._lendable_snapshot(
                    lender,
                    event.at,
                    event.event_seq,
                    "after_application",
                    record=False,
                )["lendable_upper_units"],
                "borrower_remaining_after_units": max(
                    0,
                    borrower.tenant.borrow_limit
                    - borrower.borrowed_in_outstanding,
                ),
            }
        )
        self.borrow_grants.append(grant)
        return {
            (cycle.cycle_id, lender_id),
            (cycle.cycle_id, borrower_id),
        }

    def _process_borrow_return(
        self,
        event: Event,
        cycle: Cycle,
    ) -> set[tuple[str, str]]:
        loan_id = event.raw["loan_id"]
        loan = self.loans.get(loan_id)
        if loan is None:
            raise InputError(f"borrow_return references unknown loan: {loan_id}")
        if loan.cycle_id != cycle.cycle_id:
            raise InputError("borrow_return cannot cross a settlement cycle")
        if loan.status != "active" or loan.remaining <= 0:
            raise InputError(f"borrow_return references inactive loan: {loan_id}")

        amount = event.raw.get("amount", loan.remaining)
        if amount > loan.remaining:
            raise InputError(
                f"borrow_return amount {amount} exceeds remaining "
                f"{loan.remaining}"
            )

        lender = self._state(cycle.cycle_id, loan.lender_id)
        borrower = self._state(cycle.cycle_id, loan.borrower_id)
        before_remaining = loan.remaining
        loan.remaining -= amount
        loan.returned += amount
        loan.return_event_seqs.append(event.event_seq)
        if loan.remaining == 0:
            loan.status = "settled" if loan.recovered else "returned"
        lender.lend_out_outstanding -= amount
        borrower.borrowed_in_outstanding -= amount
        self._touch(lender, event.at, event.event_seq)
        self._touch(borrower, event.at, event.event_seq)

        return_id = self._transaction_id(
            event.event_seq,
            "return",
            loan.loan_id,
        )
        self.loan_returns.append(
            {
                "return_id": return_id,
                "event_seq": event.event_seq,
                "at": event.at,
                "cycle_id": cycle.cycle_id,
                "loan_id": loan.loan_id,
                "lender_id": loan.lender_id,
                "borrower_id": loan.borrower_id,
                "amount_units": amount,
                "remaining_before_units": before_remaining,
                "remaining_after_units": loan.remaining,
                "guarantee_return_units": loan.guarantee_return,
                "status_after": loan.status,
                "end_at": loan.end_at,
            }
        )

        delta = self._reconcile_capacity(
            borrower,
            event.at,
            event.event_seq,
            "borrowed_quota_returned",
        )
        if (
            borrower.borrowed_in_outstanding == 0
            and delta == 0
            and borrower.suppression_active
        ):
            self._restore_suppression(
                borrower,
                event.at,
                event.event_seq,
                "borrowed_quota_returned",
            )
        return {
            (cycle.cycle_id, loan.lender_id),
            (cycle.cycle_id, loan.borrower_id),
        }

    def _process_recovery(
        self,
        event: Event,
        cycle: Cycle,
    ) -> set[tuple[str, str]]:
        lender = self._state(cycle.cycle_id, event.raw["lender_id"])
        self._touch(lender, event.at, event.event_seq)
        reason = event.raw.get("reason", "burst")
        if reason == "settlement":
            return self._recover(
                lender,
                event.at,
                event.event_seq,
                reason="explicit_settlement",
                target=None,
                settlement=True,
            )
        target = event.raw.get("amount")
        return self._recover(
            lender,
            event.at,
            event.event_seq,
            reason=str(reason),
            target=target,
            settlement=False,
        )

    def _recover(
        self,
        lender: TenantCycleState,
        at: int,
        event_seq: int | str,
        *,
        reason: str,
        target: int | None,
        settlement: bool,
    ) -> set[tuple[str, str]]:
        candidates = self._recovery_candidates(lender, at)
        affected: set[tuple[str, str]] = {
            (lender.cycle.cycle_id, lender.tenant.tenant_id)
        }
        if not candidates:
            if lender.has_lent:
                self._enforce_lender_floor(lender, at, event_seq)
            return affected

        if settlement:
            recover_target: int | None = None
        elif target is None:
            recover_target = max(
                0,
                lender.tenant.guarantee_min - _available(lender),
            )
        else:
            recover_target = min(target, lender.lend_out_outstanding)
        if not settlement and (recover_target is None or recover_target <= 0):
            return affected

        remaining_target = recover_target
        borrower_states: dict[str, TenantCycleState] = {}
        for loan in candidates:
            if loan.remaining <= 0:
                continue
            if settlement:
                amount = loan.remaining
            else:
                if remaining_target is None or remaining_target <= 0:
                    break
                amount = min(loan.remaining, remaining_target)
            if amount <= 0:
                continue

            before_remaining = loan.remaining
            was_expired = loan.end_at <= at
            loan.remaining -= amount
            loan.recovered += amount
            lender.lend_out_outstanding -= amount
            borrower = self._state(lender.cycle.cycle_id, loan.borrower_id)
            borrower.borrowed_in_outstanding -= amount
            self._touch(lender, at, event_seq)
            self._touch(borrower, at, event_seq)
            borrower_states[loan.borrower_id] = borrower
            loan_closed = loan.remaining == 0
            if loan_closed:
                loan.status = "settled"
            else:
                loan.status = "active"

            recovery_id = self._transaction_id(
                event_seq,
                "recovery",
                loan.loan_id,
            )
            loan.recovery_ids.append(recovery_id)
            self.recoveries.append(
                {
                    "recovery_id": recovery_id,
                    "event_seq": event_seq,
                    "at": at,
                    "cycle_id": lender.cycle.cycle_id,
                    "lender_id": lender.tenant.tenant_id,
                    "borrower_id": loan.borrower_id,
                    "loan_id": loan.loan_id,
                    "amount_units": amount,
                    "reason": reason,
                    "settlement_triggered": settlement,
                    "was_expired": was_expired,
                    "priority": loan.priority,
                    "remaining_before_units": before_remaining,
                    "remaining_after_units": loan.remaining,
                    "loan_closed": loan_closed,
                    "guarantee_return_units": loan.guarantee_return,
                    "lease_start_at_after": loan.start_at,
                    "lease_end_at_after": loan.end_at,
                    "remaining_lease_units_at_recovery": max(
                        0, loan.end_at - at
                    ),
                    "recovery_order_key": [
                        0 if was_expired else 1,
                        loan.priority,
                        loan.end_at,
                        loan.loan_order,
                    ],
                    "lender_available_after_units": _available(lender),
                }
            )
            if not settlement:
                assert remaining_target is not None
                remaining_target -= amount

        for tenant_id in sorted(
            borrower_states,
            key=lambda item: self.scenario.tenants[item].order,
        ):
            borrower = borrower_states[tenant_id]
            self._reconcile_capacity(
                borrower,
                at,
                event_seq,
                "borrowed_quota_recovered",
            )
            affected.add((borrower.cycle.cycle_id, tenant_id))

        self._enforce_lender_floor(lender, at, event_seq)
        available_after = _available(lender)
        self.guarantee_checks.append(
            {
                "event_seq": event_seq,
                "at": at,
                "cycle_id": lender.cycle.cycle_id,
                "lender_id": lender.tenant.tenant_id,
                "reason": reason,
                "available_after_units": available_after,
                "guarantee_min_units": lender.tenant.guarantee_min,
                "ok": available_after >= lender.tenant.guarantee_min,
            }
        )
        return affected

    def _recovery_candidates(
        self,
        lender: TenantCycleState,
        at: int,
    ) -> list[LoanState]:
        candidates = [
            loan
            for loan in self.loans.values()
            if loan.lender_id == lender.tenant.tenant_id
            and loan.cycle_id == lender.cycle.cycle_id
            and loan.status == "active"
            and loan.remaining > 0
        ]
        candidates.sort(
            key=lambda loan: (
                0 if loan.end_at <= at else 1,
                loan.priority,
                loan.end_at,
                loan.loan_order,
            )
        )
        return candidates

    def _settle_cycle(
        self,
        cycle: Cycle,
        at: int,
        event_seq: int | str,
        tenant_id: str | None,
    ) -> set[tuple[str, str]]:
        affected: set[tuple[str, str]] = set()
        tenant_ids = (
            [tenant_id]
            if tenant_id is not None
            else list(self.scenario.tenant_order)
        )
        for current_tenant_id in tenant_ids:
            lender = self._state(cycle.cycle_id, current_tenant_id)
            self._touch(lender, at, event_seq)
            affected.update(
                self._recover(
                    lender,
                    at,
                    event_seq,
                    reason="cycle_settlement",
                    target=None,
                    settlement=True,
                )
            )
            if lender.has_lent:
                self._enforce_lender_floor(lender, at, event_seq)
        return affected

    def _enforce_lender_floor(
        self,
        state: TenantCycleState,
        at: int,
        event_seq: int | str,
    ) -> None:
        if not state.has_lent:
            return
        if _available(state) >= state.tenant.guarantee_min:
            return
        floor_credit = max(
            0,
            state.tenant.base_quota
            + state.borrowed_in_outstanding
            - state.lend_out_outstanding
            - state.tenant.guarantee_min,
        )
        self._reconcile_capacity(
            state,
            at,
            event_seq,
            "guarantee_floor_recovery",
            credit=floor_credit,
        )

    def _reconcile_capacity(
        self,
        state: TenantCycleState,
        at: int,
        event_seq: int | str,
        reason: str,
        *,
        credit: int | None = None,
    ) -> int:
        if credit is None:
            credit = max(
                0,
                state.tenant.base_quota
                + state.borrowed_in_outstanding
                - state.lend_out_outstanding,
            )
        if state.admitted_usage_units <= credit:
            return 0
        delta = state.admitted_usage_units - credit
        state.admitted_usage_units = credit
        self._apply_suppression_delta(
            state,
            delta,
            at,
            event_seq,
            reason,
            reclassify_channels=True,
        )
        return delta

    def _apply_suppression_delta(
        self,
        state: TenantCycleState,
        delta: int,
        at: int,
        event_seq: int | str,
        reason: str,
        *,
        reclassify_channels: bool = False,
    ) -> None:
        if delta <= 0:
            return
        if reclassify_channels:
            self._reclassify_channel_units(state, delta)
        state.suppressed_units += delta
        state.last_suppressed_at = at
        self.suppression_deductions.append(
            {
                "tenant_id": state.tenant.tenant_id,
                "cycle_id": state.cycle.cycle_id,
                "event_seq": event_seq,
                "at": at,
                "reason": reason,
                "deducted_units": delta,
            }
        )
        if state.suppression_active:
            return
        state.suppression_active = True
        state.suppression_activation_count += 1
        state.first_suppressed_at = at
        state.first_suppression_event_seq = event_seq
        self.suppression_events.append(
            {
                "action": "suppressed",
                "tenant_id": state.tenant.tenant_id,
                "cycle_id": state.cycle.cycle_id,
                "event_seq": event_seq,
                "at": at,
                "reason": reason,
                "overage_units": state.suppressed_units,
            }
        )

    def _reclassify_channel_units(
        self,
        state: TenantCycleState,
        delta: int,
    ) -> None:
        remaining = delta
        while remaining > 0 and state.admitted_lots:
            group_id, lot_units = state.admitted_lots[-1]
            take = min(lot_units, remaining)
            channel = state.channel_stats[group_id]
            channel["admitted_units"] -= take
            channel["suppressed_units"] += take
            remaining -= take
            lot_units -= take
            if lot_units == 0:
                state.admitted_lots.pop()
            else:
                state.admitted_lots[-1][1] = lot_units
        if remaining > 0:
            raise InputError(
                "suppression reclassification exceeds recorded admitted lots"
            )

    def _restore_suppression(
        self,
        state: TenantCycleState,
        at: int,
        event_seq: int | str,
        reason: str,
    ) -> None:
        if not state.suppression_active:
            return
        state.suppression_active = False
        state.restored_at = at
        state.restore_event_seq = event_seq
        state.restore_reason = reason
        self.suppression_events.append(
            {
                "action": "restored",
                "tenant_id": state.tenant.tenant_id,
                "cycle_id": state.cycle.cycle_id,
                "event_seq": event_seq,
                "at": at,
                "reason": reason,
                "suppressed_units": state.suppressed_units,
            }
        )

    def _record_cycle_resets(self) -> None:
        for tenant_id in self.scenario.tenant_order:
            previous: TenantCycleState | None = None
            for cycle in self.scenario.cycles:
                state = self._state(cycle.cycle_id, tenant_id)
                if previous is not None and previous.suppression_active:
                    self.suppression_events.append(
                        {
                            "action": "restored",
                            "tenant_id": tenant_id,
                            "cycle_id": cycle.cycle_id,
                            "event_seq": f"AUTO-CYCLE-{cycle.cycle_id}",
                            "at": cycle.start_at,
                            "reason": "new_cycle_reset",
                            "suppressed_units": previous.suppressed_units,
                        }
                    )
                    if state.first_suppressed_at is None:
                        state.restored_at = cycle.start_at
                        state.restore_event_seq = f"AUTO-CYCLE-{cycle.cycle_id}"
                        state.restore_reason = "new_cycle_reset"
                previous = state
        self.suppression_events.sort(
            key=lambda event: event["at"]
        )
        self.suppression_deductions.sort(
            key=lambda event: event["at"]
        )

    def _transaction_id(
        self,
        event_seq: int | str,
        kind: str,
        loan_id: str,
    ) -> str:
        key = (str(event_seq), f"{kind}:{loan_id}")
        index = self._event_txn_counters.get(key, 0) + 1
        self._event_txn_counters[key] = index
        return f"{kind.upper()}-{event_seq}-{loan_id}-{index}"

    def _lendable_snapshot(
        self,
        state: TenantCycleState,
        at: int,
        event_seq: int | str,
        phase: str,
        *,
        record: bool = True,
    ) -> dict[str, Any]:
        base = state.tenant.base_quota
        used = state.admitted_usage_units
        guarantee = state.tenant.guarantee_min
        lent = state.lend_out_outstanding
        usage_idle = base - used
        guarantee_cap = usage_idle - guarantee
        after_lent_cap = guarantee_cap - lent

        if usage_idle <= 0:
            binding = "usage_idle"
        elif guarantee_cap <= 0:
            binding = "guarantee_min"
        elif after_lent_cap <= 0:
            binding = "unrecovered_lent"
        else:
            binding = "none"
        if lent > 0:
            limiting_factor = "unrecovered_lent"
        elif guarantee > 0:
            limiting_factor = "guarantee_min"
        elif used > 0:
            limiting_factor = "usage_idle"
        else:
            limiting_factor = "none"

        borrow_limit = state.tenant.borrow_limit
        borrowed_in = state.borrowed_in_outstanding
        snapshot = {
            "tenant_id": state.tenant.tenant_id,
            "cycle_id": state.cycle.cycle_id,
            "at": at,
            "event_seq": event_seq,
            "phase": phase,
            "base_quota_units": base,
            "used_quota_units": used,
            "usage_idle_units": usage_idle,
            "guarantee_min_units": guarantee,
            "guarantee_reserved_cap_units": guarantee_cap,
            "unrecovered_lent_units": lent,
            "after_unrecovered_lent_units": after_lent_cap,
            "lendable_upper_units": max(0, after_lent_cap),
            "binding_constraint": binding,
            "limiting_factor": limiting_factor,
            "borrow_limit_units": borrow_limit,
            "borrowed_in_outstanding_units": borrowed_in,
            "borrowable_remaining_units": max(0, borrow_limit - borrowed_in),
            "suppression_active": state.suppression_active,
        }
        if record:
            self.lendable_history.append(snapshot)
        return snapshot

    def _record_snapshot(
        self,
        state: TenantCycleState,
        at: int,
        event_seq: int | str,
        phase: str,
    ) -> None:
        self._lendable_snapshot(state, at, event_seq, phase)

    def _record_snapshots(
        self,
        states: set[tuple[str, str]],
        at: int,
        event_seq: int | str,
        phase: str,
    ) -> None:
        ordered = sorted(
            states,
            key=lambda key: (
                self.scenario.cycle_by_id[key[0]].order,
                self.scenario.tenants[key[1]].order,
            ),
        )
        for cycle_id, tenant_id in ordered:
            self._record_snapshot(
                self._state(cycle_id, tenant_id),
                at,
                event_seq,
                phase,
            )

    def _build_result(self) -> dict[str, Any]:
        accounts: list[dict[str, Any]] = []
        usage_ledger: list[dict[str, Any]] = []
        for cycle in self.scenario.cycles:
            for tenant_id in self.scenario.tenant_order:
                state = self._state(cycle.cycle_id, tenant_id)
                available = _available(state)
                guarantee_applicable = state.has_lent
                guarantee_ok = (
                    available >= state.tenant.guarantee_min
                    if guarantee_applicable
                    else True
                )
                final_snapshot = self._lendable_snapshot(
                    state,
                    cycle.end_at,
                    f"FINAL-{cycle.cycle_id}",
                    "final",
                    record=False,
                )
                groups = [
                    group_id
                    for group_id in self.scenario.group_order
                    if self.scenario.device_groups[group_id].tenant_id == tenant_id
                ]
                account = {
                    "cycle_id": cycle.cycle_id,
                    "tenant_id": tenant_id,
                    "base_quota_units": state.tenant.base_quota,
                    "borrow_limit_units": state.tenant.borrow_limit,
                    "guarantee_min_units": state.tenant.guarantee_min,
                    "borrowed_in_outstanding_units": state.borrowed_in_outstanding,
                    "lend_out_outstanding_units": state.lend_out_outstanding,
                    "reported_units": state.reported_units,
                    "admitted_usage_units": state.admitted_usage_units,
                    "suppressed_units": state.suppressed_units,
                    "available_quota_units": available,
                    "guarantee_held_units": min(
                        state.tenant.guarantee_min,
                        max(0, available),
                    ),
                    "free_after_guarantee_units": max(
                        0, available - state.tenant.guarantee_min
                    ),
                    "guarantee_applicable": guarantee_applicable,
                    "guarantee_floor_ok": guarantee_ok,
                    "lendable_upper_units": final_snapshot[
                        "lendable_upper_units"
                    ],
                    "lendable_binding_constraint": final_snapshot[
                        "binding_constraint"
                    ],
                    "borrowable_remaining_units": final_snapshot[
                        "borrowable_remaining_units"
                    ],
                    "suppression_status": (
                        "suppressed"
                        if state.suppression_active
                        else "not_suppressed"
                    ),
                    "suppression_activation_count": (
                        state.suppression_activation_count
                    ),
                    "first_suppressed_at": state.first_suppressed_at,
                    "restored_at": state.restored_at,
                    "restore_reason": state.restore_reason,
                    "report_event_count": state.report_event_count,
                    "device_groups": groups,
                    "last_event_at": state.last_event_at,
                    "last_event_seq": state.last_event_seq,
                }
                accounts.append(account)
                usage_ledger.append(
                    {
                        "cycle_id": cycle.cycle_id,
                        "tenant_id": tenant_id,
                        "device_groups": groups,
                        "report_event_count": state.report_event_count,
                        "messages": state.messages,
                        "reported_units": state.reported_units,
                        "admitted_usage_units": state.admitted_usage_units,
                        "suppressed_units": state.suppressed_units,
                        "last_event_at": state.last_event_at,
                        "last_event_seq": state.last_event_seq,
                    }
                )

        channel_usage: list[dict[str, Any]] = []
        for cycle in self.scenario.cycles:
            for tenant_id in self.scenario.tenant_order:
                state = self._state(cycle.cycle_id, tenant_id)
                for group_id in self.scenario.group_order:
                    group = self.scenario.device_groups[group_id]
                    if group.tenant_id != tenant_id:
                        continue
                    stats = state.channel_stats.get(
                        group_id,
                        {
                            "messages": 0,
                            "reported_units": 0,
                            "admitted_units": 0,
                            "suppressed_units": 0,
                            "event_count": 0,
                            "first_event_seq": None,
                            "last_event_seq": None,
                        },
                    )
                    overflow = max(
                        0, stats["admitted_units"] - group.channel_capacity
                    )
                    channel_usage.append(
                        {
                            "cycle_id": cycle.cycle_id,
                            "tenant_id": tenant_id,
                            "group_id": group_id,
                            "channel_id": group.channel_id,
                            "unit_name": group.unit_name,
                            "units_per_message": group.units_per_message,
                            "channel_capacity_units": group.channel_capacity,
                            "messages": stats["messages"],
                            "reported_units": stats["reported_units"],
                            "channel_used_units": stats["admitted_units"],
                            "admitted_units": stats["admitted_units"],
                            "suppressed_units": stats["suppressed_units"],
                            "channel_overflow_units": overflow,
                            "within_channel_capacity": overflow == 0,
                            "report_event_count": stats["event_count"],
                            "first_event_seq": stats["first_event_seq"],
                            "last_event_seq": stats["last_event_seq"],
                        }
                    )

        final_lendable = [
            self._lendable_snapshot(
                self._state(cycle.cycle_id, tenant_id),
                cycle.end_at,
                f"FINAL-{cycle.cycle_id}",
                "final",
                record=False,
            )
            for cycle in self.scenario.cycles
            for tenant_id in self.scenario.tenant_order
        ]

        suppression = []
        for cycle in self.scenario.cycles:
            for tenant_id in self.scenario.tenant_order:
                state = self._state(cycle.cycle_id, tenant_id)
                suppression.append(
                    {
                        "tenant_id": tenant_id,
                        "cycle_id": cycle.cycle_id,
                        "status": (
                            "suppressed"
                            if state.suppression_active
                            else "not_suppressed"
                        ),
                        "first_suppressed_at": state.first_suppressed_at,
                        "last_suppressed_at": state.last_suppressed_at,
                        "first_suppression_event_seq": (
                            state.first_suppression_event_seq
                        ),
                        "reported_units": state.reported_units,
                        "admitted_usage_units": state.admitted_usage_units,
                        "suppressed_units": state.suppressed_units,
                        "suppression_activation_count": (
                            state.suppression_activation_count
                        ),
                        "restored_at": state.restored_at,
                        "restore_event_seq": state.restore_event_seq,
                        "restore_reason": state.restore_reason,
                    }
                )

        conservation = self._build_conservation(accounts)
        loans = [
            self.loans[loan_id].as_dict() for loan_id in self.loan_order
        ]
        return {
            "schema_version": 1,
            "scenario_id": self.scenario.scenario_id,
            "engine": {
                "name": "quota-kernel",
                "version": __version__,
                "replay_mode": "deterministic_full_replay",
            },
            "input_sha256": self.scenario.input_sha256,
            "cycles": [
                {
                    "cycle_id": cycle.cycle_id,
                    "start_at": cycle.start_at,
                    "end_at": cycle.end_at,
                }
                for cycle in self.scenario.cycles
            ],
            "usage_ledger": usage_ledger,
            "channel_usage": channel_usage,
            "accounts": accounts,
            "lendable_upper": final_lendable,
            "lendable_history": self.lendable_history,
            "loans": loans,
            "borrow_grants": self.borrow_grants,
            "borrow_rejections": self.borrow_rejections,
            "loan_returns": self.loan_returns,
            "recoveries": self.recoveries,
            "guarantee_checks": self.guarantee_checks,
            "suppression": suppression,
            "suppression_events": self.suppression_events,
            "suppression_deductions": self.suppression_deductions,
            "conservation": conservation,
            "summary": {
                "tenants": len(self.scenario.tenants),
                "device_groups": len(self.scenario.device_groups),
                "cycles": len(self.scenario.cycles),
                "reported_units": sum(
                    account["reported_units"] for account in accounts
                ),
                "admitted_usage_units": sum(
                    account["admitted_usage_units"] for account in accounts
                ),
                "suppressed_units": sum(
                    account["suppressed_units"] for account in accounts
                ),
                "grants": len(self.borrow_grants),
                "rejections": len(self.borrow_rejections),
                "recoveries": len(self.recoveries),
                "returns": len(self.loan_returns),
                "suppressed_tenant_cycles": sum(
                    1
                    for item in suppression
                    if item["status"] == "suppressed"
                ),
            },
        }

    def _build_conservation(
        self,
        accounts: list[dict[str, Any]],
    ) -> dict[str, Any]:
        by_cycle: dict[str, list[dict[str, Any]]] = {
            cycle.cycle_id: [] for cycle in self.scenario.cycles
        }
        for account in accounts:
            by_cycle[account["cycle_id"]].append(account)

        cycle_reports: list[dict[str, Any]] = []
        first_unbalanced: dict[str, Any] | None = None
        first_guarantee_violation: dict[str, Any] | None = None
        for cycle in self.scenario.cycles:
            rows: list[dict[str, Any]] = []
            for account in by_cycle[cycle.cycle_id]:
                supply = (
                    account["base_quota_units"]
                    + account["borrowed_in_outstanding_units"]
                    - account["lend_out_outstanding_units"]
                )
                consumed_and_available = (
                    account["admitted_usage_units"]
                    + account["available_quota_units"]
                )
                delta = supply - consumed_and_available
                row = {
                    "tenant_id": account["tenant_id"],
                    "base_quota_units": account["base_quota_units"],
                    "borrowed_in_outstanding_units": account[
                        "borrowed_in_outstanding_units"
                    ],
                    "lend_out_outstanding_units": account[
                        "lend_out_outstanding_units"
                    ],
                    "admitted_usage_units": account["admitted_usage_units"],
                    "available_quota_units": account["available_quota_units"],
                    "guarantee_min_units": account["guarantee_min_units"],
                    "guarantee_held_units": account["guarantee_held_units"],
                    "free_after_guarantee_units": account[
                        "free_after_guarantee_units"
                    ],
                    "visible_supply_units": supply,
                    "used_plus_available_units": consumed_and_available,
                    "available_decomposition_units": (
                        account["guarantee_held_units"]
                        + account["free_after_guarantee_units"]
                    ),
                    "available_decomposition_delta_units": (
                        account["available_quota_units"]
                        - account["guarantee_held_units"]
                        - account["free_after_guarantee_units"]
                    ),
                    "delta_units": delta,
                    "balanced": delta == 0,
                    "guarantee_applicable": account["guarantee_applicable"],
                    "guarantee_floor_ok": account["guarantee_floor_ok"],
                }
                rows.append(row)
                if delta != 0 and first_unbalanced is None:
                    first_unbalanced = {
                        "cycle_id": cycle.cycle_id,
                        "tenant_id": account["tenant_id"],
                        "delta_units": delta,
                        "event_seq": account["last_event_seq"],
                    }
                if (
                    not account["guarantee_floor_ok"]
                    and first_guarantee_violation is None
                ):
                    first_guarantee_violation = {
                        "cycle_id": cycle.cycle_id,
                        "tenant_id": account["tenant_id"],
                        "available_quota_units": account[
                            "available_quota_units"
                        ],
                        "guarantee_min_units": account["guarantee_min_units"],
                        "event_seq": account["last_event_seq"],
                    }

            total_base = sum(row["base_quota_units"] for row in rows)
            total_borrowed = sum(
                row["borrowed_in_outstanding_units"] for row in rows
            )
            total_lent = sum(
                row["lend_out_outstanding_units"] for row in rows
            )
            total_used = sum(row["admitted_usage_units"] for row in rows)
            total_available = sum(
                row["available_quota_units"] for row in rows
            )
            total_guarantee_held = sum(
                row["guarantee_held_units"] for row in rows
            )
            total_free_after_guarantee = sum(
                row["free_after_guarantee_units"] for row in rows
            )
            total_supply = total_base + total_borrowed - total_lent
            total_delta = total_supply - total_used - total_available
            cycle_reports.append(
                {
                    "cycle_id": cycle.cycle_id,
                    "tenants": rows,
                    "totals": {
                        "base_quota_units": total_base,
                        "borrowed_in_outstanding_units": total_borrowed,
                        "lend_out_outstanding_units": total_lent,
                        "loan_transfer_net_units": total_borrowed - total_lent,
                        "visible_supply_units": total_supply,
                        "admitted_usage_units": total_used,
                        "available_quota_units": total_available,
                        "guarantee_held_units": total_guarantee_held,
                        "free_after_guarantee_units": (
                            total_free_after_guarantee
                        ),
                        "available_decomposition_units": (
                            total_guarantee_held + total_free_after_guarantee
                        ),
                        "available_decomposition_delta_units": (
                            total_available
                            - total_guarantee_held
                            - total_free_after_guarantee
                        ),
                        "used_plus_available_units": (
                            total_used + total_available
                        ),
                        "delta_units": total_delta,
                        "balanced": total_delta == 0
                        and all(row["balanced"] for row in rows),
                    },
                }
            )

        return {
            "equation": (
                "base_quota + borrowed_in_outstanding - "
                "lend_out_outstanding = admitted_usage + available_quota"
            ),
            "guarantee_equation": (
                "available_quota = guarantee_held + "
                "free_after_guarantee"
            ),
            "scope": (
                "admitted usage only; suppressed telemetry does not occupy "
                "shared quota capacity"
            ),
            "cycles": cycle_reports,
            "balanced": all(
                report["totals"]["balanced"] for report in cycle_reports
            ),
            "first_unbalanced_tenant": first_unbalanced,
            "all_guarantee_floors_ok": first_guarantee_violation is None,
            "first_guarantee_violation": first_guarantee_violation,
        }
