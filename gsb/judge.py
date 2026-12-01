"""按归一时刻与偏序一致性判定冲突，并为每条冲突组装可回溯证据链。

三类判定：
- ``TIME_INVERSION``：边两端归一时刻仍与声明先后相反（含同源生命周期倒挂）；
- ``PARTIAL_ORDER_CONFLICT``：约束图存在环，偏序不可满足（时刻可能并列不矛盾）；
- ``EVIDENCE_GAP``：端点时刻因来源未标定/时刻缺失而无法完成时间核对。
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional

from .io_utils import stable_id


def _anchor_evidence_for_sources(source_ids, bias_records, delta_rows):
    evidence = []
    for sid in sorted(set(source_ids)):
        bias = bias_records.get(sid, {})
        rows = delta_rows.get(sid, []) if delta_rows else []
        evidence.append({
            "source_id": sid,
            "calibration_status": bias.get("status", "UNKNOWN"),
            "offset_ms": bias.get("offset_ms"),
            "estimator": bias.get("estimator"),
            "anchor_count_total": bias.get("anchor_count_total"),
            "anchor_count_used": bias.get("anchor_count_used"),
            "evidence_interval_ms": bias.get("evidence_interval_ms"),
            "rejected_outliers": bias.get("rejected_outliers", []),
            "anchors": [
                {"anchor_id": r["anchor_id"], "shift_id": r.get("shift_id"),
                 "delta_ms": r["delta_ms"], "source_file": r["source_file"],
                 "source_line": r["source_line"]}
                for r in rows
            ],
        })
    return evidence


def _milestone_time_evidence(milestone: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "milestone": milestone["mid"],
        "object": milestone["object_key"],
        "phase": milestone["phase"],
        "rep_ms": milestone.get("rep_ms"),
        "rep_policy": milestone.get("rep_policy"),
        "rep_event_uid": milestone.get("rep_event_uid"),
        "source_ids": milestone.get("source_ids", []),
        "members": [
            {"event_uid": m["event_uid"], "record_id": m["record_id"],
             "source_id": m["source_id"], "raw_ms": m["raw_ms"],
             "offset_applied_ms": m["offset_applied_ms"],
             "normalized_ms": m["normalized_ms"],
             "source_file": m["source_file"], "line": m["line"],
             "code": m["code"], "code_via_alias": m["code_via_alias"]}
            for m in milestone.get("members", [])
        ],
    }


def _edge_brief(edge: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "edge_id": edge["edge_id"],
        "kind": edge["kind"],
        "constraint_id": edge["constraint_id"],
        "desc": edge["desc"],
        "flight_no": edge["flight_no"],
        "from_milestone": edge["from_mid"],
        "to_milestone": edge["to_mid"],
        "from_object": edge["from_object"], "from_phase": edge["from_phase"],
        "to_object": edge["to_object"], "to_phase": edge["to_phase"],
        "declaration_source": edge["source"],
        "from_rep_ms": edge.get("from_rep_ms"),
        "to_rep_ms": edge.get("to_rep_ms"),
    }


def judge_graph(graph: Dict[str, Any], bias_records: Dict[str, Dict[str, Any]],
                delta_rows: Optional[Dict[str, List[Dict[str, Any]]]] = None
                ) -> Dict[str, Any]:
    milestones_by_mid = {m["mid"]: m for m in graph["milestones"]}
    conflicts: List[Dict[str, Any]] = []
    edge_evaluations: List[Dict[str, Any]] = []

    for edge in sorted(graph["edges"], key=lambda e: e["edge_id"]):
        fm = milestones_by_mid[edge["from_mid"]]
        tm = milestones_by_mid[edge["to_mid"]]
        t_from = edge.get("from_rep_ms")
        t_to = edge.get("to_rep_ms")
        missing_sources = sorted({
            m["source_id"] for milestone in (fm, tm) for m in milestone["members"]
            if m.get("normalized_ms") is None and m.get("source_id")
        })
        eval_row = {
            "edge_id": edge["edge_id"], "flight_no": edge["flight_no"],
            "constraint_id": edge["constraint_id"], "kind": edge["kind"],
            "from_milestone": edge["from_mid"], "to_milestone": edge["to_mid"],
            "from_rep_ms": t_from, "to_rep_ms": t_to,
        }

        if t_from is None or t_to is None:
            eval_row["time_status"] = "MISSING_TIME"
            conflict = {
                "conflict_id": stable_id("CF", "GAP", edge["edge_id"]),
                "scenario_hint": None,
                "class": "EVIDENCE_GAP",
                "kind": "UNCALIBRATED_OR_MISSING_TIME",
                "disposition": "PENDING_RESOLUTION",
                "flight_no": edge["flight_no"],
                "title": f"证据缺口：{edge['constraint_id']} {edge['from_object']}.{edge['from_phase']}"
                         f" -> {edge['to_object']}.{edge['to_phase']} 无法完成时间核对",
                "involved_sources": sorted(set(fm.get("source_ids", []) + tm.get("source_ids", []))),
                "missing_sources": missing_sources,
                "edge_id": edge["edge_id"],
                "evidence_chain": {
                    "constraint_edges": [_edge_brief(edge)],
                    "normalized_times": [_milestone_time_evidence(fm),
                                         _milestone_time_evidence(tm)],
                    "anchor_evidence": _anchor_evidence_for_sources(
                        set(fm.get("source_ids", []) + tm.get("source_ids", [])),
                        bias_records, delta_rows),
                },
            }
            conflicts.append(conflict)
        elif t_from > t_to:
            eval_row["time_status"] = "INVERTED"
            same_source = bool(
                fm.get("source_ids") and tm.get("source_ids")
                and set(fm["source_ids"]) == set(tm["source_ids"])
                and len(set(fm["source_ids"]) | set(tm["source_ids"])) == 1)
            conflict = {
                "conflict_id": stable_id("CF", "INV", edge["edge_id"]),
                "scenario_hint": None,
                "class": "TIME_INVERSION",
                "kind": "LIFECYCLE" if edge["kind"] == "LIFECYCLE" else "CROSS_EDGE",
                "disposition": "PENDING_RESOLUTION",
                "flight_no": edge["flight_no"],
                "title": f"时刻倒挂：{edge['from_object']}.{edge['from_phase']} "
                         f"归一时刻 {t_from} 晚于 {edge['to_object']}.{edge['to_phase']} "
                         f"{t_to}（反向 {t_from - t_to} ms）",
                "declared_order": {
                    "before": f"{edge['from_object']}.{edge['from_phase']}",
                    "after": f"{edge['to_object']}.{edge['to_phase']}",
                    "constraint_id": edge["constraint_id"],
                },
                "from_time_ms": t_from,
                "to_time_ms": t_to,
                "inversion_gap_ms": int(t_from - t_to),
                "same_source_invariant": same_source,
                "involved_sources": sorted(set(fm.get("source_ids", []) + tm.get("source_ids", []))),
                "edge_id": edge["edge_id"],
                "evidence_chain": {
                    "constraint_edges": [_edge_brief(edge)],
                    "normalized_times": [_milestone_time_evidence(fm),
                                         _milestone_time_evidence(tm)],
                    "anchor_evidence": _anchor_evidence_for_sources(
                        set(fm.get("source_ids", []) + tm.get("source_ids", [])),
                        bias_records, delta_rows),
                },
            }
            conflicts.append(conflict)
        else:
            eval_row["time_status"] = "TIED" if t_from == t_to else "OK"
        edge_evaluations.append(eval_row)

    for cycle in graph.get("cycles", []):
        cycle_edges = [e for e in graph["edges"] if e["edge_id"] in set(cycle["edge_ids"])]
        member_mids = cycle.get("scc_milestone_ids") or cycle["milestone_ids"]
        member_milestones = [milestones_by_mid[m] for m in member_mids if m in milestones_by_mid]
        time_rows = [_milestone_time_evidence(m) for m in member_milestones]
        involved = sorted({s for m in member_milestones for s in m.get("source_ids", [])})
        # 环上各边的时间状态（用于区分“时刻也倒挂”与“时刻不矛盾但图不可满足”）。
        cycle_time_status = []
        for edge in cycle_edges:
            if edge.get("from_rep_ms") is None or edge.get("to_rep_ms") is None:
                status = "MISSING_TIME"
            elif edge["from_rep_ms"] > edge["to_rep_ms"]:
                status = "INVERTED"
            elif edge["from_rep_ms"] == edge["to_rep_ms"]:
                status = "TIED"
            else:
                status = "OK"
            cycle_time_status.append({"edge_id": edge["edge_id"], "time_status": status,
                                      "from_rep_ms": edge.get("from_rep_ms"),
                                      "to_rep_ms": edge.get("to_rep_ms")})
        conflicts.append({
            "conflict_id": stable_id("CF", "CYC", cycle["cycle_id"]),
            "scenario_hint": None,
            "class": "PARTIAL_ORDER_CONFLICT",
            "kind": "CONSTRAINT_CYCLE",
            "disposition": "PENDING_RESOLUTION",
            "flight_no": cycle.get("flight_no"),
            "title": f"偏序冲突：约束图存在环 {cycle['cycle_id']}，"
                     f"涉及 {len(member_mids)} 个里程碑",
            "cycle_id": cycle["cycle_id"],
            "cycle_milestones": cycle["milestone_ids"],
            "scc_milestones": cycle.get("scc_milestone_ids", cycle["milestone_ids"]),
            "cycle_time_status": cycle_time_status,
            "involved_sources": involved,
            "edge_id": None,
            "evidence_chain": {
                "constraint_edges": [_edge_brief(e) for e in cycle_edges],
                "normalized_times": time_rows,
                "anchor_evidence": _anchor_evidence_for_sources(involved, bias_records, delta_rows),
            },
        })

    conflicts.sort(key=lambda c: c["conflict_id"])
    return {"conflicts": conflicts, "edge_evaluations": edge_evaluations}
