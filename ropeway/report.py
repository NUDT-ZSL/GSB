"""Disk-based acceptance verification and Markdown report generation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .util import dump_json, load_json, read_jsonl, sha256_file


def _check(checks: list[dict[str, Any]], name: str, ok: bool, detail: str = "") -> bool:
    checks.append({"name": name, "ok": bool(ok), "detail": detail})
    return bool(ok)


def verify_outputs(out_dir: str | Path, gen_dir: str | Path | None = None) -> dict[str, Any]:
    out = Path(out_dir)
    gen = Path(gen_dir) if gen_dir else out / "generated"
    kernel = out / "kernel"
    cases = out / "cases"
    checks: list[dict[str, Any]] = []

    manifest_path = out / "run_manifest.json"
    run_manifest = load_json(manifest_path) if manifest_path.exists() else {}
    _check(checks, "run_manifest_exists", bool(run_manifest), str(manifest_path))

    # Input integrity (recompute hashes from the generated directory).
    seed_manifest_path = gen / "seed_manifest.json"
    if seed_manifest_path.exists():
        seed_manifest = load_json(seed_manifest_path)
        hash_rows = []
        hash_ok = True
        for filename, rec in seed_manifest["files"].items():
            actual = sha256_file(gen / filename)
            ok = actual == rec["sha256"]
            hash_ok = hash_ok and ok
            hash_rows.append(f"{filename}:{'ok' if ok else 'BAD'}")
        _check(checks, "generated_inputs_sha256", hash_ok, "; ".join(hash_rows))
    else:
        _check(checks, "generated_inputs_sha256", False, f"missing {seed_manifest_path}")

    validation = load_json(kernel / "config_validation.json")
    _check(checks, "chosen_shard_config_valid", validation.get("ok") is True,
           f"offenders={validation.get('offender_count')}")

    rejection = load_json(kernel / "invalid_config_rejection.json")
    codes = set(rejection.get("business_code_summary", []))
    rejection_ok = (
        rejection.get("ok") is False
        and rejection.get("offender_count", 0) >= 2
        and {"E_SHARD_INDEX_NOT_CLOSED", "E_SHARD_RANGE_OUT_OF_BOUNDS"} <= codes
    )
    _check(checks, "invalid_config_rejected_with_business_codes", rejection_ok,
           f"primary={rejection.get('primary_code')} codes={sorted(codes)} "
           f"offenders={rejection.get('offender_count')}")

    mapping = load_json(kernel / "shard_mapping.json")
    geometry_ok = all(
        s["axis_start"] >= 0 and s["axis_end"] <= s["axis_total"]
        and s["axis_end"] > s["axis_start"] and s["slice_elems"] > 0
        for s in mapping.get("shards", [])
    )
    _check(checks, "shard_mapping_30_and_geometry_closed",
           mapping.get("shard_count") == 30 and geometry_ok,
           f"shard_count={mapping.get('shard_count')}")

    granularity = load_json(kernel / "granularity_evaluation.json")
    selected_tp = granularity.get("selected_tp_size")
    chosen_cand = next((c for c in granularity["candidates"]
                        if c["tp_size"] == selected_tp), None)
    tp4 = next(c for c in granularity["candidates"] if c["tp_size"] == 4)
    gran_ok = (
        selected_tp == mapping.get("tp_size") == 2
        and chosen_cand is not None
        and chosen_cand["within_round_budget"]
        and chosen_cand["metrics"]["round_slots_per_step"] == 60
        and not tp4["within_round_budget"]
        and bool(granularity.get("selection_reason"))
    )
    _check(checks, "granularity_choice_within_round_budget", gran_ok,
           f"selected_tp={selected_tp} budget={granularity.get('budget_slots')} "
           f"slots={[c['metrics']['round_slots_per_step'] for c in granularity['candidates']]}")

    comm_plan = load_json(kernel / "comm_plan.json")
    edge_nodes = set()
    for phase in comm_plan.get("step_schedule", []):
        for round_rec in phase["rounds"]:
            for pair in round_rec["send_receive_pairs"]:
                edge_nodes.add(pair["source_node"])
                edge_nodes.add(pair["target_node"])
    ledger_nodes = {n["node_id"] for n in load_json(gen / "nodes.json")["nodes"]}
    comm_ok = (
        comm_plan["metrics"]["round_slots_per_step"] == 60
        and comm_plan["metrics"]["edge_count_per_step"] == 140
        and edge_nodes <= ledger_nodes
        and len(comm_plan["gradient_reduce_groups"]) == 10
        and len(comm_plan["parameter_broadcast_groups"]) == 10
    )
    _check(checks, "comm_plan_pairs_groups_and_metrics", comm_ok,
           f"edges_nodes={len(edge_nodes)} reduce_groups="
           f"{len(comm_plan['gradient_reduce_groups'])} slots="
           f"{comm_plan['metrics']['round_slots_per_step']}")

    ref_check = load_json(kernel / "reference_check.json")
    _check(checks, "reference_calculator_per_sample_match",
           ref_check.get("check_passed") is True
           and ref_check.get("divergence_count") == 0
           and ref_check.get("first_divergence") is None,
           f"compared={ref_check.get('compared_sample_count')} "
           f"matched={ref_check.get('matched_sample_count')} "
           f"categories={ref_check.get('category_counts')}")

    interval_check = load_json(kernel / "shard_interval_reference_check.json")
    _check(checks, "reference_shard_intervals_match",
           interval_check.get("passed") is True and interval_check.get("mismatch_count") == 0,
           f"shards={interval_check.get('shard_count')}")

    detector = load_json(kernel / "divergence_detector_selftest.json")
    detector_ok = all(item.get("detected") for item in detector.values())
    _check(checks, "divergence_detector_catches_injected_faults", detector_ok,
           json.dumps({k: v.get("detected_category") for k, v in detector.items()},
                      ensure_ascii=False))

    ledger_rows = read_jsonl(kernel / "consumption_ledger.jsonl")
    ledger_ids = [r["event_id"] for r in ledger_rows]
    _check(checks, "consumption_ledger_144_unique_bindings",
           len(ledger_rows) == 144 and len(set(ledger_ids)) == 144,
           f"rows={len(ledger_rows)} unique={len(set(ledger_ids))}")

    # Case: mid accumulation.
    mid_dir = cases / "mid_accumulation"
    mid_bound = load_json(mid_dir / "lower_bound.json")
    mid_align = load_json(mid_dir / "resume_alignment.json")
    mid_audit = load_json(mid_dir / "checkpoint_audit.json")
    mid_ok = (
        not mid_bound["invariants"]
        and mid_bound["global_step_lower_bound"] == 1
        and mid_bound["last_committed_step_index"] == 0
        and mid_align["aligned"] is True
        and mid_align["mismatch_shard_count"] == 0
        and mid_audit["all_resumable"] is True
        and mid_audit["resumable_count"] == 30
    )
    _check(checks, "case_mid_accumulation_bound_audit_alignment", mid_ok,
           f"global_step_lb={mid_bound.get('global_step_lower_bound')} "
           f"max_diff={mid_align.get('max_abs_value_diff')} "
           f"audit_resumable={mid_audit.get('resumable_count')}")
    mid_emergency_files = list((mid_dir / "checkpoints" / "emergency").glob("*.json"))
    mid_durable_files = list((mid_dir / "checkpoints" / "durable").glob("step_*/*.json"))
    _check(checks, "mid_case_checkpoint_files_on_disk",
           len(mid_emergency_files) == 30 and len(mid_durable_files) == 90,
           f"emergency={len(mid_emergency_files)} durable_versioned={len(mid_durable_files)}")

    # Case: backfill crossing step boundary.
    bf_dir = cases / "backfill_cross_step"
    ingestion = load_json(bf_dir / "ingestion_report.json")
    bf_align = load_json(bf_dir / "resume_alignment.json")
    bf_ok = (
        ingestion["acceptance_invariant"] is True
        and ingestion["bf_cross_crosses_step_boundary"] is True
        and ingestion["bf_cross_step_indices"] == [0, 1]
        and ingestion["duplicate_repush_probe"]["invariant_holds"] is True
        and ingestion["conflicting_step_claim_probe"]["invariant_holds"] is True
        and bf_align["aligned"] is True
    )
    _check(checks, "case_backfill_cross_step_no_duplicate", bf_ok,
           f"BF-CROSS steps={ingestion.get('bf_cross_step_indices')} "
           f"conflicting_refusals="
           f"{ingestion['conflicting_step_claim_probe']['refused_claims']}/"
           f"{ingestion['conflicting_step_claim_probe']['probed_records']} "
           f"alignment={bf_align.get('aligned')}")

    # Case: node migration.
    mig_dir = cases / "node_migration"
    mig_align = load_json(mig_dir / "resume_alignment.json")
    plan02 = load_json(mig_dir / "recovery_plan_PRE-02.json")
    plan03 = load_json(mig_dir / "recovery_plan_PRE-03.json")
    final_spares = mig_align.get("final_placement", [])
    expected_p02 = {s["shard_id"] for s in mapping["shards"]
                    if s["owner_node"] == "node-w03"}
    expected_p03 = {s["shard_id"] for s in mapping["shards"]
                    if s["owner_node"] == "node-w05"}
    mig_ok = (
        mig_align["aligned"] is True
        and mig_align["mismatch_shard_count"] == 0
        and mig_align["total_migrated_shard_reloads"] == 10
        and set(plan02["membership_diff"]["migrated_shard_ids"]) == expected_p02
        and set(plan03["membership_diff"]["migrated_shard_ids"]) == expected_p03
        and len(expected_p02) == 5 and len(expected_p03) == 5
        and all(a["status"] == "ready_to_reload" for a in plan02["reload_actions"])
        and all(a["status"] == "ready_to_reload" for a in plan03["reload_actions"])
        and len(final_spares) == 10
    )
    _check(checks, "case_node_migration_selective_reload_alignment", mig_ok,
           f"reloads={mig_align.get('total_migrated_shard_reloads')} "
           f"max_diff={mig_align.get('max_abs_value_diff')} "
           f"p02_migrated={len(plan02['membership_diff']['migrated_shard_ids'])} "
           f"p03_migrated={len(plan03['membership_diff']['migrated_shard_ids'])} "
           f"spare_placements={len(final_spares)}")

    # Case: checkpoint audit tamper detection.
    audit_case = cases / "checkpoint_audit"
    audit_checks_doc = load_json(audit_case / "case_checks.json")
    audit_wrapper = load_json(audit_case / "checkpoint_audit.json")
    tampered = audit_wrapper["tampered_audit"]
    flagged_codes = {
        entry["shard_id"]: {f["code"] for f in entry.get("findings", [])}
        for entry in tampered["non_resumable_checkpoints"]
    }
    audit_ok = (
        audit_checks_doc.get("audit_expectations_met") is True
        and audit_wrapper["healthy_audit"]["all_resumable"] is True
        and BizCode_member(flagged_codes, "vision.stem.conv.weight.tp0.dp0",
                           "E_CHECKPOINT_MISSING")
        and BizCode_member(flagged_codes, "vision.block1.attn.qkv.weight.tp1.dp1",
                           "E_CHECKPOINT_POSITION_BEYOND_CONSUMED")
        and BizCode_member(flagged_codes, "head.cls.weight.tp0.dp2",
                           "E_CHECKPOINT_CHECKSUM_MISMATCH")
        and BizCode_member(flagged_codes, "temporal.gru.weight_ih.tp1.dp0",
                           "E_CHECKPOINT_GROUP_MEMBERS_MISSING")
    )
    _check(checks, "case_checkpoint_audit_flags_bad_shards", audit_ok,
           f"non_resumable={tampered['non_resumable_count']} flagged={flagged_codes}")

    passed = all(c["ok"] for c in checks)
    report = {
        "schema": "ropeway.verification_report.v1",
        "passed": passed,
        "check_count": len(checks),
        "passed_count": sum(1 for c in checks if c["ok"]),
        "checks": checks,
        "run_manifest_cases": run_manifest.get("cases", []),
    }
    dump_json(out / "verification_report.json", report)
    write_markdown_report(out / "verification_report.md", report, run_manifest)
    return report


def BizCode_member(flagged: dict[str, set[str]], shard_id: str, code: str) -> bool:
    return code in flagged.get(shard_id, set())


def write_markdown_report(path: str | Path, report: dict[str, Any],
                         run_manifest: dict[str, Any]) -> None:
    lines: list[str] = []
    lines.append("# 索道编排内核验收报告")
    lines.append("")
    lines.append(f"- 总体结论: **{'PASS' if report['passed'] else 'FAIL'}** "
                 f"({report['passed_count']}/{report['check_count']} 项检查通过)")
    lines.append(f"- 固定种子: `{run_manifest.get('seed')}`")
    lines.append(f"- 选定切分粒度: `tp_size={run_manifest.get('selected_tp_size')}` "
                 f"(通信轮次预算 `{run_manifest.get('budget_slots')}` round slots/step)")
    lines.append(f"- 分片总数: `{run_manifest.get('shard_count')}`; "
                 f"参考计算器逐样本核对: "
                 f"`{'0 分歧' if run_manifest.get('reference_check_passed') else '存在分歧'}`")
    lines.append("")
    lines.append("## 检查项")
    lines.append("")
    lines.append("| 检查 | 结果 | 细节 |")
    lines.append("| --- | --- | --- |")
    for check in report["checks"]:
        detail = str(check["detail"]).replace("|", "\\|")
        if len(detail) > 160:
            detail = detail[:157] + "..."
        lines.append(f"| {check['name']} | {'✅' if check['ok'] else '❌'} | {detail} |")
    lines.append("")
    lines.append("## 验收案例")
    lines.append("")
    lines.append("| 案例 | 关键结果 |")
    lines.append("| --- | --- |")
    for case in run_manifest.get("cases", []):
        if case["name"] == "mid_accumulation":
            detail = (f"续训全局步下界={1}（不回退已提交步0）；"
                      f"恢复后状态对齐={case['alignment_aligned']}；"
                      f"紧急检查点可续训={case['audit_all_resumable']}")
        elif case["name"] == "backfill_cross_step":
            detail = (f"BF-CROSS 跨越 optimizer 步 {case.get('bf_cross_steps')}；"
                      f"补传重投去重={case['ingestion_acceptance']}；"
                      f"状态对齐={case['alignment_aligned']}")
        elif case["name"] == "node_migration":
            detail = (f"两次抢占共迁移重载 {case.get('migration_reload_count')} 个分片；"
                      f"恢复可行={case.get('recovery_feasible')}；"
                      f"状态对齐={case['alignment_aligned']}")
        else:
            detail = (f"健康检查点全部可续训；篡改/缺失/位点错乱分片全部按业务码标记；"
                      f"期望命中={case.get('audit_expectations_met')}")
        lines.append(f"| `{case['name']}` | {detail} |")
    lines.append("")
    lines.append("## 产物索引")
    lines.append("")
    lines.append("- 生成输入: `outputs/generated/`（事件流、补传片段、抢占序列、参数、台账、分片配置）")
    lines.append("- 规划产物: `outputs/kernel/`（分片映射、通信计划、粒度评估、重排计划、账本、参考核对）")
    lines.append("- 案例产物: `outputs/cases/<case>/`（下界、检查点、审计、恢复计划、重算闭包、对齐报告）")
    lines.append("- 机读报告: `outputs/verification_report.json`")
    lines.append("")
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
