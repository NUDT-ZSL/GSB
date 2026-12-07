"""需求 6：保留策略变更的增量重算与逐分片等价核对。

两次运行之间仅 policies.json 变化时：
1. 比对策略规则（policy_id + version + 选择器 + 窗口 + 启停）得到
   added / removed / changed / unchanged；
2. 用新旧选择器对目录求“受影响分片集合”（含旧结果中引用了被删/改策略的分片）；
3. 仅对受影响分片用新策略重算保护来源，其余分片原样复用上一版裁决记录
   （provenance=reused_previous_run）；
4. 在合并后的保护关系上重算过期标注、回收清单与容量账目；
5. 与同一份新输入的整体重算逐分片比对（另由 policy-demo 编排），必须一致。
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from .bundle import load_input_bundle
from .catalog import normalize_catalog
from .closure import build_protection, _selector_match
from .expiry import evaluate_expiry
from .integrity import check_integrity
from .io_utils import read_json, write_json
from .ledger import DecisionLedger, now_iso
from .pipeline import assemble_report, write_run_outputs, run_pipeline
from .reclaim import build_reclaim_plan
from .reconcile import reconcile_push_records
from .reference import compare_with_report, baseline_from_dir


def _rule_signature(rule: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": rule.get("version"),
        "enabled": rule.get("enabled", True),
        "protect": rule.get("protect", True),
        "selector": rule.get("selector") or {},
        "retention_hours": rule.get("retention_hours"),
        "name": rule.get("name"),
    }


def diff_policies(
    old_doc: dict[str, Any], new_doc: dict[str, Any]
) -> dict[str, Any]:
    old_rules = {str(r["policy_id"]): r for r in old_doc.get("rules", []) or [] if r.get("policy_id")}
    new_rules = {str(r["policy_id"]): r for r in new_doc.get("rules", []) or [] if r.get("policy_id")}
    added = sorted(set(new_rules) - set(old_rules))
    removed = sorted(set(old_rules) - set(new_rules))
    changed: list[dict[str, Any]] = []
    unchanged: list[str] = []
    for pid in sorted(set(old_rules) & set(new_rules)):
        old_sig = _rule_signature(old_rules[pid])
        new_sig = _rule_signature(new_rules[pid])
        if old_sig == new_sig:
            unchanged.append(pid)
            continue
        fields = sorted(
            key
            for key in set(old_sig) | set(new_sig)
            if old_sig.get(key) != new_sig.get(key)
        )
        changed.append(
            {
                "policy_id": pid,
                "old_version": old_rules[pid].get("version"),
                "new_version": new_rules[pid].get("version"),
                "changed_fields": fields,
                "old_signature": old_sig,
                "new_signature": new_sig,
            }
        )
    return {
        "added": added,
        "removed": removed,
        "changed": changed,
        "unchanged": unchanged,
        "has_policy_change": bool(added or removed or changed),
    }


def _match_shards_against_rule(rule: dict[str, Any], shard_rows: list[dict[str, Any]]) -> set[str]:
    selector = rule.get("selector") or {}
    matched: set[str] = set()
    for row in shard_rows:
        ok, _via = _selector_match(
            selector,
            session_id=row["session_id"],
            station_id=row.get("station_id"),
            shard_id=row["shard_id"],
        )
        if ok:
            matched.add(row["shard_id"])
    return matched


def find_affected_shards(
    diff: dict[str, Any],
    prev_state: dict[str, Any],
    new_rules_by_id: dict[str, dict[str, Any]],
    new_catalog_rows: list[dict[str, Any]],
) -> tuple[set[str], dict[str, list[str]]]:
    """返回 (受影响分片集合, 每个变更策略命中的分片明细)。"""
    prev_rules = {
        str(r["policy_id"]): r
        for r in prev_state.get("policies_doc", {}).get("rules", []) or []
        if r.get("policy_id")
    }
    old_rows = prev_state.get("catalog_shards", [])
    affected: set[str] = set()
    detail: dict[str, list[str]] = {}

    touched_policy_ids = set(diff["added"]) | set(diff["removed"]) | {
        c["policy_id"] for c in diff["changed"]
    }

    for pid in sorted(touched_policy_ids):
        hits: set[str] = set()
        if pid in prev_rules:
            hits |= _match_shards_against_rule(prev_rules[pid], old_rows)
        if pid in new_rules_by_id:
            hits |= _match_shards_against_rule(new_rules_by_id[pid], new_catalog_rows)
        # 兜底：旧裁决中已引用该策略的分片一律视为受影响（版本/来源变化）。
        for shard_id, record in prev_state.get("shard_records", {}).items():
            if any(
                s.get("kind") == "policy" and s.get("source_id") == pid
                for s in record.get("protection_sources", [])
            ):
                hits.add(shard_id)
        detail[pid] = sorted(hits)
        affected |= hits

    return affected, detail


def reports_equivalent(report_a: dict[str, Any], report_b: dict[str, Any]) -> dict[str, Any]:
    """两份报告逐分片比较裁决与保护来源，返回首个不一致分片。"""
    decisions_a = report_a["shard_decisions"]
    decisions_b = report_b["shard_decisions"]
    mismatches: list[dict[str, Any]] = []
    for shard_id in sorted(set(decisions_a) | set(decisions_b)):
        a = decisions_a.get(shard_id)
        b = decisions_b.get(shard_id)
        if a is None or b is None:
            mismatches.append({"shard_id": shard_id, "field": "presence", "reason": "分片集合不同"})
            continue
        for field in ("decision", "reason_code", "bytes", "last_active_at", "expired", "protected"):
            if a.get(field) != b.get(field):
                mismatches.append(
                    {"shard_id": shard_id, "field": field,
                     "expected": a.get(field), "actual": b.get(field),
                     "reason": f"增量合并结果与整体重算在 {field} 上不一致"}
                )
        keys_a = sorted((s["kind"], s["source_id"], s.get("version")) for s in a.get("protection_sources", []))
        keys_b = sorted((s["kind"], s["source_id"], s.get("version")) for s in b.get("protection_sources", []))
        if keys_a != keys_b:
            mismatches.append(
                {"shard_id": shard_id, "field": "protection_sources",
                 "expected": keys_a, "actual": keys_b,
                 "reason": "保护来源（含策略版本）不一致"}
            )
    if report_a["reclaim_plan"]["reclaim_ids"] != report_b["reclaim_plan"]["reclaim_ids"]:
        mismatches.append(
            {"shard_id": None, "field": "reclaim_ids",
             "expected": report_a["reclaim_plan"]["reclaim_ids"],
             "actual": report_b["reclaim_plan"]["reclaim_ids"],
             "reason": "可回收清单不一致"}
        )
    return {
        "match": not mismatches,
        "compared_shards": len(set(decisions_a) | set(decisions_b)),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "first_mismatch": mismatches[0] if mismatches else None,
    }


def run_incremental(
    new_input_dir: Path | str,
    output_dir: Path | str,
    prev_state_path: Path | str,
    *,
    run_id: str,
    ledger_dir: Path | str | None = None,
) -> dict[str, Any]:
    """基于上次 state 对新输入执行增量分析并落盘。"""
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    prev_state = read_json(prev_state_path)
    bundle = load_input_bundle(new_input_dir)
    recorded_at = now_iso()

    guard_fields = ("sessions", "objects", "capacity")
    changed_base_inputs = {
        key: (
            prev_state.get("input_fingerprints", {}).get(key),
            bundle.fingerprints.get(key),
        )
        for key in guard_fields
        if prev_state.get("input_fingerprints", {}).get(key) != bundle.fingerprints.get(key)
    }
    if changed_base_inputs:
        # 会话/对象/容量也变了：增量前提不成立，回退整体重算并显式标注。
        report = run_pipeline(
            bundle.input_dir, output_dir, run_id=run_id, ledger_dir=ledger_dir
        )
        inc_info = {
            "mode": "full_fallback",
            "run_id": run_id,
            "based_on_state": str(prev_state_path),
            "reason": f"非策略输入发生变化: {sorted(changed_base_inputs)}",
            "changed_base_inputs": {k: {"old": v[0], "new": v[1]} for k, v in changed_base_inputs.items()},
        }
        write_json(output_dir / "incremental_report.json", inc_info)
        return {"report": report, "incremental": inc_info}

    diff = diff_policies(prev_state.get("policies_doc", {}), bundle.policies_doc)
    catalog = normalize_catalog(bundle.reports)
    new_rules_by_id = {
        str(r["policy_id"]): r for r in bundle.rules if r.get("policy_id")
    }
    new_catalog_rows = [
        {
            "shard_id": shard.shard_id,
            "session_id": shard.session_id,
            "station_id": shard.station_id,
            "shard_index": shard.shard_index,
            "bytes": shard.bytes,
            "last_active_at": shard.last_active_at.isoformat().replace("+00:00", "Z"),
        }
        for shard in catalog.shards.values()
    ]
    affected, rule_hit_detail = find_affected_shards(
        diff, prev_state, new_rules_by_id, new_catalog_rows
    )

    # 用新规则引擎计算新保护关系；仅受影响分片采用新结果，其余复用旧记录来源。
    new_protection = build_protection(catalog, bundle.objects, bundle.policies_doc)
    prev_decisions = prev_state["shard_records"]
    merged_sources: dict[str, list[dict[str, Any]]] = {}
    provenance: dict[str, str] = {}
    for shard_id in catalog.shards:
        if shard_id in affected:
            merged_sources[shard_id] = new_protection.shard_sources[shard_id]
            provenance[shard_id] = "recomputed_policy_delta"
        else:
            merged_sources[shard_id] = prev_decisions[shard_id]["protection_sources"]
            provenance[shard_id] = "reused_previous_run"
    merged_protection = replace(new_protection, shard_sources=merged_sources)

    expiry = evaluate_expiry(catalog, bundle.policies_doc, bundle.capacity_doc, merged_protection)
    plan = build_reclaim_plan(catalog, merged_protection, expiry, bundle.capacity_doc)
    integrity = check_integrity(catalog, bundle.objects, merged_protection, plan.reclaim_ids)
    reconciliation = reconcile_push_records(catalog, plan, bundle.pushes)
    report = assemble_report(bundle, catalog, merged_protection, expiry, plan, integrity, reconciliation)
    report["run_id"] = run_id
    report["recorded_at"] = recorded_at

    # 复用分片的裁决记录逐字沿用上一版（内容等价；版本台账仍追加新运行事件）。
    merged_decisions = dict(plan.decisions)
    for shard_id in catalog.shards:
        if shard_id not in affected and shard_id in prev_decisions:
            merged_decisions[shard_id] = prev_decisions[shard_id]
    report["shard_decisions"] = merged_decisions
    report["_state"] = None  # 由 write_run_outputs 重新构建
    # 重新构建与合并裁决一致的 state。
    from .pipeline import build_state
    report["_state"] = build_state(bundle, report, plan, expiry)

    written = write_run_outputs(output_dir, report)

    ledger_path = Path(ledger_dir) if ledger_dir is not None else output_dir / "ledger"
    ledger = DecisionLedger(ledger_path)
    ledger_info = ledger.append_run(
        run_id=run_id,
        recorded_at=recorded_at,
        input_dir=str(bundle.input_dir),
        input_fingerprints=bundle.fingerprints,
        capacity_account=report["reclaim_plan"]["capacity_accounting"],
        decisions=merged_decisions,
        provenance=provenance,
    )
    report["ledger"] = {"dir": str(ledger_path), **ledger_info}
    write_json(output_dir / "run_report.json", report)

    reused_ids = sorted(sid for sid in catalog.shards if sid not in affected)
    inc_info = {
        "mode": "policy_delta",
        "run_id": run_id,
        "recorded_at": recorded_at,
        "based_on_state": str(prev_state_path),
        "policy_changes": diff,
        "rule_hit_detail": rule_hit_detail,
        "affected_shard_ids": sorted(affected),
        "recomputed_count": len(affected),
        "reused_shard_ids": reused_ids,
        "reused_count": len(reused_ids),
        "total_shard_count": len(catalog.shards),
        "provenance": provenance,
        "merged_summary": report["summary"],
        "written_files": [str(p) for p in written],
        "ledger": ledger_info,
    }
    write_json(output_dir / "incremental_report.json", inc_info)
    return {"report": report, "incremental": inc_info}


def run_policy_evolution_demo(data_root: Path | str, out_root: Path | str) -> dict[str, Any]:
    """需求 6 一键演示：v1 全量 -> 策略变更 v2 增量 -> v2 全量 -> 逐分片等价。"""
    data_root = Path(data_root)
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    v1_dir = data_root / "policy_evolution" / "v1"
    v2_dir = data_root / "policy_evolution" / "v2"
    if not v1_dir.is_dir() or not v2_dir.is_dir():
        raise FileNotFoundError(
            f"缺少策略演进样本目录 {v1_dir} / {v2_dir}，请先运行 generate"
        )

    shared_ledger = out_root / "ledger"
    r1 = run_pipeline(
        v1_dir, out_root / "run_v1", run_id="PE-V1", ledger_dir=shared_ledger
    )
    inc = run_incremental(
        v2_dir,
        out_root / "run_v2_incremental",
        out_root / "run_v1" / "state" / "analysis_state.json",
        run_id="PE-V2-INCREMENTAL",
        ledger_dir=shared_ledger,
    )
    full = run_pipeline(
        v2_dir,
        out_root / "run_v2_full",
        run_id="PE-V2-FULL",
        ledger_dir=out_root / "run_v2_full" / "ledger",
    )

    baseline_v2 = baseline_from_dir(v2_dir)
    cmp_inc_ref = compare_with_report(inc["report"], baseline_v2)
    cmp_full_ref = compare_with_report(full, baseline_v2)
    eq_direct = reports_equivalent(inc["report"], full)

    equivalence = {
        "incremental_vs_full": eq_direct,
        "incremental_vs_reference_baseline": {
            "match": cmp_inc_ref["match"],
            "compared_shards": cmp_inc_ref["compared_shards"],
            "mismatch_count": cmp_inc_ref["mismatch_count"],
            "first_mismatch": cmp_inc_ref["first_mismatch"],
        },
        "full_vs_reference_baseline": {
            "match": cmp_full_ref["match"],
            "compared_shards": cmp_full_ref["compared_shards"],
            "mismatch_count": cmp_full_ref["mismatch_count"],
            "first_mismatch": cmp_full_ref["first_mismatch"],
        },
    }
    write_json(out_root / "equivalence_report.json", equivalence)
    write_json(
        out_root / "run_v2_incremental" / "equivalence_vs_full.json", eq_direct
    )

    summary = {
        "schema": "heat-reclaim/policy-evolution-summary/v1",
        "v1_input": str(v1_dir),
        "v2_input": str(v2_dir),
        "incremental": {
            "mode": inc["incremental"]["mode"],
            "policy_changes": inc["incremental"].get("policy_changes"),
            "recomputed_count": inc["incremental"]["recomputed_count"],
            "reused_count": inc["incremental"]["reused_count"],
            "affected_shard_ids": inc["incremental"]["affected_shard_ids"],
        },
        "equivalence": equivalence,
        "v2_merged_summary": inc["report"]["summary"],
        "v2_full_summary": full["summary"],
        "all_consistent": eq_direct["match"]
        and cmp_inc_ref["match"]
        and cmp_full_ref["match"],
        "artifacts": {
            "v1_report": str(out_root / "run_v1" / "run_report.json"),
            "incremental_report": str(out_root / "run_v2_incremental" / "incremental_report.json"),
            "full_report": str(out_root / "run_v2_full" / "run_report.json"),
            "equivalence": str(out_root / "equivalence_report.json"),
            "shared_ledger": str(shared_ledger),
        },
    }
    write_json(out_root / "policy_evolution_summary.json", summary)
    return summary


def run_resubmit_demo(resubmit_root: Path | str, out_root: Path | str) -> dict[str, Any]:
    """需求 7 演示：同一会话两轮提交写入同一台账，新旧裁决以版本区分。"""
    resubmit_root = Path(resubmit_root)
    out_root = Path(out_root)
    out_root.mkdir(parents=True, exist_ok=True)
    ledger_dir = out_root / "ledger"
    r1 = run_pipeline(
        resubmit_root / "round1",
        out_root / "round1",
        run_id="RS-R1",
        ledger_dir=ledger_dir,
    )
    r2 = run_pipeline(
        resubmit_root / "round2",
        out_root / "round2",
        run_id="RS-R2",
        ledger_dir=ledger_dir,
    )
    ledger = DecisionLedger(ledger_dir)
    target = "RS-SESSION-1#p000"
    versions = ledger.shard_versions(target)
    check = {
        "schema": "heat-reclaim/resubmit-check/v1",
        "target_shard": target,
        "version_count": len(versions),
        "versions": [
            {
                "record_version": e["record_version"],
                "run_id": e["run_id"],
                "recorded_at": e["recorded_at"],
                "logical_time": e["logical_time"],
                "decision": e["decision"],
                "reason_code": e["reason_code"],
                "protection_source_ids": [
                    f"{s['kind']}:{s['source_id']}" + (f"@{s['version']}" if s.get("version") else "")
                    for s in e["protection_sources"]
                ],
            }
            for e in versions
        ],
        "round1_decision": r1["shard_decisions"][target]["decision"],
        "round2_decision": r2["shard_decisions"][target]["decision"],
        "history_preserved": len(versions) >= 2
        and versions[0]["decision"] == "reclaim"
        and versions[-1]["decision"] == "retain",
        "query_hint": f"python3 run.py ledger --ledger {ledger_dir} --shard {target}",
    }
    write_json(out_root / "resubmit_check.json", check)
    return check
