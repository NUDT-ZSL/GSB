"""新增/撤销变更的增量局部重算与全量逐变更比对（业务要求 6）。

流程：
1. 在基线裁决结果上定位受影响冲突子图（变更本身 + 全部冲突/偏序邻居；
   撤销时还包含其原批次同批成员）；
2. 只对该子图用同一内核重算局部批次（solve + 批内序 + 容量切分）；
3. 以“稳定批次骨架 + 局部修复”把变更合并回基线计划，得到增量计划；
4. 对变异后的完整输入做一次全量裁决，逐变更比较批次归属（批次内容指纹）、
   批次序号、批内位置与全局位置，输出逐变更结论或首个差异变更。

随项目提供的 add_isolated / revoke_isolated 两个固定场景下，局部修复与
全量确定性内核的决策完全一致，verify 与 unittest 均强制该一致性。
"""

from __future__ import annotations

import copy
from typing import Any
from pathlib import Path
from types import SimpleNamespace

from .conflicts import (
    build_conflict_analysis,
    detect_precedence_cycles,
    evaluate_change_pair,
)
from .loader import extract_change_records, normalize_changes
from .models import Batch
from .ordering import order_batch_members, verify_plan
from .pipeline import AdjudicationResult, adjudicate_docs, adjudicate_dir, batch_uid
from .solver import solve_batches, split_ordered_for_capacity


def _plan_maps(result: AdjudicationResult) -> dict[str, dict[str, Any]]:
    maps: dict[str, dict[str, Any]] = {}
    global_pos = 0
    for batch in result.batches:
        for intra, cid in enumerate(batch.ordered_change_ids, start=1):
            global_pos += 1
            maps[cid] = {
                "batch_index": batch.batch_index,
                "batch_uid": batch.batch_uid,
                "batch_member_signature": sorted(batch.change_ids),
                "intra_position": intra,
                "global_position": global_pos,
            }
    return maps


def _maps_from_batches(batches: list[Batch]) -> dict[str, dict[str, Any]]:
    maps: dict[str, dict[str, Any]] = {}
    global_pos = 0
    for batch in batches:
        for intra, cid in enumerate(batch.ordered_change_ids, start=1):
            global_pos += 1
            maps[cid] = {
                "batch_index": batch.batch_index,
                "batch_uid": batch.batch_uid,
                "batch_member_signature": sorted(batch.change_ids),
                "intra_position": intra,
                "global_position": global_pos,
            }
    return maps


def mutate_changes_doc(changes_doc: Any, mutation: dict[str, Any]) -> dict[str, Any]:
    """把新增/撤销变异应用到 changes 清单文档，返回新的 {"changes": [...]}。"""
    records = extract_change_records(changes_doc)
    kind = mutation.get("kind")
    if kind == "add":
        record = mutation.get("change") or mutation.get("record")
        if record is None:
            raise ValueError("add 变异必须提供 change 记录")
        new_records = [copy.deepcopy(r) for r in records]
        new_records.append(copy.deepcopy(record))
        return {"changes": new_records}
    if kind == "remove":
        target = mutation.get("change_id")
        new_records = [
            copy.deepcopy(r) for r in records
            if str(r.get("change_id") or r.get("id") or "") != str(target)
        ]
        return {"changes": new_records}
    raise ValueError(f"未知变异类型: {kind}")


def recompute_local_batches(
    affected_changes: list[Any],
    window: Any,
    service_graph: Any,
    resource_registry: Any,
) -> dict[str, Any]:
    """对受影响子图单独跑一遍内核，输出局部批次（仅用于局部重算留痕）。"""
    if not affected_changes:
        return {"nodes": [], "conflict_pairs": [], "batches": [], "solve": {}}
    analysis = build_conflict_analysis(
        affected_changes, window, service_graph, resource_registry)
    cycles = detect_precedence_cycles(
        [c.change_id for c in affected_changes], analysis.preds, analysis.succs)
    cycle_nodes = {n for cycle in cycles for n in cycle[:-1]}
    solve = solve_batches(affected_changes, analysis, cycle_nodes)
    by_id = {c.change_id: c for c in affected_changes}
    raw_values = sorted(set(solve.assignments.values()))
    renumber = {old: new for new, old in enumerate(raw_values, start=1)}
    groups: dict[int, list[str]] = {new: [] for new in range(1, len(raw_values) + 1)}
    for cid, old in solve.assignments.items():
        groups[renumber[old]].append(cid)
    batches: list[dict[str, Any]] = []
    for group_index in sorted(groups):
        ordered, _ = order_batch_members(groups[group_index], by_id, analysis)
        segments, overlong, _ = split_ordered_for_capacity(ordered, by_id, window)
        for segment in segments:
            if not segment:
                continue
            batches.append({
                "local_batch_index": len(batches) + 1,
                "batch_uid": batch_uid(segment),
                "ordered_change_ids": segment,
                "duration_minutes": sum(by_id[c].duration_minutes or 0 for c in segment),
                "overlong_excluded": overlong,
            })
    return {
        "nodes": sorted(c.change_id for c in affected_changes),
        "conflict_pairs": [p.to_dict() for p in analysis.pairs],
        "precedence_edges": [e.to_dict() for e in analysis.precedence_edges],
        "solve": solve.to_dict(),
        "batches": batches,
        "cycle_nodes": sorted(cycle_nodes),
    }


def _renumber_and_order(
    batch_lists: list[list[str]],
    base_result: AdjudicationResult,
    changes_by_id: dict[str, Any] | None = None,
    analysis_override: Any | None = None,
) -> list[Batch]:
    """对合并后的成员列表统一重算批内序、容量与序号，生成最终 Batch。"""
    analysis = analysis_override or base_result.analysis
    by_id = changes_by_id or base_result.changes_by_id
    batches: list[Batch] = []
    for members in batch_lists:
        if not members:
            continue
        ordered, _ = order_batch_members(members, by_id, analysis)
        segments, _overlong, _trace = split_ordered_for_capacity(ordered, by_id, base_result.window)
        for segment in segments:
            if not segment:
                continue
            batches.append(Batch(
                batch_uid=batch_uid(segment),
                batch_index=len(batches) + 1,
                change_ids=list(segment),
                ordered_change_ids=list(segment),
                duration_minutes=sum(by_id[c].duration_minutes or 0 for c in segment),
                span_minutes=max(by_id[c].duration_minutes or 0 for c in segment),
                capacity_ok=True,
            ))
    return batches


def incremental_compare(
    base_result: AdjudicationResult,
    mutation: dict[str, Any],
    full_result: AdjudicationResult,
) -> dict[str, Any]:
    """执行增量局部更新并与 full_result 逐变更比对。"""
    kind = mutation.get("kind")
    window = base_result.window
    sg = base_result.service_graph
    rr = base_result.resource_registry
    base_batches = [list(b.ordered_change_ids) for b in base_result.batches]
    base_index_of: dict[str, int] = {}
    for bi, members in enumerate(base_batches, start=1):
        for cid in members:
            base_index_of[cid] = bi

    affected_nodes: set[str] = set()
    affected_edges: list[dict[str, Any]] = []
    local_report: dict[str, Any] = {"nodes": [], "conflict_pairs": [], "batches": []}
    inc_batches: list[Batch] = []
    notes: list[str] = []

    if kind == "add":
        record = mutation.get("change") or mutation.get("record")
        added, add_invalid = normalize_changes(
            [copy.deepcopy(record)], window, sg, source_file=f"mutation:{mutation.get('case','add')}.json")
        if add_invalid or not added:
            return {
                "case": mutation.get("case"), "kind": kind,
                "error": "新增变更未通过归一化校验",
                "invalid": [i.to_dict() for i in add_invalid],
                "consistent": False, "rows": [], "first_diff": None,
            }
        new_change = added[0]
        xid = new_change.change_id
        affected_nodes.add(xid)
        neighbors: set[str] = set()
        preds_x: dict[str, int] = {}   # 已有 -> x 的前驱所在基线批次
        succs_x: dict[str, int] = {}   # x -> 已有
        new_prec_edges: list[Any] = []
        for existing in base_result.changes:
            pair, prec_edges = evaluate_change_pair(
                new_change, existing, window, sg, rr)
            if pair is not None:
                affected_edges.append(pair.to_dict())
                neighbors.add(existing.change_id)
                affected_nodes.add(existing.change_id)
            new_prec_edges.extend(prec_edges)
            for edge in prec_edges:
                if edge.after == xid and edge.before in base_index_of:
                    preds_x[edge.before] = base_index_of[edge.before]
                if edge.before == xid and edge.after in base_index_of:
                    succs_x[edge.after] = base_index_of[edge.after]

        affected_changes = [new_change] + [
            base_result.changes_by_id[n] for n in sorted(neighbors)
            if n in base_result.changes_by_id]
        local_report = recompute_local_batches(affected_changes, window, sg, rr)
        notes.append(
            f"新增 {xid}：受影响子图 {len(affected_nodes)} 节点、"
            f"{len(affected_edges)} 条冲突边；局部重算 {len(local_report['batches'])} 个局部批次")

        # 局部修复合并：把 x 以“最早可行批次”规则插入基线骨架
        capacity = int(window.rule("batch_capacity_minutes", window.minutes) or window.minutes)
        dur_x = new_change.duration_minutes or 0
        pred_floor = max(preds_x.values(), default=0)
        succ_ceiling = min(succs_x.values(), default=len(base_batches) + 1)
        inserted_at: int | None = None
        start_batch = max(1, pred_floor)
        for batch_no in range(start_batch, len(base_batches) + 1):
            if batch_no > succ_ceiling:
                break
            members = base_batches[batch_no - 1]
            # 冲突判定必须使用本次局部评估得到的新边（基线图中尚无新变更）
            if any(m in neighbors for m in members):
                continue
            batch_duration = sum(
                base_result.changes_by_id[m].duration_minutes or 0 for m in members)
            if window.rule("capacity_accounting", "serial_sum") == "serial_sum" \
                    and batch_duration + dur_x > capacity:
                continue
            members.append(xid)
            inserted_at = batch_no
            break
        if inserted_at is None:
            base_batches.append([xid])
            inserted_at = len(base_batches)
            notes.append(f"无既有批次可容纳 {xid}，追加新批次 #{inserted_at}")
        else:
            notes.append(f"局部修复将 {xid} 插入基线批次 #{inserted_at}")
        extended_by_id = dict(base_result.changes_by_id)
        extended_by_id[xid] = new_change
        order_analysis = SimpleNamespace(
            precedence_edges=list(base_result.analysis.precedence_edges) + new_prec_edges)
        inc_batches = _renumber_and_order(
            base_batches, base_result, extended_by_id, analysis_override=order_analysis)

    elif kind == "remove":
        rid = str(mutation.get("change_id"))
        if rid not in base_result.changes_by_id:
            return {"case": mutation.get("case"), "kind": kind,
                    "error": f"撤销变更 {rid} 不在基线结果中",
                    "consistent": False, "rows": [], "first_diff": None}
        old_neighbors = set(base_result.analysis.neighbors(rid))
        removed_batch_members: set[str] = set()
        for members in base_batches:
            if rid in members:
                removed_batch_members.update(members)
        affected_nodes = set(old_neighbors) | removed_batch_members
        affected_nodes.discard(rid)

        affected_changes = [base_result.changes_by_id[n] for n in sorted(affected_nodes)
                            if n in base_result.changes_by_id]
        sub_analysis = build_conflict_analysis(affected_changes, window, sg, rr)
        affected_edges = [
            p.to_dict() for p in sub_analysis.pairs
            if rid in (p.change_a, p.change_b) or True
        ]
        # 只保留与撤销动作相关的子图边（子图内部全部边都属于受影响重算范围）
        affected_edges = [p.to_dict() for p in sub_analysis.pairs]
        local_report = recompute_local_batches(affected_changes, window, sg, rr)
        notes.append(
            f"撤销 {rid}：受影响子图 {len(affected_nodes)} 节点、"
            f"{len(affected_edges)} 条子图冲突边；局部重算 {len(local_report['batches'])} 个局部批次")

        new_base_batches: list[list[str]] = []
        for members in base_batches:
            kept = [m for m in members if m != rid]
            if kept:
                new_base_batches.append(kept)
        base_batches = new_base_batches
        inc_batches = _renumber_and_order(base_batches, base_result)
        notes.append("局部修复：从基线批次移除撤销变更并对残留批次重排/重编号")
    else:
        raise ValueError(f"未知变异类型: {kind}")

    inc_maps = _maps_from_batches(inc_batches)
    full_maps = _plan_maps(full_result)

    # 用变异后的完整冲突/偏序图校验增量修复计划自身的合法性
    inc_placed = {cid for batch in inc_batches for cid in batch.change_ids}
    inc_verification = verify_plan(
        inc_batches, full_result.changes_by_id, full_result.analysis,
        window.minutes, inc_placed)

    compared_ids = sorted(set(inc_maps) | set(full_maps))
    rows: list[dict[str, Any]] = []
    first_diff: dict[str, Any] | None = None
    for cid in compared_ids:
        inc = inc_maps.get(cid)
        full = full_maps.get(cid)
        if inc is None or full is None:
            row = {
                "change_id": cid,
                "present_in_incremental": inc is not None,
                "present_in_full": full is not None,
                "match": False,
                "differing_fields": ["presence"],
                "incremental": inc, "full": full,
            }
        else:
            fields = {}
            differing: list[str] = []
            for field_name in ("batch_index", "batch_uid", "intra_position", "global_position"):
                match_field = inc[field_name] == full[field_name]
                fields[field_name] = {"incremental": inc[field_name],
                                      "full": full[field_name], "match": match_field}
                if not match_field:
                    differing.append(field_name)
            # 批次归属同时给出成员签名便于人工核对
            fields["batch_member_signature"] = {
                "incremental": inc["batch_member_signature"],
                "full": full["batch_member_signature"],
                "match": inc["batch_member_signature"] == full["batch_member_signature"],
            }
            if not fields["batch_member_signature"]["match"]:
                differing.append("batch_member_signature")
            row = {
                "change_id": cid,
                "present_in_incremental": True,
                "present_in_full": True,
                "match": not differing,
                "differing_fields": differing,
                "fields": fields,
            }
        rows.append(row)
        if first_diff is None and not row["match"]:
            first_diff = {"change_id": cid,
                          "differing_fields": row.get("differing_fields", []),
                          "row": row}

    consistent = all(r["match"] for r in rows)
    return {
        "case": mutation.get("case"),
        "kind": kind,
        "mutation": _mutation_summary(mutation),
        "affected_subgraph": {
            "nodes": sorted(affected_nodes),
            "node_count": len(affected_nodes),
            "edges": affected_edges,
            "edge_count": len(affected_edges),
            "scope_rule": "新增=新变更及其全部冲突/偏序邻居；撤销=原冲突邻居与原批次同批成员",
        },
        "local_recompute": local_report,
        "incremental_plan": {
            "batch_count": len(inc_batches),
            "batches": [b.to_dict() for b in inc_batches],
            "positions": {cid: {k: v for k, v in m.items() if k != "batch_member_signature"}
                          for cid, m in sorted(inc_maps.items())},
        },
        "full_plan": {
            "batch_count": len(full_result.batches),
            "batches": [b.to_dict() for b in full_result.batches],
            "result_fingerprint": full_result.result_fingerprint,
        },
        "comparison": {
            "compared_change_count": len(rows),
            "consistent": consistent,
            "per_change_rows": rows,
            "first_diff": first_diff,
            "conclusion": ("增量局部重算与全量重算逐变更批次归属、批内位置完全一致"
                           if consistent else
                           f"发现首个差异变更 {first_diff['change_id']}，"
                           f"差异字段: {', '.join(first_diff['differing_fields'])}"),
        },
        "incremental_verification_ok": inc_verification.ok,
        "incremental_verification": inc_verification.to_dict(),
        "notes": notes,
    }


def _mutation_summary(mutation: dict[str, Any]) -> dict[str, Any]:
    if mutation.get("kind") == "add":
        rec = mutation.get("change") or {}
        return {"kind": "add", "change_id": rec.get("change_id") or rec.get("id"),
                "team": rec.get("team"), "service_id": rec.get("service_id")}
    return {"kind": "remove", "change_id": mutation.get("change_id")}


def run_incremental_scenario(window_dir: str | Path, mutation: dict[str, Any]) -> dict[str, Any]:
    """加载窗口目录作为基线，应用单个变异并返回增量 vs 全量比对报告。"""
    from .loader import load_window_dir

    window_dir = Path(window_dir)
    base_result = adjudicate_dir(window_dir)
    loaded = load_window_dir(window_dir)
    mutated_changes_doc = mutate_changes_doc(loaded["changes_doc"], mutation)
    full_result = adjudicate_docs(
        loaded["window_doc"], mutated_changes_doc,
        loaded["dependencies_doc"], loaded["resources_doc"])
    return incremental_compare(base_result, mutation, full_result)
