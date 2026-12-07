"""Conflict-cycle rollback adjudication."""

from __future__ import annotations

from typing import Any, Iterable

from .cycles import enumerate_cycles
from .dependencies import build_dependencies
from .model import Schedule, Transaction


def victim_key(transaction: Transaction) -> tuple[int, int, str]:
    """Sort key whose maximum is the least-priority transaction.

    Later timestamps lose first.  For equal timestamps, a lower role level loses.
    The final transaction id component only provides deterministic tie-breaking.
    """

    return (transaction.timestamp, -transaction.role_level, transaction.tx_id)


def cycle_victim(cycle: dict[str, Any], transactions: dict[str, Transaction]) -> Transaction:
    return max((transactions[tx_id] for tx_id in cycle["transactions"]), key=victim_key)


def _victim_evidence(transaction: Transaction, cycle_ids: list[str]) -> dict[str, Any]:
    return {
        "tx_id": transaction.tx_id,
        "timestamp": transaction.timestamp,
        "role": transaction.role,
        "role_level": transaction.role_level,
        "application_id": transaction.application_id,
        "priority_key": list(victim_key(transaction)),
        "rule": "时间戳最晚者回滚；同时间戳下审批角色等级低者回滚。",
        "trigger_cycle_ids": cycle_ids,
    }


def adjudicate(
    schedule: Schedule,
    initial_active_tx_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """Roll back all current-cycle losers in deterministic rounds until acyclic."""

    transactions = schedule.tx_by_id
    active = set(initial_active_tx_ids) if initial_active_tx_ids is not None else set(transactions)
    rounds: list[dict[str, Any]] = []
    rolled_back: list[dict[str, Any]] = []
    round_no = 0

    while True:
        dependency_data = build_dependencies(schedule, active)
        active_transactions = {tx_id: transactions[tx_id] for tx_id in active}
        cycles = enumerate_cycles(active_transactions, dependency_data["edges"])
        if not cycles:
            break
        round_no += 1
        victims_by_tx: dict[str, list[str]] = {}
        victim_order: list[str] = []
        for cycle in cycles:
            victim = cycle_victim(cycle, active_transactions)
            if victim.tx_id not in victims_by_tx:
                victims_by_tx[victim.tx_id] = []
                victim_order.append(victim.tx_id)
            victims_by_tx[victim.tx_id].append(cycle["cycle_id"])

        rollback_records = [
            _victim_evidence(active_transactions[tx_id], victims_by_tx[tx_id])
            for tx_id in victim_order
        ]
        for record in rollback_records:
            record["rollback_round"] = round_no
            record["rollback_sequence"] = len(rolled_back) + 1
            rolled_back.append(record)
        remaining = sorted(
            active - set(victims_by_tx),
            key=lambda tx_id: (transactions[tx_id].timestamp, tx_id),
        )
        rounds.append(
            {
                "round_no": round_no,
                "trigger_cycles": cycles,
                "cycle_paths": [
                    {
                        "cycle_id": cycle["cycle_id"],
                        "transaction_sequence": cycle["transaction_sequence"],
                        "dependency_types": cycle["dependency_types"],
                        "objects": cycle["objects"],
                        "min_timestamp": cycle["min_timestamp"],
                    }
                    for cycle in cycles
                ],
                "rollback_transactions": rollback_records,
                "remaining_active_tx_ids": remaining,
            }
        )
        active = set(remaining)

    final_dependency_data = build_dependencies(schedule, active)
    final_transactions = {tx_id: transactions[tx_id] for tx_id in active}
    final_cycles = enumerate_cycles(final_transactions, final_dependency_data["edges"])
    final_serializable = not final_cycles
    return {
        "initial_cycle_count": len(rounds[0]["trigger_cycles"]) if rounds else 0,
        "round_count": len(rounds),
        "rounds": rounds,
        "rolled_back_transactions": rolled_back,
        "final_active_tx_ids": sorted(active, key=lambda tx_id: (transactions[tx_id].timestamp, tx_id)),
        "final_cycle_count": len(final_cycles),
        "final_cycles": final_cycles,
        "final_serializable": final_serializable,
        "conclusion": (
            "回滚后剩余依赖图无环，调度可串行化。"
            if final_serializable
            else "回滚后仍检测到冲突环，调度不可串行化。"
        ),
    }
