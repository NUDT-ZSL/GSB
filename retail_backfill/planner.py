"""Deterministic batch ordering, bandwidth packing and budget splitting."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from . import LAG_LEVELS
from .errors import E_SHARD_EXCEEDS_BANDWIDTH, BusinessError
from .ledger import BudgetLedger
from .model import Policy

LEVEL_RANK = {level: index for index, level in enumerate(reversed(LAG_LEVELS))}


@dataclass
class PlannedBatch:
    batch_seq: int
    batch_id: str
    items: list[dict[str, Any]]
    terminal_ids: list[str]
    logical_start: float
    logical_end: float
    bandwidth_requested_bytes: int
    bandwidth_bytes: int
    budget_split: bool
    rate_limit_bps: int
    terminal_rates_bps: dict[str, int]
    decision: dict[str, Any]


@dataclass
class PlanOutcome:
    batch: PlannedBatch | None = None
    reason: str | None = None
    details: dict[str, Any] = field(default_factory=dict)


def terminal_sort_key(terminal: dict[str, Any]) -> tuple[int, int, int, str]:
    level = str(terminal.get("lag_level", "L0_CLEAR"))
    return (
        -int(terminal["urgency_weight"]),
        -int(terminal.get("lag_count_initial", terminal.get("lag_count", 0))),
        -int(LEVEL_RANK.get(level, 0)),
        str(terminal["terminal_id"]),
    )


def _terminal_metrics(terminal: dict[str, Any], unresolved_items: list[dict[str, Any]]) -> dict[str, Any]:
    items = [item for item in unresolved_items if item["terminal_id"] == terminal["terminal_id"]]
    return {
        "terminal_id": terminal["terminal_id"],
        "urgency_weight": int(terminal["urgency_weight"]),
        "lag_level": terminal.get("lag_level", "L0_CLEAR"),
        "initial_lag_count": int(terminal.get("lag_count_initial", terminal.get("lag_count", len(items)))),
        "current_unresolved_count": len(items),
        "online": bool(terminal.get("online", True)),
        "unresolved_bytes": sum(int(item["bytes"]) for item in items),
    }


def choose_batch(
    policy: Policy,
    ledger: BudgetLedger,
    *,
    batch_seq: int,
    clock: float,
    terminals: list[dict[str, Any]],
    shards: list[dict[str, Any]],
) -> PlanOutcome:
    unresolved = [
        dict(shard)
        for shard in shards
        if int(shard.get("is_lagging", 0)) == 1 and shard.get("status") != "REPAIRED"
    ]
    if not unresolved:
        return PlanOutcome(reason="NO_UNRESOLVED_LAG", details={"unresolved_count": 0})

    terminal_by_id = {str(terminal["terminal_id"]): terminal for terminal in terminals}
    metrics_by_id = {
        terminal_id: _terminal_metrics(terminal, unresolved)
        for terminal_id, terminal in terminal_by_id.items()
    }
    ordered_terminal_ids = [
        str(terminal["terminal_id"])
        for terminal in sorted(terminals, key=terminal_sort_key)
        if metrics_by_id[str(terminal["terminal_id"])]["current_unresolved_count"] > 0
    ]

    candidates_by_terminal: dict[str, list[dict[str, Any]]] = {}
    active_candidates: list[dict[str, Any]] = []
    for terminal_id in ordered_terminal_ids:
        items = sorted(
            [item for item in unresolved if item["terminal_id"] == terminal_id],
            key=lambda item: (int(item["commit_seq"]), str(item["shard_id"])),
        )
        candidates_by_terminal[terminal_id] = items
        if metrics_by_id[terminal_id]["online"]:
            active_candidates.extend(items)

    if not active_candidates:
        return PlanOutcome(
            reason="ALL_LAG_TERMINALS_OFFLINE",
            details={"terminals": list(metrics_by_id.values())},
        )

    bandwidth_cap = int(policy.batch_bandwidth_bytes)
    bandwidth_items: list[dict[str, Any]] = []
    bandwidth_bytes = 0
    for shard in active_candidates:
        size = int(shard["bytes"])
        if size > bandwidth_cap:
            raise BusinessError(
                E_SHARD_EXCEEDS_BANDWIDTH,
                f"分片 {shard['shard_id']} 字节数 {size} 超过单批带宽上限 {bandwidth_cap}，不可静默拆分分片",
                details={"shard_id": shard["shard_id"], "bytes": size, "bandwidth_cap": bandwidth_cap},
            )
        if bandwidth_bytes + size <= bandwidth_cap:
            bandwidth_items.append(shard)
            bandwidth_bytes += size
        else:
            break

    available_budget = ledger.available
    selected: list[dict[str, Any]] = []
    selected_bytes = 0
    budget_split = False
    for shard in bandwidth_items:
        size = int(shard["bytes"])
        if selected_bytes + size <= available_budget:
            selected.append(shard)
            selected_bytes += size
        else:
            budget_split = True
            break

    if not selected:
        smallest = min(int(item["bytes"]) for item in bandwidth_items)
        return PlanOutcome(
            reason="BUDGET_INSUFFICIENT_FOR_NEXT_SHARD",
            details={
                "available_budget": available_budget,
                "smallest_candidate_bytes": smallest,
                "bandwidth_batch_bytes": bandwidth_bytes,
                "next_terminal_id": bandwidth_items[0]["terminal_id"],
                "next_shard_id": bandwidth_items[0]["shard_id"],
            },
        )

    selected_ids = {str(item["shard_id"]) for item in selected}
    selected_index_by_id = {str(item["shard_id"]): index for index, item in enumerate(selected)}
    bandwidth_index_by_id = {str(item["shard_id"]): index for index, item in enumerate(bandwidth_items)}
    selected_terminal_ids = list(dict.fromkeys(str(item["terminal_id"]) for item in selected))

    terminal_bytes: dict[str, int] = {}
    for item in selected:
        terminal_id = str(item["terminal_id"])
        terminal_bytes[terminal_id] = terminal_bytes.get(terminal_id, 0) + int(item["bytes"])

    duration = float(policy.logical_batch_seconds)
    rate_limit_bps = min(
        int(policy.backfill_rate_bytes_per_sec),
        max(1, math.ceil(selected_bytes / duration)),
    )
    terminal_rates_bps: dict[str, int] = {}
    for terminal_id, bytes_size in terminal_bytes.items():
        terminal_rates_bps[terminal_id] = max(1, int(rate_limit_bps * bytes_size / selected_bytes))

    admission_decisions: list[dict[str, Any]] = []
    for terminal_id in ordered_terminal_ids:
        metric = metrics_by_id[terminal_id]
        terminal_items = candidates_by_terminal[terminal_id]
        entered = [item for item in terminal_items if str(item["shard_id"]) in selected_ids]
        entered_ids = [str(item["shard_id"]) for item in entered]
        entered_bytes = sum(int(item["bytes"]) for item in entered)
        decision: dict[str, Any] = {
            "terminal_id": terminal_id,
            "urgency_weight": metric["urgency_weight"],
            "lag_level": metric["lag_level"],
            "initial_lag_count": metric["initial_lag_count"],
            "current_unresolved_count": metric["current_unresolved_count"],
            "online": metric["online"],
            "entered_shard_ids": entered_ids,
            "entered_bytes": entered_bytes,
            "assigned_rate_bps": terminal_rates_bps.get(terminal_id, 0),
        }

        if not metric["online"]:
            decision.update(
                decision="DEFERRED_OFFLINE",
                reason="终端在批次边界状态为离线；事件变更只在下一边界生效，本批不纳入其分片且不冻结额度。",
            )
        elif entered and len(entered) == len(terminal_items):
            decision.update(
                decision="ENTERED_FULL",
                reason=f"该终端全部 {len(entered)} 个未修复分片按序号升序进入本批，合计 {entered_bytes} 字节。",
            )
        elif entered:
            first_remaining = next(item for item in terminal_items if str(item["shard_id"]) not in selected_ids)
            remaining_index_bandwidth = bandwidth_index_by_id.get(str(first_remaining["shard_id"]))
            if budget_split and remaining_index_bandwidth is not None and remaining_index_bandwidth >= len(selected):
                reason = (
                    f"本批已装入该终端 {len(entered)}/{len(terminal_items)} 片；剩余分片受剩余源站预算 "
                    f"{ledger.available} 字节截断，拆到后续批次。"
                )
                state = "PARTIALLY_ENTERED_BUDGET_SPLIT"
            else:
                reason = (
                    f"本批已装入该终端 {len(entered)}/{len(terminal_items)} 片；剩余分片受单批带宽上限 "
                    f"{bandwidth_cap} 字节截断，进入后续批次。"
                )
                state = "PARTIALLY_ENTERED_BANDWIDTH_SPLIT"
            decision.update(decision=state, reason=reason, deferred_shard_ids=[
                str(item["shard_id"]) for item in terminal_items if str(item["shard_id"]) not in selected_ids
            ])
        else:
            first_item = terminal_items[0]
            bandwidth_index = bandwidth_index_by_id.get(str(first_item["shard_id"]))
            if budget_split and bandwidth_index is not None and bandwidth_index >= len(selected):
                state = "DEFERRED_BUDGET"
                reason = f"带宽候选批已形成，但剩余读取预算 {ledger.available} 不足以装入该终端下一分片，推迟并等待拆分/预算事件。"
            elif bandwidth_index is None or bandwidth_index >= len(bandwidth_items):
                state = "DEFERRED_BANDWIDTH"
                reason = f"更高优先级终端已填满单批带宽上限 {bandwidth_cap} 字节；该终端在后续批次按同一顺序进入。"
            else:
                state = "DEFERRED_BUDGET"
                reason = "预算拆分后本批只冻结前缀分片，该终端分片推迟到下一批。"
            decision.update(
                decision=state,
                reason=reason,
                deferred_shard_ids=[str(item["shard_id"]) for item in terminal_items],
                deferred_bytes=metric["unresolved_bytes"],
            )
        admission_decisions.append(decision)

    basis_parts = [
        "排序键=紧迫度权重降序、同权重落后分片数降序、落后等级降序、终端编号升序",
        f"本批带宽上限={bandwidth_cap}字节，候选带宽批={bandwidth_bytes}字节",
        f"规划时预算可用={available_budget}字节",
        "选择顺序=全局优先级前缀；先带宽截断，再预算截断；分片内按提交逻辑序号升序",
    ]
    if budget_split:
        basis_parts.append(
            f"预算拆分：带宽批 {bandwidth_bytes} 字节中仅冻结 {selected_bytes} 字节，"
            f"其余 {bandwidth_bytes - selected_bytes} 字节拆为后续批次"
        )

    decision = {
        "ordering_rule": "urgency_weight DESC, lag_count DESC, lag_level_rank DESC, terminal_id ASC",
        "priority_order_all_unresolved": ordered_terminal_ids,
        "active_priority_order": [terminal_id for terminal_id in ordered_terminal_ids if metrics_by_id[terminal_id]["online"]],
        "selected_terminal_order": selected_terminal_ids,
        "bandwidth_cap_bytes": bandwidth_cap,
        "bandwidth_requested_bytes": bandwidth_bytes,
        "bandwidth_batch_shard_ids": [str(item["shard_id"]) for item in bandwidth_items],
        "budget_available_before_bytes": available_budget,
        "budget_split": budget_split,
        "split_deferred_bytes": bandwidth_bytes - selected_bytes if budget_split else 0,
        "basis": "；".join(basis_parts),
        "admission_decisions": admission_decisions,
    }

    batch = PlannedBatch(
        batch_seq=batch_seq,
        batch_id=f"B-{batch_seq:04d}",
        items=selected,
        terminal_ids=selected_terminal_ids,
        logical_start=clock,
        logical_end=clock + duration,
        bandwidth_requested_bytes=bandwidth_bytes,
        bandwidth_bytes=selected_bytes,
        budget_split=budget_split,
        rate_limit_bps=rate_limit_bps,
        terminal_rates_bps=terminal_rates_bps,
        decision=decision,
    )
    return PlanOutcome(batch=batch, reason=None, details={"selected_count": len(selected)})


class Planner:
    def __init__(self, policy: Policy) -> None:
        self.policy = policy

    def plan_next(self, repository: Any, ledger: BudgetLedger, clock: float) -> PlanOutcome:
        return choose_batch(
            self.policy,
            ledger,
            batch_seq=repository.last_committed_batch_seq() + 1,
            clock=clock,
            terminals=repository.list_terminals(),
            shards=repository.list_shards(),
        )


def build_static_plan(analysis: Any, ledger: BudgetLedger) -> list[PlannedBatch]:
    """Build the baseline batch list from the original sample without events."""
    policy = analysis.bundle.policy
    terminals = [
        {
            "terminal_id": item.terminal.terminal_id,
            "urgency_weight": item.terminal.urgency_weight,
            "lag_level": item.level,
            "lag_count_initial": item.lag_count,
            "online": True,
        }
        for item in analysis.terminals
    ]
    shards = []
    for terminal_analysis in analysis.terminals:
        for item in terminal_analysis.lag_items:
            shards.append(
                {
                    "shard_id": item.shard_id,
                    "terminal_id": terminal_analysis.terminal.terminal_id,
                    "bytes": item.bytes,
                    "commit_seq": item.commit_seq,
                    "is_lagging": 1,
                    "status": "PENDING",
                }
            )
    batches: list[PlannedBatch] = []
    clock = 0.0
    seq = 1
    while True:
        outcome = choose_batch(policy, ledger, batch_seq=seq, clock=clock, terminals=terminals, shards=shards)
        if outcome.batch is None:
            break
        batch = outcome.batch
        batches.append(batch)
        # Static planning treats each planned read as consumed once and releases
        # the reservation immediately for projection purposes.
        ledger.freeze(batch.batch_id, batch.bandwidth_bytes, batch.logical_start, "static_plan_freeze")
        ledger.complete_freeze(batch.batch_id, batch.bandwidth_bytes, batch.logical_end, "static_plan_projected_settle")
        repaired = {item["shard_id"] for item in batch.items}
        for shard in shards:
            if shard["shard_id"] in repaired:
                shard["status"] = "REPAIRED"
        clock = batch.logical_end
        seq += 1
    ledger.validate_invariants()
    return batches


def planned_batch_to_dict(batch: PlannedBatch) -> dict[str, Any]:
    return {
        "batch_seq": batch.batch_seq,
        "batch_id": batch.batch_id,
        "logical_start": batch.logical_start,
        "logical_end": batch.logical_end,
        "terminal_ids": batch.terminal_ids,
        "shard_ids": [str(item["shard_id"]) for item in batch.items],
        "shard_count": len(batch.items),
        "bandwidth_requested_bytes": batch.bandwidth_requested_bytes,
        "bandwidth_bytes": batch.bandwidth_bytes,
        "budget_split": batch.budget_split,
        "rate_limit_bps": batch.rate_limit_bps,
        "terminal_rates_bps": batch.terminal_rates_bps,
        "decision": batch.decision,
    }


def build_bandwidth_plan(analysis: Any) -> list[PlannedBatch]:
    """Build all baseline batches under the per-batch bandwidth cap only."""
    policy = analysis.bundle.policy
    terminals = [
        {
            "terminal_id": item.terminal.terminal_id,
            "urgency_weight": item.terminal.urgency_weight,
            "lag_level": item.level,
            "lag_count_initial": item.lag_count,
            "online": True,
        }
        for item in analysis.terminals
    ]
    shards = []
    for terminal_analysis in analysis.terminals:
        for item in terminal_analysis.lag_items:
            shards.append(
                {
                    "shard_id": item.shard_id,
                    "terminal_id": terminal_analysis.terminal.terminal_id,
                    "bytes": item.bytes,
                    "commit_seq": item.commit_seq,
                    "is_lagging": 1,
                    "status": "PENDING",
                }
            )
    unlimited_ledger = BudgetLedger(cap=10**30)
    batches: list[PlannedBatch] = []
    clock = 0.0
    seq = 1
    while True:
        outcome = choose_batch(
            policy,
            unlimited_ledger,
            batch_seq=seq,
            clock=clock,
            terminals=terminals,
            shards=shards,
        )
        if outcome.batch is None:
            break
        batch = outcome.batch
        batches.append(batch)
        repaired = {item["shard_id"] for item in batch.items}
        for shard in shards:
            if shard["shard_id"] in repaired:
                shard["status"] = "REPAIRED"
        clock = batch.logical_end
        seq += 1
    return batches
