"""事件处理：预算修改 / 标注修改 / 标签修改 / 交叠批次。

路径（与需求 8 对应）：
- budget_change：全局预算变化 -> 全量重分配（所有段的量化参数/质量重算），
  但心理声学特征与 MDCT/RD 原始表按波形哈希复用缓存，输出复用统计；
- annotation_change / label_change：按段依赖闭包只重算受影响段
  （标注变化会重算该段感知熵、平滑调度、量化与质量），未受影响段账目原样保留；
- 两类事件交叠到达：按 config.EVENT_ORDER 的确定性优先级排序处理
  （本地标注/标签先落地，全局预算最后触发重分配）。

每个步骤都把“增量结果”与“在同一最终状态下的全新全量重算”逐段逐字段比对，
定位首个不一致段号与字段。
"""
from __future__ import annotations

import copy
import json
from typing import Any, Dict, List, Optional, Tuple

import numpy as np

from . import config as C
from . import validate as V
from .sensitive import sensitivity_profile
from .pipeline import (AnalysisResult, ComputeCache, apply_overrides,
                        build_segment_record, canonical_json_hash, run_analysis)


# 交叠批次中对 seg_01 已有脉冲标注的确定性延长（只作用于事件工作副本）
OVERLAP_ANNOTATION_PATCH = {"id": "ann_p1", "end": 27300}


def deep_diff(a: Any, b: Any, path: str = "") -> List[Dict[str, Any]]:
    """返回 a/b 之间的字段差异列表（最多返回前若干条）。"""
    diffs: List[Dict[str, Any]] = []
    if isinstance(a, dict) and isinstance(b, dict):
        keys = sorted(set(a) | set(b))
        for k in keys:
            p = f"{path}.{k}" if path else str(k)
            if k not in a:
                diffs.append({"field": p, "kind": "only_in_full", "inc": None, "full": b[k]})
            elif k not in b:
                diffs.append({"field": p, "kind": "only_in_inc", "inc": a[k], "full": None})
            else:
                diffs.extend(deep_diff(a[k], b[k], p))
            if len(diffs) >= 12:
                return diffs
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            diffs.append({"field": path, "kind": "length", "inc_len": len(a), "full_len": len(b)})
        for i, (x, y) in enumerate(zip(a, b)):
            diffs.extend(deep_diff(x, y, f"{path}[{i}]"))
            if len(diffs) >= 12:
                return diffs
    else:
        if a != b:
            diffs.append({"field": path, "kind": "value", "inc": a, "full": b})
    return diffs


def compare_records(inc: Dict[str, Dict[str, Any]],
                    full: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """逐段比对两套记录，返回汇总与首个不一致段/字段。"""
    seg_ids = sorted(set(inc) | set(full))
    per_segment: Dict[str, bool] = {}
    first_mismatch: Optional[Dict[str, Any]] = None
    all_diffs: List[Dict[str, Any]] = []
    for sid in seg_ids:
        if sid not in inc or sid not in full:
            per_segment[sid] = False
            first_mismatch = first_mismatch or {
                "segment_id": sid, "field": "<record presence>",
                "inc_present": sid in inc, "full_present": sid in full}
            continue
        if canonical_json_hash(inc[sid]) == canonical_json_hash(full[sid]):
            per_segment[sid] = True
            continue
        per_segment[sid] = False
        diffs = deep_diff(inc[sid], full[sid], path="record")
        all_diffs.extend({"segment_id": sid, **d} for d in diffs)
        if first_mismatch is None and diffs:
            first_mismatch = {"segment_id": sid, **diffs[0]}
    return {
        "all_match": all(per_segment.values()) and len(per_segment) == len(seg_ids),
        "n_segments_compared": len(seg_ids),
        "per_segment_match": per_segment,
        "first_mismatch": first_mismatch,
        "mismatch_count": len(all_diffs),
        "first_diffs": all_diffs[:12],
        "incremental_records_hash": canonical_json_hash(inc),
        "full_records_hash": canonical_json_hash(full),
    }


def closure_for_event(event_type: str, target: Optional[str]) -> List[str]:
    """按事件类型返回受影响段集合（依赖闭包的段级边界）。"""
    if event_type == "budget_change":
        return ["__all_segments__"]
    if event_type in ("annotation_change", "label_change"):
        return [target] if target else []
    return []


def build_annotation_override(manifest: Dict[str, Any], sid: str,
                              mutate: str) -> List[Dict[str, Any]]:
    """从清单复制某段标注并应用事件修改，返回新的标注列表（已校验）。"""
    entry = next(e for e in manifest["segments"] if e["segment_id"] == sid)
    anns = copy.deepcopy(entry.get("annotations", []))
    if mutate == "append_event_add":
        anns.append(copy.deepcopy(C.ANNOTATION_EVENT_ADD))
    elif mutate == "patch_overlap":
        for ann in anns:
            if ann.get("id") == OVERLAP_ANNOTATION_PATCH["id"]:
                ann["end"] = OVERLAP_ANNOTATION_PATCH["end"]
    accepted, rejected = V.validate_annotations(anns, int(entry["n_samples"]))
    if rejected:
        raise ValueError(f"事件标注修改产生非法标注: {rejected}")
    return accepted


def rebuild_local_record(prev: AnalysisResult, entry: Dict[str, Any],
                         wave: np.ndarray, *,
                         recompute_psycho: bool) -> Dict[str, Any]:
    """在既有分析结果上下文里只重建一个受影响段的记录（增量路径）。"""
    sid = entry["segment_id"]
    if recompute_psycho:
        prev.psycho[sid] = prev.cache.get_psycho(sid, wave, force=True)
    psy = prev.psycho[sid]
    if entry.get("annotations") is not None:
        _, g_k = sensitivity_profile(entry.get("annotations", []), wave.size)
        prev.g_k[sid] = g_k
        prev.units_smooth[sid] = build_all_smooth_units(prev, sid, wave, psy, g_k)
    choice_map = prev.alloc_base.choices_by_segment()[sid]
    return build_segment_record(entry, wave, prev, choice_map,
                                C.DECODED_DIR / f"{sid}.pcm", persist=False)


def build_all_smooth_units(prev: AnalysisResult, sid: str, wave: np.ndarray,
                           psy, g_k: np.ndarray):
    from .rdo import build_all_rd_units
    return build_all_rd_units(
        sid, prev.coeffs[sid], psy.layout, psy.mask_threshold_lsb,
        wave.size, prev.caps[sid], mode="smooth", g_k=g_k)


def _cache_delta(cache: ComputeCache, before: Dict[str, int]) -> Dict[str, int]:
    after = cache.stats()
    return {k: int(after.get(k, 0) - before.get(k, 0)) for k in after}


def build_quality_snapshot(result: AnalysisResult) -> Dict[str, Any]:
    rows = []
    for sid, rec in result.records.items():
        qb = rec["quality_base"]
        rows.append({
            "segment_id": sid,
            "condition": rec["condition"],
            "quality_score": qb["quality_score"],
            "quality_floor": rec["quality_floor"],
            "passed": qb["passed"],
            "primary_cause": (qb.get("attribution") or {}).get("primary_cause"),
            "attribution": qb.get("attribution"),
            "allocated_bits": rec["allocation"]["segment_allocated_bits"],
        })
    below = [r["segment_id"] for r in rows if not r["passed"]]
    return {
        "format": "alab-event-quality-snapshot-v1",
        "budget_total_bits": result.budget,
        "below_floor_segments": below,
        "segments": rows,
    }


def run_event_scenarios(write_report: bool = True) -> Dict[str, Any]:
    """运行全部事件场景并产出 events_report（含增量/全量比对与复用统计）。"""
    C.ensure_dirs()
    manifest = V.load_manifest()
    _validation, waves, _results = V.validate_corpus(manifest)
    cache = ComputeCache()

    # 基线全量分析（暖缓存），作为事件前账目
    base = run_analysis(write=False, manifest=manifest, waves=waves, cache=cache)
    base_records = copy.deepcopy(base.records)
    b0 = base.budget

    report: Dict[str, Any] = {
        "format": "alab-events-report-v1",
        "canonical_budget_bits": b0,
        "event_order_policy": C.EVENT_ORDER,
        "paths": {
            "budget": "full_reallocate_reuse_psycho",
            "annotation": "dependency_closure_incremental",
            "overlap": "deterministic_order_then_reconcile",
        },
        "steps": [],
        "reuse_totals": {},
    }
    state_manifest = copy.deepcopy(manifest)
    inc_records = copy.deepcopy(base_records)
    overall_match = True
    first_mismatch_overall = None
    reuse_totals: Dict[str, int] = {}

    def register_reuse(delta: Dict[str, int]) -> None:
        for k, v in delta.items():
            reuse_totals[k] = reuse_totals.get(k, 0) + int(v)

    def add_step(step: Dict[str, Any], comparison: Dict[str, Any]) -> None:
        nonlocal overall_match, first_mismatch_overall
        step["comparison"] = comparison
        report["steps"].append(step)
        if not comparison["all_match"]:
            overall_match = False
            if first_mismatch_overall is None:
                first_mismatch_overall = comparison.get("first_mismatch")

    # ---- E1：敏感区间标注修改（seg_07 补标第三个脉冲区间）----
    sid_ann = C.ANNOTATION_EVENT_SEG
    anns_e1 = build_annotation_override(state_manifest, sid_ann, "append_event_add")
    state_manifest = apply_overrides(state_manifest,
                                     annotation_overrides={sid_ann: anns_e1})
    e1_entry = next(e for e in state_manifest["segments"] if e["segment_id"] == sid_ann)
    before = cache.stats()
    inc_records[sid_ann] = rebuild_local_record(
        base, e1_entry, waves[sid_ann], recompute_psycho=True)
    e1_reuse = _cache_delta(cache, before)
    register_reuse(e1_reuse)
    full_e1 = run_analysis(write=False, manifest=state_manifest, waves=waves,
                           cache=ComputeCache())
    cmp_e1 = compare_records(inc_records, full_e1.records)
    unchanged_e1 = sorted(
        sid for sid in base_records
        if sid != sid_ann and canonical_json_hash(inc_records[sid])
        == canonical_json_hash(base_records[sid]))
    add_step({
        "step_id": "E1_annotation_change",
        "event_type": "annotation_change",
        "target_segment": sid_ann,
        "change": {"kind": "append_annotation",
                   "annotation": C.ANNOTATION_EVENT_ADD},
        "dependency_closure": closure_for_event("annotation_change", sid_ann),
        "affected_scope": [sid_ann],
        "recompute": ["perceptual_entropy", "smooth_schedule", "quantization",
                      "quality_score", "reallocation_plan"],
        "reuse_stats": e1_reuse,
        "unaffected_accounts_unchanged": unchanged_e1,
        "unaffected_count": len(unchanged_e1),
    }, cmp_e1)

    # ---- E2：条件标签修改（seg_02 改标为背景噪声）----
    sid_lbl = C.LABEL_EVENT_SEG
    state_manifest = apply_overrides(
        state_manifest, label_overrides={sid_lbl: C.LABEL_EVENT_NEW})
    e2_entry = next(e for e in state_manifest["segments"] if e["segment_id"] == sid_lbl)
    before = cache.stats()
    inc_records[sid_lbl] = rebuild_local_record(
        base, e2_entry, waves[sid_lbl], recompute_psycho=False)
    e2_reuse = _cache_delta(cache, before)
    register_reuse(e2_reuse)
    full_e2 = run_analysis(write=False, manifest=state_manifest, waves=waves,
                           cache=ComputeCache())
    cmp_e2 = compare_records(inc_records, full_e2.records)
    unchanged_e2 = sorted(
        sid for sid in inc_records
        if sid not in (sid_ann, sid_lbl)
        and canonical_json_hash(inc_records[sid])
        == canonical_json_hash(base_records[sid]))
    add_step({
        "step_id": "E2_label_change",
        "event_type": "label_change",
        "target_segment": sid_lbl,
        "change": {"field": "condition", "from": C.COND_QUIET, "to": C.LABEL_EVENT_NEW},
        "dependency_closure": closure_for_event("label_change", sid_lbl),
        "affected_scope": [sid_lbl],
        "recompute": ["record_condition_label", "query_view", "condition_aggregates"],
        "reuse_stats": e2_reuse,
        "unaffected_accounts_unchanged": unchanged_e2,
        "unaffected_count": len(unchanged_e2),
    }, cmp_e2)

    # ---- E3：预算修改（全量重分配，复用感知熵）----
    new_budget = C.BUDGET_EVENT_NEW
    before = cache.stats()
    inc_e3 = run_analysis(write=False, budget=new_budget, manifest=state_manifest,
                          waves=waves, cache=cache)
    e3_reuse = _cache_delta(cache, before)
    register_reuse(e3_reuse)
    inc_records = copy.deepcopy(inc_e3.records)
    full_e3 = run_analysis(write=False, budget=new_budget, manifest=state_manifest,
                            waves=waves, cache=ComputeCache())
    cmp_e3 = compare_records(inc_e3.records, full_e3.records)
    snapshot_e3 = build_quality_snapshot(full_e3)
    with open(C.OUTPUT_DIR / "event_budget_quality_snapshot.json", "w",
              encoding="utf-8") as fh:
        json.dump(snapshot_e3, fh, ensure_ascii=False, indent=2)
    add_step({
        "step_id": "E3_budget_change",
        "event_type": "budget_change",
        "change": {"budget_from": b0, "budget_to": new_budget,
                   "factor": C.BUDGET_EVENT_FACTOR},
        "dependency_closure": ["__all_segments__"],
        "affected_scope": sorted(inc_e3.records.keys()),
        "path": "full_reallocate_but_reuse_psycho",
        "reuse_stats": e3_reuse,
        "allocator_status": inc_e3.alloc_base.status,
        "total_allocated_bits": inc_e3.alloc_base.total_rate_bits,
        "budget_constraint_satisfied": inc_e3.alloc_base.total_rate_bits <= new_budget,
        "below_floor_segments": snapshot_e3["below_floor_segments"],
    }, cmp_e3)

    # ---- E4：标注修改 + 预算修改交叠批次（确定性顺序：标注 -> 预算）----
    sid_ov = C.OVERLAP_ANNOTATION_SEG
    anns_e4 = build_annotation_override(state_manifest, sid_ov, "patch_overlap")
    state_manifest = apply_overrides(
        state_manifest, annotation_overrides={sid_ov: anns_e4})
    e4_entry = next(e for e in state_manifest["segments"] if e["segment_id"] == sid_ov)
    # 子步 1：标注闭包增量（在 E3 预算上下文内重建 seg_01）
    before = cache.stats()
    inc_overlap = copy.deepcopy(inc_e3.records)
    inc_overlap[sid_ov] = rebuild_local_record(
        inc_e3, e4_entry, waves[sid_ov], recompute_psycho=True)
    e4_ann_reuse = _cache_delta(cache, before)
    register_reuse(e4_ann_reuse)
    # 子步 2：预算变为 overlap 预算，触发全局重分配（暖缓存复用 PE）
    overlap_budget = C.OVERLAP_BUDGET_NEW
    before = cache.stats()
    inc_e4 = run_analysis(write=False, budget=overlap_budget, manifest=state_manifest,
                           waves=waves, cache=cache)
    e4_budget_reuse = _cache_delta(cache, before)
    register_reuse(e4_budget_reuse)
    full_e4 = run_analysis(write=False, budget=overlap_budget, manifest=state_manifest,
                           waves=waves, cache=ComputeCache())
    cmp_e4 = compare_records(inc_e4.records, full_e4.records)

    # 持久化最终状态的增量/全量记录，供 verify 独立比对
    with open(C.OUTPUT_DIR / "event_incremental_records.json", "w",
              encoding="utf-8") as fh:
        json.dump({"format": "alab-event-incremental-records-v1",
                   "budget": overlap_budget, "records": inc_e4.records}, fh,
                  ensure_ascii=False, indent=2)
    with open(C.OUTPUT_DIR / "event_full_records.json", "w", encoding="utf-8") as fh:
        json.dump({"format": "alab-event-full-records-v1",
                   "budget": overlap_budget, "records": full_e4.records}, fh,
                  ensure_ascii=False, indent=2)

    add_step({
        "step_id": "E4_overlap_batch",
        "event_type": "overlap_batch",
        "arrival": "annotation_change + budget_change",
        "deterministic_order": ["annotation_change", "budget_change"],
        "order_policy": C.EVENT_ORDER,
        "substeps": [
            {"substep": "annotation_closure", "target_segment": sid_ov,
             "change": OVERLAP_ANNOTATION_PATCH, "closure": [sid_ov],
             "reuse_stats": e4_ann_reuse},
            {"substep": "budget_full_reallocation",
             "budget_from": new_budget, "budget_to": overlap_budget,
             "closure": ["__all_segments__"], "reuse_stats": e4_budget_reuse},
        ],
        "affected_scope": sorted(inc_e4.records.keys()),
        "reuse_stats_combined": {**e4_ann_reuse, **{
            f"budget_{k}": v for k, v in e4_budget_reuse.items()}},
        "allocator_status": inc_e4.alloc_base.status,
        "budget_constraint_satisfied": inc_e4.alloc_base.total_rate_bits <= overlap_budget,
    }, cmp_e4)

    # ---- E5：紧预算压力诊断（演示不达标清单/归因/敏感平滑修复弧）----
    stress = run_analysis(write=False, budget=C.STRESS_BUDGET_BITS,
                          manifest=state_manifest, waves=waves,
                          cache=ComputeCache())
    stress_rows = []
    for sid, rec in stress.records.items():
        qb = rec["quality_base"]
        qsm = rec["sensitive"]["quality_after"]
        attr = qb.get("attribution") or {}
        stress_rows.append({
            "segment_id": sid,
            "condition": rec["condition"],
            "quality_floor": rec["quality_floor"],
            "base_score": qb["quality_score"],
            "base_passed": qb["passed"],
            "primary_cause": attr.get("primary_cause"),
            "attribution_evidence": attr.get("evidence", {}),
            "cap_crossed": rec["allocation"]["cap_crossed"],
            "smooth_after_score": qsm["quality_score"],
            "smooth_recovers": bool(
                (not qb["passed"]) and qsm["quality_score"] >= rec["quality_floor"]),
            "smooth_delta": rec["sensitive"]["improvement"]["score_delta"],
            "base_allocated_bits": rec["allocation"]["segment_allocated_bits"],
        })
    stress_below = [r["segment_id"] for r in stress_rows if not r["base_passed"]]
    stress_payload = {
        "format": "alab-stress-diagnostic-v1",
        "budget_total_bits": C.STRESS_BUDGET_BITS,
        "allocator_status": stress.alloc_base.status,
        "total_allocated_bits": stress.alloc_base.total_rate_bits,
        "below_floor_segments": stress_below,
        "rows": stress_rows,
    }
    with open(C.OUTPUT_DIR / "stress_diagnostic.json", "w", encoding="utf-8") as fh:
        json.dump(stress_payload, fh, ensure_ascii=False, indent=2)
    report["stress_diagnostic"] = {
        "budget": C.STRESS_BUDGET_BITS,
        "artifact": str((C.OUTPUT_DIR / "stress_diagnostic.json").name),
        "below_floor_segments": stress_below,
        "allocator_status": stress.alloc_base.status,
    }

    report["reuse_totals"] = reuse_totals
    report["overall_all_match"] = bool(overall_match)
    report["first_mismatch"] = first_mismatch_overall
    report["n_steps"] = len(report["steps"])

    if write_report:
        with open(C.EVENTS_PATH, "w", encoding="utf-8") as fh:
            json.dump(report, fh, ensure_ascii=False, indent=2)
    return report
