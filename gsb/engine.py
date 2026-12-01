"""运行引擎：解析合并 -> 偏差估计（增量复用）-> 归一/建图/判定/重估 -> 持久化。

两种运行方式共用同一套纯函数分析，保证整批重跑与增量追加结果逐项一致：

- 整批：``run --data data`` 读取全部 ``batch_*`` 目录，使用全新状态；
- 增量：先 ``run --batch data/batch_001 --state S``，再
  ``run --batch data/batch_002 --state S``；已标定来源按锚点指纹复用偏差缓存，
  新班次合并后按 record_id 去重，最终输出与整批一致。
"""

from __future__ import annotations
import json
import os
from typing import Any, Dict, List, Optional

from .anchors import anchor_fingerprint, compute_source_deltas, build_anchor_groups, estimate_biases
from .catalog import load_catalog
from .io_utils import ensure_dir, read_json, write_json
from .normalize import before_after_table, write_normalization_outputs
from .parse import (collect_batch_inputs, dedup_anomalies, dedup_decls,
                    dedup_events, parse_batch)
from .resolve import resolve_all

STATE_NAME = "state.json"


def _catalog_dir_for(data: Optional[str], batch: Optional[str]) -> str:
    if data:
        return os.path.abspath(data)
    batch_dir = os.path.abspath(batch or "")
    if os.path.basename(batch_dir).startswith("batch"):
        return os.path.dirname(batch_dir)
    return batch_dir


def _load_state(state_dir: Optional[str]) -> Dict[str, Any]:
    if not state_dir:
        return {}
    path = os.path.join(state_dir, STATE_NAME)
    if os.path.isfile(path):
        return read_json(path)
    return {}


def _save_state(state_dir: Optional[str], state: Dict[str, Any]) -> None:
    if not state_dir:
        return
    ensure_dir(state_dir)
    write_json(os.path.join(state_dir, STATE_NAME), state)


def run_pipeline(*, data: Optional[str] = None, batch: Optional[str] = None,
                 state_dir: Optional[str] = None, out_dir: str = "out",
                 resolve_enabled: bool = True) -> Dict[str, Any]:
    if not data and not batch:
        raise ValueError("必须提供 --data 或 --batch")
    catalog_dir = _catalog_dir_for(data, batch)
    catalog = load_catalog(catalog_dir)

    inputs = collect_batch_inputs(data if data else batch)
    state = _load_state(state_dir)
    state.setdefault("schema", "gsb-state/1")
    state.setdefault("ingested", {})
    state.setdefault("events", [])
    state.setdefault("anomalies", [])
    state.setdefault("decls", [])
    state.setdefault("bias_cache", {})

    new_events: List[Dict[str, Any]] = []
    new_anomalies: List[Dict[str, Any]] = []
    new_decls: List[Dict[str, Any]] = []
    input_manifest: List[Dict[str, Any]] = []

    for batch_input in inputs:
        parsed = parse_batch(batch_input, catalog)
        new_events.extend(parsed["events"])
        new_anomalies.extend(parsed["anomalies"])
        new_decls.extend(parsed["decls"])
        for fname, stats in parsed["file_stats"].items():
            key = f"{batch_input.batch_id}/{fname}"
            state["ingested"][key] = {
                "sha256": stats["sha256"], "lines": stats["lines"],
                "json_records": stats["json_records"], "malformed": stats["malformed"],
            }
            input_manifest.append({"batch_id": batch_input.batch_id, **stats})

    merged_events, duplicate_ids = dedup_events(state["events"] + new_events)
    anomalies = dedup_anomalies(state["anomalies"] + new_anomalies)
    decls = dedup_decls(state["decls"] + new_decls)

    groups = build_anchor_groups(merged_events)
    delta_rows = compute_source_deltas(groups, catalog.get("reference_source", "BASE_DISPATCH"))
    fresh_biases = estimate_biases(merged_events, catalog)

    bias_records: Dict[str, Dict[str, Any]] = {}
    cache = state["bias_cache"]
    reused_sources: List[str] = []
    for sid in sorted(fresh_biases):
        fp = anchor_fingerprint(merged_events, sid)
        cached = cache.get(sid)
        if cached and cached.get("fingerprint") == fp and sid != catalog.get("reference_source"):
            bias_records[sid] = cached["record"]
            reused_sources.append(sid)
        else:
            bias_records[sid] = fresh_biases[sid]
            cache[sid] = {"fingerprint": fp, "record": fresh_biases[sid]}
    if catalog.get("reference_source") in fresh_biases:
        bias_records[catalog["reference_source"]] = fresh_biases[catalog["reference_source"]]

    if resolve_enabled:
        resolution = resolve_all(merged_events, catalog, decls, bias_records, delta_rows)
        final_bias = resolution["bias_records"]
        bundle = resolution["bundle"]
        resolved = resolution["resolved"]
        manual = resolution["manual"]
        reestimate_report = resolution["reestimate_report"]
        original_conflicts = resolution["original_conflicts"]
    else:
        from .pipeline import analyze

        bundle = analyze(merged_events, catalog, decls, bias_records, delta_rows)
        final_bias = bias_records
        resolved, manual, reestimate_report = [], [], []
        original_conflicts = bundle["judgment"]["conflicts"]

    final_events = bundle["events"]
    graph = bundle["graph"]
    source_checks = bundle["source_checks"]

    ensure_dir(out_dir)
    bias_list = [final_bias[sid] for sid in sorted(final_bias)]
    write_json(os.path.join(out_dir, "bias_records.json"),
               {"schema": "gsb-bias/1", "reference_source": catalog["reference_source"],
                "records": bias_list})
    norm_counts = write_normalization_outputs(out_dir, final_events)
    write_json(os.path.join(out_dir, "normalization_table.json"),
               {"schema": "gsb-normalization-table/1", "rows": before_after_table(final_events)})

    category_counts: Dict[str, int] = {}
    for anomaly in anomalies:
        category_counts[anomaly["category"]] = category_counts.get(anomaly["category"], 0) + 1
    write_json(os.path.join(out_dir, "anomalies.json"),
               {"schema": "gsb-anomalies/1", "count": len(anomalies),
                "category_counts": dict(sorted(category_counts.items())),
                "anomalies": anomalies})

    write_json(os.path.join(out_dir, "graph.json"),
               {"schema": "gsb-graph/1", "graph": graph})
    write_json(os.path.join(out_dir, "causal_order.json"), {
        "schema": "gsb-causal/1",
        "rule": "无环时输出里程碑传递闭包全部可比事件对；存在环时仅输出环外诱导子图可比对",
        "count": len(graph["causal_pairs"]),
        "pairs": graph["causal_pairs"],
    })

    disposition_by_id = {item["conflict_id"]: item for item in reestimate_report}
    manual_ids = {item["conflict_id"]: item["manual_id"] for item in manual}
    resolved_by_cid = {item["conflict_id"]: item for item in resolved}
    complete_conflicts = []
    for conflict in sorted(original_conflicts, key=lambda c: c["conflict_id"]):
        report = disposition_by_id.get(conflict["conflict_id"], {})
        disposition = report.get("disposition", "MANUAL_REVIEW")
        entry = dict(conflict)
        entry["final_disposition"] = disposition
        if conflict["conflict_id"] in resolved_by_cid:
            entry["resolution"] = {
                "resolution_id": resolved_by_cid[conflict["conflict_id"]]["resolution_id"],
                "source_id": resolved_by_cid[conflict["conflict_id"]]["source_id"],
                "offset_before_ms": resolved_by_cid[conflict["conflict_id"]]["offset_before_ms"],
                "offset_after_ms": resolved_by_cid[conflict["conflict_id"]]["offset_after_ms"],
            }
        if conflict["conflict_id"] in manual_ids:
            entry["manual_id"] = manual_ids[conflict["conflict_id"]]
        complete_conflicts.append(entry)
    class_counts: Dict[str, int] = {}
    disp_counts: Dict[str, int] = {}
    for entry in complete_conflicts:
        class_counts[entry["class"]] = class_counts.get(entry["class"], 0) + 1
        disp_counts[entry["final_disposition"]] = disp_counts.get(entry["final_disposition"], 0) + 1
    write_json(os.path.join(out_dir, "conflicts.json"), {
        "schema": "gsb-conflicts/1", "count": len(complete_conflicts),
        "class_counts": dict(sorted(class_counts.items())),
        "disposition_counts": dict(sorted(disp_counts.items())),
        "conflicts": complete_conflicts,
    })
    write_json(os.path.join(out_dir, "manual_review.json"), {
        "schema": "gsb-manual/1", "count": len(manual), "items": manual})
    write_json(os.path.join(out_dir, "resolved_conflicts.json"), {
        "schema": "gsb-resolved/1", "count": len(resolved), "items": resolved})
    write_json(os.path.join(out_dir, "reestimate_report.json"), {
        "schema": "gsb-reestimate/1", "items": reestimate_report})
    write_json(os.path.join(out_dir, "source_order_checks.json"), {
        "schema": "gsb-order-check/1", "checks": source_checks,
        "all_order_preserved": all(c["order_preserved"] for c in source_checks)})

    all_order_preserved = all(c["order_preserved"] for c in source_checks)
    output_files = [name for name in os.listdir(out_dir)
                    if os.path.isfile(os.path.join(out_dir, name))]
    norm_dir = os.path.join(out_dir, "normalized_by_source")
    if os.path.isdir(norm_dir):
        output_files.extend(f"normalized_by_source/{name}"
                            for name in sorted(os.listdir(norm_dir)))
    summary = {
        "schema": "gsb-run-summary/1",
        "mode": "incremental" if state_dir and os.path.isfile(
            os.path.join(state_dir, STATE_NAME)) else "full",
        "catalog_dir": catalog_dir,
        "input_files": input_manifest,
        "totals": {
            "events": len(merged_events),
            "anomalies": len(anomalies),
            "constraint_declarations": len(decls),
            "logical_nodes": len(graph["nodes"]),
            "milestones": len(graph["milestones"]),
            "edges": len(graph["edges"]),
            "cycles": len(graph["cycles"]),
            "causal_pairs": len(graph["causal_pairs"]),
            "conflicts_total": len(complete_conflicts),
            "manual_review": len(manual),
            "resolved_by_reestimate": len(resolved),
            "duplicate_record_ids": duplicate_ids,
            "bias_reused_sources": reused_sources,
        },
        "invariants": {"all_source_order_preserved": all_order_preserved},
        "output_files": sorted(output_files),
        "normalized_line_counts": norm_counts,
    }
    write_json(os.path.join(out_dir, "run_summary.json"), summary)

    state["events"] = merged_events
    state["anomalies"] = anomalies
    state["decls"] = decls
    state["last_summary"] = {
        "events": len(merged_events), "anomalies": len(anomalies),
        "causal_pairs": len(graph["causal_pairs"]),
        "conflicts": len(complete_conflicts), "manual": len(manual),
        "resolved": len(resolved),
    }
    _save_state(state_dir, state)
    return summary
