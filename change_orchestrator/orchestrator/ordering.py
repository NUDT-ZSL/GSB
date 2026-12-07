"""批内执行顺序与跨批次次序校验（业务要求 4）。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .conflicts import ConflictAnalysis
from .models import Batch, Change


def order_batch_members(
    member_ids: list[str],
    changes_by_id: dict[str, Change],
    analysis: ConflictAnalysis,
) -> tuple[list[str], list[dict[str, Any]]]:
    """对一个批次内的变更做拓扑排序。

    前驱来源：批内仍然成立的偏序边（显式 order_after；依赖偏序边本身是
    冲突边，已被求解器分到不同批次）。无偏序约束时按
    (计划开始分钟, change_id) 稳定排序，保证固定输入结果可复现。
    """
    member_set = set(member_ids)
    internal_preds: dict[str, set[str]] = {cid: set() for cid in member_ids}
    internal_succs: dict[str, set[str]] = {cid: set() for cid in member_ids}
    edges_used: list[dict[str, Any]] = []
    for edge in analysis.precedence_edges:
        if edge.before in member_set and edge.after in member_set:
            internal_preds[edge.after].add(edge.before)
            internal_succs[edge.before].add(edge.after)
            edges_used.append(edge.to_dict())

    def priority(cid: str) -> tuple[int, str]:
        start = changes_by_id[cid].planned_start_minute
        return (start if start is not None else 10**9, cid)

    indegree = {cid: len(internal_preds[cid]) for cid in member_ids}
    ready = sorted((cid for cid in member_ids if indegree[cid] == 0), key=priority)
    ordered: list[str] = []
    while ready:
        cid = ready.pop(0)
        ordered.append(cid)
        for nxt in sorted(internal_succs[cid], key=priority):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                ready.append(nxt)
                ready.sort(key=priority)

    notes: list[dict[str, Any]] = []
    if len(ordered) < len(member_ids):
        # 批内出现环（正常流程已在环节点剔除，这里是防御性兜底）
        leftovers = [cid for cid in member_ids if cid not in ordered]
        notes.append({"code": "intra_batch_cycle_fallback",
                      "message": f"批内偏序存在环，按稳定优先级兜底排序: {leftovers}",
                      "cycle_nodes": leftovers})
        ordered.extend(sorted(leftovers, key=priority))
    return ordered, [{"internal_precedence_edges": edges_used, "notes": notes}
                     if edges_used or notes else {"internal_precedence_edges": []}]


@dataclass
class OrderVerification:
    ok: bool
    global_positions: dict[str, int]
    batch_positions: dict[str, int]
    checks: list[dict[str, Any]] = field(default_factory=list)
    violations: list[dict[str, Any]] = field(default_factory=list)
    independent_check: list[dict[str, Any]] = field(default_factory=list)
    capacity_check: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "global_positions": dict(sorted(self.global_positions.items(),
                                            key=lambda kv: kv[1])),
            "batch_positions": dict(sorted(self.batch_positions.items())),
            "precedence_checks": self.checks,
            "violations": self.violations,
            "independence_check": self.independent_check,
            "capacity_check": self.capacity_check,
        }


def verify_plan(
    batches: list[Batch],
    changes_by_id: dict[str, Change],
    analysis: ConflictAnalysis,
    window_minutes: int,
    placed_ids: set[str],
) -> OrderVerification:
    """校验：批内前驱先行、批次间次序、批内无冲突、批次容量。"""
    global_positions: dict[str, int] = {}
    batch_positions: dict[str, int] = {}
    checks: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    independence: list[dict[str, Any]] = []
    capacity: list[dict[str, Any]] = []

    cursor = 0
    for batch in batches:
        for intra_pos, cid in enumerate(batch.ordered_change_ids, start=1):
            cursor += 1
            global_positions[cid] = cursor
            batch_positions[cid] = batch.batch_index
            if intra_pos != batch.ordered_change_ids.index(cid) + 1:
                violations.append({
                    "code": "intra_position_mismatch", "change_id": cid,
                    "batch_index": batch.batch_index})

    # 1) 偏序全量校验：batch 序号单调 + 全局序列前驱严格在前
    for edge in analysis.precedence_edges:
        if edge.before not in placed_ids or edge.after not in placed_ids:
            continue
        b_before = batch_positions.get(edge.before)
        b_after = batch_positions.get(edge.after)
        g_before = global_positions.get(edge.before)
        g_after = global_positions.get(edge.after)
        batch_ok = b_before is not None and b_after is not None and b_before <= b_after
        global_ok = g_before is not None and g_after is not None and g_before < g_after
        entry = {
            "before": edge.before, "after": edge.after, "kind": edge.kind,
            "batch_before": b_before, "batch_after": b_after,
            "global_position_before": g_before, "global_position_after": g_after,
            "batch_order_ok": batch_ok, "intra_global_order_ok": global_ok,
            "ok": batch_ok and global_ok,
        }
        checks.append(entry)
        if not entry["ok"]:
            violations.append({"code": "precedence_violation", **entry})

    # 2) 批次独立性校验（同批不得存在冲突边）
    for batch in batches:
        members = set(batch.change_ids)
        bad_pairs: list[dict[str, str]] = []
        ids = sorted(members)
        for i in range(len(ids)):
            for j in range(i + 1, len(ids)):
                pair = analysis.pair_between(ids[i], ids[j])
                if pair is not None:
                    bad_pairs.append({
                        "change_a": ids[i], "change_b": ids[j],
                        "primary_type": pair.primary_type,
                        "conflict_types": pair.conflict_types})
        independence.append({
            "batch_index": batch.batch_index, "batch_uid": batch.batch_uid,
            "member_count": len(members), "ok": not bad_pairs,
            "conflict_pairs_inside": bad_pairs})
        if bad_pairs:
            violations.append({"code": "conflict_inside_batch",
                               "batch_index": batch.batch_index, "pairs": bad_pairs})

    # 3) 窗口长度约束
    for batch in batches:
        cap_ok = batch.duration_minutes <= window_minutes
        capacity.append({
            "batch_index": batch.batch_index,
            "serial_duration_minutes": batch.duration_minutes,
            "parallel_span_minutes": batch.span_minutes,
            "window_minutes": window_minutes,
            "ok": cap_ok,
        })
        if not cap_ok:
            violations.append({
                "code": "batch_exceeds_window", "batch_index": batch.batch_index,
                "duration": batch.duration_minutes, "window_minutes": window_minutes})

    return OrderVerification(
        ok=not violations,
        global_positions=global_positions,
        batch_positions=batch_positions,
        checks=checks,
        violations=violations,
        independent_check=independence,
        capacity_check=capacity,
    )
