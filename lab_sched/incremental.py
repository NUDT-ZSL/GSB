"""容量/配额变更后的闭包推导与增量重算。

交互图（无向）：
    仪器 --具备--> 能力 --被要求--> 任务 --归属--> 预约 --声明--> 配额窗 --适用--> 能力

一次变更的受影响集合 = 变更种子节点在该图上的连通分量（保守闭包）。
增量流程：
1. 在变更时刻 T 之前运行主引擎得到检查点状态（前缀裁决/账本）；
2. 深拷贝状态并恢复到新调度器，仅重放 T 之后的时间线（检查点-后缀重算）；
3. 用“闭包任务取新后缀、非闭包任务继承旧基线”的方式组装增量结果，
   并把前缀账本 + 闭包新后缀账目 + 非闭包旧后缀账目合并；
4. 与全量重算 trace 逐任务逐时刻比对；同时验证闭包完备性
   （非闭包任务新旧生命周期不变）与合并账目的余额一致性；
5. 不一致时由 compare 定位首个差异任务与触发事件序号。
"""

from __future__ import annotations

from collections import deque
from typing import Any

from .compare import BALANCE_FIELDS, compare_traces
from .engine import Scheduler, run_simulation
from .model import Event, UnifiedBundle, capability_name
from .quota import LedgerEntry, replay_balances


# ---------------------------------------------------------------------------
# 闭包图
# ---------------------------------------------------------------------------

def _node_label(node: str, bundle: UnifiedBundle) -> str:
    kind, _, value = node.partition(":")
    if kind == "I":
        inst = bundle.instrument_map().get(value)
        return f"仪器 {value}（{inst.name if inst else ''}）"
    if kind == "C":
        return f"能力 {value}（{capability_name(value)}）"
    if kind == "T":
        return f"任务 {value}"
    if kind == "R":
        resv = bundle.reservation_map().get(value)
        return f"预约 {value}（{resv.owner_name if resv else ''}）"
    if kind == "Q":
        return f"配额声明 {value}"
    return node


def build_interaction_graph(bundle: UnifiedBundle) -> dict[str, set[str]]:
    graph: dict[str, set[str]] = {}

    def add(a: str, b: str) -> None:
        graph.setdefault(a, set()).add(b)
        graph.setdefault(b, set()).add(a)

    for inst in bundle.instruments:
        inode = f"I:{inst.instrument_id}"
        graph.setdefault(inode, set())
        for cap in inst.capabilities:
            add(inode, f"C:{cap}")
    for task in bundle.tasks:
        add(f"T:{task.task_id}", f"C:{task.required_cap}")
        add(f"T:{task.task_id}", f"R:{task.reservation_id}")
    for resv in bundle.reservations:
        graph.setdefault(f"R:{resv.reservation_id}", set())
    for spec in bundle.quota_specs:
        qnode = f"Q:{spec.spec_id}"
        add(f"R:{spec.reservation_id}", qnode)
        for cap in spec.cap_scope:
            add(qnode, f"C:{cap}")
    return graph


def derive_closure(bundle: UnifiedBundle, change_event: Event) -> dict[str, Any]:
    """推导变更事件的受影响任务/仪器/预约/能力集合与最短影响路径。"""
    graph = build_interaction_graph(bundle)
    if change_event.kind == "capacity_change":
        seed = f"I:{change_event.data['instrument_id']}"
        target = {"type": "instrument", "id": change_event.data["instrument_id"]}
    elif change_event.kind == "quota_decl":
        seed = f"R:{change_event.data['reservation_id']}"
        target = {"type": "reservation", "id": change_event.data["reservation_id"],
                  "doc_id": change_event.data.get("doc_id")}
    else:
        raise ValueError(f"不支持的变更事件类型: {change_event.kind}")

    parent: dict[str, str | None] = {seed: None}
    queue: deque[str] = deque([seed])
    while queue:
        node = queue.popleft()
        for neighbor in sorted(graph.get(node, ())):
            if neighbor not in parent:
                parent[neighbor] = node
                queue.append(neighbor)

    visited = set(parent)
    task_ids = sorted(n[2:] for n in visited if n.startswith("T:"))
    instrument_ids = sorted(n[2:] for n in visited if n.startswith("I:"))
    reservation_ids = sorted(n[2:] for n in visited if n.startswith("R:"))
    capability_ids = sorted(n[2:] for n in visited if n.startswith("C:"))
    spec_ids = sorted(n[2:] for n in visited if n.startswith("Q:"))

    def path_to(node: str) -> list[str]:
        chain: list[str] = []
        cur: str | None = node
        while cur is not None:
            chain.append(_node_label(cur, bundle))
            cur = parent.get(cur)
        return list(reversed(chain))

    path_samples = []
    for tid in task_ids[:10]:
        path_samples.append({"task_id": tid, "path": path_to(f"T:{tid}")})

    return {
        "event_seq": change_event.seq,
        "time": change_event.time,
        "kind": change_event.kind,
        "target": target,
        "seed_node": seed,
        "task_ids": task_ids,
        "instrument_ids": instrument_ids,
        "reservation_ids": reservation_ids,
        "capability_ids": capability_ids,
        "spec_ids": spec_ids,
        "task_count": len(task_ids),
        "instrument_count": len(instrument_ids),
        "reservation_count": len(reservation_ids),
        "path_samples": path_samples,
    }


# ---------------------------------------------------------------------------
# trace 过滤与账目合并
# ---------------------------------------------------------------------------

def filter_trace_suffix(trace: dict[str, Any], cutoff: int) -> dict[str, Any]:
    times = [t for t in trace["checkpoint_times"] if t >= cutoff]
    return {
        **trace,
        "checkpoint_times": times,
        "checkpoints": [cp for cp in trace["checkpoints"] if cp["time"] >= cutoff],
        "queue_at": {t: trace["queue_at"].get(t, []) for t in times},
        "records_by_task": {
            tid: [r for r in rows if r["time"] >= cutoff]
            for tid, rows in trace["records_by_task"].items()
            if any(r["time"] >= cutoff for r in rows)
        },
        "balances": {t: trace["balances"].get(t, {}) for t in times},
        "admission_order": [item for item in trace.get("admission_order", [])
                            if item["time"] >= cutoff],
    }


def build_merged_ledger_entries(
    full_result: Any, old_result: Any, cutoff: int, closure: dict[str, Any]
) -> list[LedgerEntry]:
    """前缀取全量；后缀闭包账目取新重算、非闭包账目继承旧基线。"""
    closure_tasks = set(closure["task_ids"])
    closure_resvs = set(closure["reservation_ids"])
    merged: list[LedgerEntry] = []

    for entry in full_result.ledger.entries:
        if entry.time < cutoff:
            merged.append(entry)

    for entry in full_result.ledger.entries:
        if entry.time < cutoff:
            continue
        if entry.task_id in closure_tasks:
            merged.append(entry)
        elif entry.kind == "config" and entry.reservation_id in closure_resvs:
            merged.append(entry)

    for entry in old_result.ledger.entries:
        if entry.time < cutoff:
            continue
        if entry.task_id in closure_tasks:
            continue
        if entry.kind == "config" and entry.reservation_id in closure_resvs:
            continue
        merged.append(entry)
    return merged


def compare_balance_views(
    balances_a: dict[int, dict[str, Any]], balances_b: dict[int, dict[str, Any]],
    times: list[int],
) -> list[dict[str, Any]]:
    mismatches: list[dict[str, Any]] = []
    for t in times:
        ba = balances_a.get(t, {})
        bb = balances_b.get(t, {})
        for key in sorted(set(ba) | set(bb)):
            xa, xb = ba.get(key, {}), bb.get(key, {})
            for field in BALANCE_FIELDS:
                if xa.get(field) != xb.get(field):
                    mismatches.append({
                        "time": t, "account": key, "field": field,
                        "expected_full": xb.get(field), "actual_merged": xa.get(field),
                    })
    return mismatches


def lifecycle_changes(old_result: Any, full_result: Any, task_ids: list[str]) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    fields = ("status", "admit_time", "instrument_id", "wait_min", "end_time")
    for tid in task_ids:
        old_final = old_result.task_final.get(tid, {})
        new_final = full_result.task_final.get(tid, {})
        diffs = {}
        for field in fields:
            if old_final.get(field) != new_final.get(field):
                diffs[field] = {"old": old_final.get(field), "new": new_final.get(field)}
        if diffs:
            changes.append({"task_id": tid, "changes": diffs})
    return changes


# ---------------------------------------------------------------------------
# 单场景增量重算
# ---------------------------------------------------------------------------

def incremental_recompute(
    bundle: UnifiedBundle,
    norm: Any,
    change_event: Event,
    full_result: Any,
) -> dict[str, Any]:
    closure = derive_closure(bundle, change_event)
    t = change_event.time
    seq = change_event.seq

    old_events = [ev for ev in bundle.events if ev.seq != seq]
    old_result = run_simulation(
        bundle, norm=norm, events=old_events, run_id=f"old-{seq}", mode="baseline-old"
    )

    # 检查点 -> 状态快照 -> 新调度器恢复 -> 仅重放后缀
    prefix_sim = Scheduler(bundle, norm=norm, events=bundle.events, run_id=f"prefix-{seq}")
    prefix_sim.run_until(t)
    snapshot = prefix_sim.capture_state()
    inc_sim = Scheduler(bundle, norm=norm, events=bundle.events, run_id=f"incr-{seq}",
                        mode="incremental")
    inc_sim.restore_state(snapshot)
    inc_result = inc_sim.run()

    full_trace = full_result.trace_view()
    inc_trace = inc_result.trace_view()
    suffix_full_trace = filter_trace_suffix(full_trace, t)
    suffix_compare = compare_traces(
        inc_trace, suffix_full_trace, label_a=f"incremental-{seq}", label_b="full-suffix"
    )

    # 闭包完备性：非闭包任务在旧基线 vs 全新全量中的生命周期必须不变
    closure_set = set(closure["task_ids"])
    non_closure = [task.task_id for task in bundle.tasks if task.task_id not in closure_set]
    completeness_changes = lifecycle_changes(old_result, full_result, non_closure)

    # 合并账目 vs 全量账目
    merged_entries = build_merged_ledger_entries(full_result, old_result, t, closure)
    full_times = [cp["time"] for cp in full_result.checkpoints]
    merged_balances = {time: replay_balances(merged_entries, time) for time in full_times}
    ledger_mismatches = compare_balance_views(merged_balances, full_trace["balances"], full_times)

    before_after = lifecycle_changes(old_result, full_result, closure["task_ids"])

    recomputed_record_points = sum(
        1 for rec in full_result.records
        if rec["time"] >= t and rec["task_id"] in closure_set
    )
    inherited_record_points = sum(
        1 for rec in full_result.records
        if rec["time"] >= t and rec["task_id"] not in closure_set
    )

    return {
        "event_seq": seq,
        "time": t,
        "kind": change_event.kind,
        "target": closure["target"],
        "closure": closure,
        "recompute_stats": {
            "closure_task_count": closure["task_count"],
            "non_closure_task_count": len(non_closure),
            "closure_record_points_after_change": recomputed_record_points,
            "inherited_record_points_after_change": inherited_record_points,
        },
        "suffix_equality": {
            "matched": suffix_compare["matched"],
            "compared_points": suffix_compare["compared_points"],
            "mismatch_count": suffix_compare["mismatch_count"],
            "first_diff": suffix_compare["first_diff"],
        },
        "closure_completeness": {
            "matched": not completeness_changes,
            "changed_non_closure_tasks": completeness_changes,
        },
        "merged_ledger": {
            "matched": not ledger_mismatches,
            "mismatch_count": len(ledger_mismatches),
            "mismatches": ledger_mismatches[:20],
            "merged_entry_count": len(merged_entries),
        },
        "before_after": {
            "changed_closure_tasks": before_after,
            "changed_count": len(before_after),
        },
    }


def all_change_events(bundle: UnifiedBundle) -> list[Event]:
    return [ev for ev in bundle.events if ev.kind in ("capacity_change", "quota_decl")]
