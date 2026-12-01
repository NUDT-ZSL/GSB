"""验收：对照样本内嵌真值核对偏差、归一时刻、因果先后与冲突分类，
并验证整批/增量逐项一致、重估可消解 vs 不可消解、证据链与异常留痕。

入口：``python3 -m gsb.cli verify`` 或 ``python3 tests/verify.py``。
"""

from __future__ import annotations
import copy
import json
import os
from typing import Any, Dict, List, Optional

from .compare import compare_outputs
from .engine import run_pipeline
from .generator import generate
from .io_utils import read_json, read_jsonl
from .normalize import normalize_events


class CheckRecorder:
    def __init__(self):
        self.checks: List[Dict[str, Any]] = []

    def expect(self, name: str, cond: bool, detail: str = "") -> bool:
        self.checks.append({"name": name, "passed": bool(cond), "detail": str(detail)[:500]})
        return bool(cond)

    def ok(self, name: str, detail: str = "") -> None:
        self.expect(name, True, detail)

    def fail(self, name: str, detail: str) -> None:
        self.expect(name, False, detail)

    @property
    def passed(self) -> bool:
        return all(c["passed"] for c in self.checks)


def _index_records(rows: List[Dict[str, Any]], key: str) -> Dict[str, Dict[str, Any]]:
    return {row[key]: row for row in rows if row.get(key)}


def _find_conflict(conflicts: List[Dict[str, Any]], flight: str, cls: str,
                   from_ep: Optional[tuple] = None, to_ep: Optional[tuple] = None,
                   source: Optional[str] = None) -> Optional[Dict[str, Any]]:
    for conflict in conflicts:
        if conflict.get("flight_no") != flight or conflict.get("class") != cls:
            continue
        involved = set(conflict.get("involved_sources", [])) | set(conflict.get("missing_sources", []))
        if source and source not in involved:
            continue
        edges = conflict.get("evidence_chain", {}).get("constraint_edges", [])
        for edge in edges:
            if from_ep and (edge.get("from_object"), edge.get("from_phase")) != from_ep:
                continue
            if to_ep and (edge.get("to_object"), edge.get("to_phase")) != to_ep:
                continue
            return conflict
    return None


def run_verification(root: str, workdir: Optional[str] = None) -> Dict[str, Any]:
    root = os.path.abspath(root)
    data_dir = os.path.join(root, "data")
    workdir = os.path.abspath(workdir or os.path.join(root, "artifacts", "verify_runs"))
    os.makedirs(workdir, exist_ok=True)
    chk = CheckRecorder()

    if not os.path.isdir(data_dir) or not os.path.isfile(os.path.join(data_dir, "truth.json")):
        generate(root)
        chk.ok("generator_generated_missing_data", f"已生成 {data_dir}")
    else:
        chk.ok("generator_data_present", data_dir)

    truth = read_json(os.path.join(data_dir, "truth.json"))
    chk.expect("truth_has_offsets", bool(truth.get("true_offsets_ms")),
               f"sources={len(truth.get('true_offsets_ms', {}))}")
    chk.expect("truth_has_causal_pairs", len(truth.get("expected_causal_pairs", [])) > 0,
               f"pairs={len(truth.get('expected_causal_pairs', []))}")
    chk.expect("truth_has_conflicts", len(truth.get("conflicts", [])) >= 5,
               f"conflicts={len(truth.get('conflicts', []))}")

    out_full = os.path.join(workdir, "out_full")
    out_inc = os.path.join(workdir, "out_inc")
    out_inc3 = os.path.join(workdir, "out_inc_idempotent")
    state_full = os.path.join(workdir, "state_full")
    state_inc = os.path.join(workdir, "state_inc")

    full_summary = run_pipeline(data=data_dir, state_dir=state_full, out_dir=out_full)
    chk.expect("full_run_events_loaded", full_summary["totals"]["events"] >= 120,
               json.dumps(full_summary["totals"], ensure_ascii=False))

    inc1 = run_pipeline(batch=os.path.join(data_dir, "batch_001"),
                        state_dir=state_inc, out_dir=out_inc)
    inc2 = run_pipeline(batch=os.path.join(data_dir, "batch_002"),
                        state_dir=state_inc, out_dir=out_inc)
    chk.expect("incremental_two_steps_completed",
               inc1["totals"]["events"] > 0 and inc2["totals"]["events"] >= full_summary["totals"]["events"],
               f"step1={inc1['totals']['events']} step2={inc2['totals']['events']} full={full_summary['totals']['events']}")

    comparison = compare_outputs(out_full, out_inc)
    mismatches = [f["file"] for f in comparison["files"] if not f["identical"]]
    chk.expect("incremental_matches_full_item_by_item", comparison["identical"],
               ("不一致文件: " + ",".join(mismatches)) if mismatches else
               f"比对 {len(comparison['files'])} 个输出文件全部一致")

    inc3 = run_pipeline(batch=os.path.join(data_dir, "batch_002"),
                        state_dir=state_inc, out_dir=out_inc3)
    comparison3 = compare_outputs(out_inc, out_inc3)
    chk.expect("incremental_rerun_idempotent_with_cache_reuse", comparison3["identical"],
               ("重复增量运行输出不一致: " + ",".join(
                   f["file"] for f in comparison3["files"] if not f["identical"]))
               if not comparison3["identical"] else "缓存复用下重复增量运行输出完全一致")

    # ---------------- 偏差估计核对
    bias_doc = read_json(os.path.join(out_full, "bias_records.json"))
    bias = {r["source_id"]: r for r in bias_doc["records"]}
    true_offsets = truth["true_offsets_ms"]
    chk.expect("reference_clock_zero",
               bias.get("BASE_DISPATCH", {}).get("offset_ms") == 0
               and bias["BASE_DISPATCH"]["status"] == "CALIBRATED")

    exact_sources = [sid for sid in true_offsets
                     if sid not in ("TERM_TOW_G", "TERM_CATER_W", "BASE_DISPATCH")]
    exact_bad = []
    for sid in exact_sources:
        rec = bias.get(sid, {})
        if rec.get("status") != "CALIBRATED" or rec.get("offset_ms") != true_offsets[sid]:
            exact_bad.append(f"{sid}: est={rec.get('offset_ms')} true={true_offsets[sid]} "
                             f"status={rec.get('status')}")
    chk.expect("robust_bias_exact_recovery_for_anchored_sources", not exact_bad,
               "; ".join(exact_bad) if exact_bad else
               f"{len(exact_sources)} 个来源偏差与内嵌真值整数毫秒一致")

    weak = bias.get("TERM_CATER_W", {})
    chk.expect("under_anchored_source_marked_uncalibrated",
                weak.get("status") == "UNCALIBRATED" and weak.get("offset_ms") is None
                and weak.get("anchor_count_total", 0) < 3,
                json.dumps({k: weak.get(k) for k in
                            ("status", "offset_ms", "anchor_count_total", "reason")}, ensure_ascii=False))

    tow_g = bias.get("TERM_TOW_G", {})
    chk.expect("tow_g_robust_estimate_and_reestimate",
                tow_g.get("robust_offset_ms") == -7950
                and tow_g.get("offset_ms") in (-7970, -8000, -8050, -7950)
                and isinstance(tow_g.get("reestimated"), dict),
                json.dumps({k: tow_g.get(k) for k in
                            ("offset_ms", "robust_offset_ms", "evidence_interval_ms", "reestimated")},
                           ensure_ascii=False))

    outlier_expect = {
        "TERM_CLEAN_D": "ANC-SH-01-1",
        "TRUCK_CATER_03": "ANC-SH-02-2",
        "TERM_CATER_B": "ANC-SH-04-3",
    }
    outlier_bad = []
    for sid, anchor_id in outlier_expect.items():
        rejected = [o["anchor_id"] for o in bias.get(sid, {}).get("rejected_outliers", [])]
        if anchor_id not in rejected:
            outlier_bad.append(f"{sid} 未剔除 {anchor_id}（实际 {rejected}）")
    chk.expect("outlier_anchors_rejected_by_robust_estimator", not outlier_bad,
               "; ".join(outlier_bad) if outlier_bad else "三个确定性尖峰锚点均被 MAD 规则剔除")

    # ---------------- 归一时刻核对
    norm_rows = read_jsonl(os.path.join(out_full, "normalized_events.jsonl"))
    norm_by_record = _index_records(norm_rows, "record_id")
    time_bad = []
    checked_times = 0
    for te in truth.get("events", []):
        row = norm_by_record.get(te["record_id"])
        if row is None or row.get("normalized_ms") is None:
            continue
        checked_times += 1
        tol = 500 if te["source_id"] == "TERM_TOW_G" else 300
        if abs(row["normalized_ms"] - te["true_ms"]) > tol:
            time_bad.append(f"{te['record_id']}: norm={row['normalized_ms']} "
                             f"true={te['true_ms']} err={row['normalized_ms'] - te['true_ms']}")
    chk.expect("normalized_times_match_embedded_truth", not time_bad and checked_times >= 80,
               f"核对 {checked_times} 条事件；异常 {len(time_bad)}: " + "; ".join(time_bad[:5]))

    order_checks = read_json(os.path.join(out_full, "source_order_checks.json"))["checks"]
    chk.expect("intra_source_order_preserved_after_normalization",
               all(c["order_preserved"] for c in order_checks),
               "违例来源: " + ",".join(c["source_id"] for c in order_checks
                                       if not c["order_preserved"]))

    # ---------------- 因果先后核对
    causal = read_json(os.path.join(out_full, "causal_order.json"))["pairs"]
    actual_pairs = {
        (p["flight_no"], p["before_object"], p["before_phase"],
         p["after_object"], p["after_phase"]) for p in causal}
    expected_pairs = {
        (p["flight_no"], p["before_object"], p["before_phase"],
         p["after_object"], p["after_phase"])
        for p in truth["expected_causal_pairs"]}
    missing = sorted(expected_pairs - actual_pairs)
    extra = sorted(actual_pairs - expected_pairs)
    chk.expect("causal_pairs_match_embedded_causal_truth",
               not missing and not extra,
               f"实际 {len(actual_pairs)} 对 / 期望 {len(expected_pairs)} 对；"
               f"缺失 {len(missing)} {missing[:3]}；多余 {len(extra)} {extra[:3]}")
    chk.expect("causal_pairs_have_evidence_paths",
               all(p["edge_ids"] and p["path_milestones"] for p in causal),
               "全部因果对均含边与路径证据" if all(
                   p["edge_ids"] and p["path_milestones"] for p in causal)
               else "存在无证据路径的因果对")

    graph = read_json(os.path.join(out_full, "graph.json"))["graph"]
    chk.expect("cycle_detected_for_f9",
               any(c.get("flight_no") == "CA9003" for c in graph["cycles"]),
               f"cycles={[c['cycle_id'] for c in graph['cycles']]}")
    f9_cyclic = set(graph["cyclic_milestones"])
    f9_pairs = [p for p in causal if p["flight_no"] == "CA9003"]
    ring_leak = [p["pair_id"] for p in f9_pairs
                 if p["before_milestone"] in f9_cyclic or p["after_milestone"] in f9_cyclic]
    chk.expect("cycle_flight_outputs_only_out_of_cycle_pairs", not ring_leak,
               f"F9 因果对 {len(f9_pairs)} 条，环内泄漏 {ring_leak[:3]}")
    chk.expect("cycle_flight_keeps_outside_chain",
               any(p["before_object"] == "CLEAN" and p["after_object"] == "TOW"
                   for p in f9_pairs)
               and any(p["before_object"] == "TOW" and p["after_object"] == "STAND"
                       and p["after_phase"] == "OFF_BLOCK" for p in f9_pairs),
               "环外 CLEAN->TOW / TOW->STAND.OFF_BLOCK 链应保留")

    # ---------------- 冲突识别与处置分类
    conflicts_doc = read_json(os.path.join(out_full, "conflicts.json"))
    conflicts = conflicts_doc["conflicts"]
    manual_doc = read_json(os.path.join(out_full, "manual_review.json"))
    resolved_doc = read_json(os.path.join(out_full, "resolved_conflicts.json"))
    reest = read_json(os.path.join(out_full, "reestimate_report.json"))["items"]

    scenario_checks = [
        ("CF-F3-LIFE", "CA1003", "TIME_INVERSION",
         ("FUEL", "START"), ("FUEL", "END"), None, "MANUAL_REVIEW"),
        ("CF-F4-GAP", "CA1004", "EVIDENCE_GAP",
         ("CATER", "REMOVE"), ("TOW", "START"), "TERM_CATER_W", "MANUAL_REVIEW"),
        ("CF-F7-RESOLVE", "CA9001", "TIME_INVERSION",
         ("CATER", "REMOVE"), ("TOW", "START"), "TERM_TOW_G", "RESOLVED_BY_REESTIMATE"),
        ("CF-F8-INV", "CA9002", "TIME_INVERSION",
         ("CATER", "REMOVE"), ("TOW", "START"), None, "MANUAL_REVIEW"),
        ("CF-F9-CYCLE", "CA9003", "PARTIAL_ORDER_CONFLICT", None, None, None, "MANUAL_REVIEW"),
    ]
    for sid, flight, cls, from_ep, to_ep, source, expected_disp in scenario_checks:
        conflict = _find_conflict(conflicts, flight, cls, from_ep, to_ep, source)
        if conflict is None:
            chk.fail(f"conflict_{sid}_detected", f"未找到 {flight} {cls} {from_ep}->{to_ep}")
            continue
        chk.expect(f"conflict_{sid}_classification",
                  conflict["final_disposition"] == expected_disp,
                  f"found={conflict['conflict_id']} disposition={conflict['final_disposition']} "
                  f"expected={expected_disp}")

    chk.expect("resolvable_conflict_not_escalated_to_manual",
                not any(m["flight_no"] == "CA9001" for m in manual_doc["items"])
                and resolved_doc["count"] >= 1,
                f"manual_flights={[m['flight_no'] for m in manual_doc['items']]} "
                f"resolved={resolved_doc['count']}")
    chk.expect("reestimate_report_distinguishes_classes",
               {r["flight_no"]: r["resolvable_by_single_source_reestimation"]
                for r in reest}.get("CA9001") is True
               and all(not r["resolvable_by_single_source_reestimation"]
                       for r in reest if r["flight_no"] in ("CA1003", "CA1004", "CA9002", "CA9003")),
               json.dumps([{k: r[k] for k in ("flight_no", "class",
                                             "resolvable_by_single_source_reestimation")}
                           for r in reest], ensure_ascii=False))

    # 每条冲突证据链可回溯
    chain_bad = []
    for conflict in conflicts:
        chain = conflict.get("evidence_chain", {})
        if not chain.get("constraint_edges") or len(chain.get("normalized_times", [])) < 2 \
                or not chain.get("anchor_evidence"):
            chain_bad.append(conflict["conflict_id"])
    chk.expect("every_conflict_has_traceable_evidence_chain", not chain_bad,
               "证据链不完整: " + ",".join(chain_bad))

    candidate_bad = []
    for item in manual_doc["items"]:
        cands = item.get("candidate_explanations", [])
        if len(cands) < 2 or any(not c.get("needed_evidence") for c in cands):
            candidate_bad.append(item["manual_id"])
    chk.expect("manual_items_list_candidates_and_needed_evidence", not candidate_bad,
               "候选解释/证据缺失: " + ",".join(candidate_bad))

    # ---------------- 解析异常留痕与源位置
    anomalies_doc = read_json(os.path.join(out_full, "anomalies.json"))
    anomalies = anomalies_doc["anomalies"]
    anomaly_by_record = {a.get("record_id"): a for a in anomalies if a.get("record_id")}
    anomaly_checks = [
        ("ANOM-UNKNOWN-CODE", "T-CA1001-UNKNOWN-CODE", "UNKNOWN_EVENT_CODE"),
        ("ANOM-MISSING-SRC", "T-CA1002-NOSRC", "MISSING_SUBJECT_ID"),
        ("ANOM-ALIAS-OBJ", "T-CA1001-ALIAS-OBJ", "ALIAS_UNRESOLVED"),
    ]
    for aid, rid, category in anomaly_checks:
        anomaly = anomaly_by_record.get(rid)
        ok = anomaly is not None and anomaly["category"] == category and anomaly["line"] > 0
        chk.expect(f"anomaly_{aid}_kept_with_location", ok,
                   json.dumps(anomaly, ensure_ascii=False)[:300] if anomaly else "未登记")
    malformed = [a for a in anomalies if a["category"] == "MALFORMED_JSON"]
    malformed_ok = False
    malformed_detail = "未登记坏行"
    for anomaly in malformed:
        path = os.path.join(data_dir, anomaly["source_file"])
        with open(path, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
        line_text = lines[anomaly["line"] - 1] if anomaly["line"] <= len(lines) else ""
        if "T-B1-BADJSON" in line_text:
            malformed_ok = True
            malformed_detail = f"{anomaly['source_file']}:{anomaly['line']} 定位正确"
            break
    chk.expect("anomaly_malformed_line_kept_with_exact_location", malformed_ok, malformed_detail)

    # 行数记账：每条物理行都有去向
    accounting_bad = []
    for stat in full_summary["input_files"]:
        if stat["json_records"] + stat["malformed"] != stat["lines"]:
            accounting_bad.append(f"{stat['file']}: {stat['json_records']}+{stat['malformed']}!={stat['lines']}")
    chk.expect("all_source_lines_accounted_no_silent_drop", not accounting_bad,
               "; ".join(accounting_bad) if accounting_bad else
               f"共 {sum(s['lines'] for s in full_summary['input_files'])} 行全部解析/登记")

    chk.expect("redelivered_record_deduped",
               "T-CA1001-SOB" in full_summary["totals"]["duplicate_record_ids"]
               and "T-CA1001-SOB" in inc2["totals"]["duplicate_record_ids"],
               f"full={full_summary['totals']['duplicate_record_ids']} "
               f"inc={inc2['totals']['duplicate_record_ids']}")

    # ---------------- 按来源重算隔离性
    events_for_norm = norm_rows
    bias_map_a = {sid: rec for sid, rec in bias.items()}
    bias_map_b = copy.deepcopy(bias_map_a)
    if "TERM_TOW_G" in bias_map_b and isinstance(bias_map_b["TERM_TOW_G"].get("offset_ms"), int):
        bias_map_b["TERM_TOW_G"]["offset_ms"] += 9999
    norm_a, _ = normalize_events(events_for_norm, bias_map_a)
    norm_b, _ = normalize_events(events_for_norm, bias_map_b)
    a_by_uid = {e["uid"]: e for e in norm_a}
    b_by_uid = {e["uid"]: e for e in norm_b}
    isolation_bad = []
    changed_tow = 0
    for uid, event_a in a_by_uid.items():
        event_b = b_by_uid[uid]
        if event_a.get("source_id") == "TERM_TOW_G":
            if event_a.get("normalized_ms") != event_b.get("normalized_ms"):
                changed_tow += 1
        elif event_a.get("normalized_ms") != event_b.get("normalized_ms"):
            isolation_bad.append(uid)
    chk.expect("per_source_recompute_isolation", not isolation_bad and changed_tow > 0,
               f"受影响来源 TOW_G 变化事件 {changed_tow} 条；其他来源被误改 {len(isolation_bad)} 条")

    # 每个来源分文件与偏差映射一致
    source_file_bad = []
    norm_dir = os.path.join(out_full, "normalized_by_source")
    for fname in sorted(os.listdir(norm_dir)):
        rows = read_jsonl(os.path.join(norm_dir, fname))
        sid = fname[:-6]
        offset = bias.get(sid, {}).get("offset_ms")
        for row in rows:
            if row.get("raw_time_ms") is not None and row.get("normalized_ms") is not None \
                    and isinstance(offset, int):
                if row["normalized_ms"] != row["raw_time_ms"] - offset:
                    source_file_bad.append(fname)
                    break
    chk.expect("per_source_output_files_consistent_with_offsets", not source_file_bad,
               "不一致文件: " + ",".join(source_file_bad))

    report = {
        "passed": chk.passed,
        "root": root,
        "workdir": workdir,
        "checks": chk.checks,
        "counts": {
            "events": full_summary["totals"]["events"],
            "causal_pairs": causal_doc_count(causal),
            "conflicts": conflicts_doc["count"],
            "manual": manual_doc["count"],
            "resolved": resolved_doc["count"],
            "anomalies": anomalies_doc["count"],
        },
    }
    return report


def causal_doc_count(causal: List[Dict[str, Any]]) -> int:
    return len(causal)
