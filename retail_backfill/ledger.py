"""Deterministic source-read budget ledger.

A batch freeze is an outstanding reservation.  After the batch's source reads
have been attempted, the reservation is released and the same amount is settled
as consumed read budget.  Thus each executed batch has paired FREEZE and
RELEASE entries, while ``consumed + frozen`` never exceeds the current cap.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import E_BUDGET_OVER_LIMIT, E_STATE_INCONSISTENT, BusinessError

KIND_FREEZE = "FREEZE"
KIND_RELEASE = "RELEASE"
KIND_SETTLE = "SETTLE"
KIND_BUDGET_APPEND = "BUDGET_APPEND"


@dataclass
class LedgerEntry:
    kind: str
    amount: int
    frozen_after: int
    consumed_after: int
    cap_after: int
    batch_id: str | None = None
    logical_time: float = 0.0
    reason: str = ""
    id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "batch_id": self.batch_id,
            "amount": self.amount,
            "frozen_after": self.frozen_after,
            "consumed_after": self.consumed_after,
            "budget_cap_after": self.cap_after,
            "logical_time": self.logical_time,
            "reason": self.reason,
        }


@dataclass
class BudgetLedger:
    cap: int
    frozen: int = 0
    consumed: int = 0
    entries: list[LedgerEntry] = field(default_factory=list)

    @property
    def available(self) -> int:
        return self.cap - self.consumed - self.frozen

    def _append(
        self,
        kind: str,
        amount: int,
        *,
        batch_id: str | None,
        logical_time: float,
        reason: str,
    ) -> LedgerEntry:
        if amount < 0:
            raise BusinessError(E_STATE_INCONSISTENT, "账目金额不得为负", details={"kind": kind, "amount": amount})
        entry = LedgerEntry(
            kind=kind,
            amount=amount,
            frozen_after=self.frozen,
            consumed_after=self.consumed,
            cap_after=self.cap,
            batch_id=batch_id,
            logical_time=logical_time,
            reason=reason,
        )
        self.entries.append(entry)
        return entry

    def freeze(self, batch_id: str, amount: int, logical_time: float, reason: str = "batch_freeze") -> LedgerEntry:
        if amount <= 0:
            raise BusinessError(E_STATE_INCONSISTENT, f"批次 {batch_id} 冻结额度必须为正", details={"amount": amount})
        if self.consumed + self.frozen + amount > self.cap:
            raise BusinessError(
                E_BUDGET_OVER_LIMIT,
                f"批次 {batch_id} 冻结后超过源站读取预算上限",
                details={
                    "batch_id": batch_id,
                    "requested_freeze": amount,
                    "cap": self.cap,
                    "consumed": self.consumed,
                    "frozen": self.frozen,
                    "available": self.available,
                    "would_be_used": self.consumed + self.frozen + amount,
                },
            )
        self.frozen += amount
        return self._append(KIND_FREEZE, amount, batch_id=batch_id, logical_time=logical_time, reason=reason)

    def complete_freeze(self, batch_id: str, amount: int, logical_time: float, reason: str = "batch_source_read_settled") -> tuple[LedgerEntry, LedgerEntry]:
        if amount > self.frozen:
            raise BusinessError(
                E_STATE_INCONSISTENT,
                f"批次 {batch_id} 释放/结算额度超过未结冻结",
                details={"batch_id": batch_id, "amount": amount, "frozen": self.frozen},
            )
        self.frozen -= amount
        release = self._append(
            KIND_RELEASE,
            amount,
            batch_id=batch_id,
            logical_time=logical_time,
            reason="release_frozen_reservation_after_batch_commit",
        )
        self.consumed += amount
        settle = self._append(KIND_SETTLE, amount, batch_id=batch_id, logical_time=logical_time, reason=reason)
        return release, settle

    def append_budget(self, amount: int, logical_time: float, reason: str = "budget_append_event") -> LedgerEntry:
        if amount < 0:
            raise BusinessError(E_BUDGET_OVER_LIMIT, "预算追加量不得为负", details={"amount": amount})
        self.cap += amount
        return self._append(KIND_BUDGET_APPEND, amount, batch_id=None, logical_time=logical_time, reason=reason)

    def totals(self) -> dict[str, int]:
        return {
            "budget_cap": self.cap,
            "frozen_balance": self.frozen,
            "consumed_total": self.consumed,
            "available": self.available,
            "gross_frozen": sum(entry.amount for entry in self.entries if entry.kind == KIND_FREEZE),
            "released_total": sum(entry.amount for entry in self.entries if entry.kind == KIND_RELEASE),
            "settled_total": sum(entry.amount for entry in self.entries if entry.kind == KIND_SETTLE),
            "budget_appended_total": sum(entry.amount for entry in self.entries if entry.kind == KIND_BUDGET_APPEND),
            "peak_frozen_balance": max(
                (entry.frozen_after for entry in self.entries if entry.kind in {KIND_FREEZE, KIND_RELEASE}),
                default=0,
            ),
        }

    def validate_invariants(self) -> None:
        frozen = 0
        consumed = 0
        for entry in self.entries:
            if entry.kind == KIND_FREEZE:
                frozen += entry.amount
            elif entry.kind == KIND_RELEASE:
                frozen -= entry.amount
            elif entry.kind == KIND_SETTLE:
                consumed += entry.amount
            elif entry.kind == KIND_BUDGET_APPEND:
                pass
            if frozen < 0 or consumed < 0:
                raise BusinessError(E_STATE_INCONSISTENT, "账目余额为负", details={"entry": entry.to_dict()})
            if frozen > entry.cap_after:
                raise BusinessError(
                    E_BUDGET_OVER_LIMIT,
                    "账目中存在时刻的累计冻结量高于预算上限",
                    details={"entry": entry.to_dict(), "recomputed_frozen": frozen, "cap": entry.cap_after},
                )
            if consumed + frozen > entry.cap_after:
                raise BusinessError(
                    E_BUDGET_OVER_LIMIT,
                    "已消耗与冻结之和超过预算上限",
                    details={"entry": entry.to_dict(), "consumed": consumed, "frozen": frozen, "cap": entry.cap_after},
                )
        if frozen != self.frozen or consumed != self.consumed:
            raise BusinessError(E_STATE_INCONSISTENT, "账本重放结果与当前余额不一致")
        if self.entries and self.entries[-1].cap_after != self.cap:
            raise BusinessError(
                E_STATE_INCONSISTENT,
                "账本当前预算上限与最后一条账目不一致",
                details={"current_cap": self.cap, "last_cap_after": self.entries[-1].cap_after},
            )

    @classmethod
    def from_rows(cls, initial_cap: int, rows: list[dict[str, Any]]) -> "BudgetLedger":
        ledger = cls(cap=initial_cap)
        for row in rows:
            kind = row["kind"]
            amount = int(row["amount"])
            entry = LedgerEntry(
                id=row.get("id"),
                kind=kind,
                amount=amount,
                frozen_after=int(row["frozen_after"]),
                consumed_after=int(row["consumed_after"]),
                cap_after=int(row["cap_after"]),
                batch_id=row.get("batch_id"),
                logical_time=float(row.get("logical_time", 0.0)),
                reason=row.get("reason", ""),
            )
            ledger.entries.append(entry)
            if kind == KIND_FREEZE:
                ledger.frozen += amount
            elif kind == KIND_RELEASE:
                ledger.frozen -= amount
            elif kind == KIND_SETTLE:
                ledger.consumed += amount
            elif kind == KIND_BUDGET_APPEND:
                ledger.cap += amount
        ledger.validate_invariants()
        return ledger
