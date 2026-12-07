"""需求 8 验收自检：以生成器内嵌引用闭包与终止分片目录（独立基准）逐分片
核对可回收判定与保护来源；复现三类交叠样本与容量缺口分支；演示首个不一致
分片定位与冲突对象/策略定位。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .bundle import load_input_bundle
from .generator import DEFAULT_SEED, generate_all
from .incremental import run_policy_evolution_demo, run_resubmit_demo
from .integrity import check_integrity
from .io_utils import write_json
from .pipeline import analyze_bundle
from .reference import baseline_from_dir, compare_with_report

SCENARIO_DIRS = {
    "s1_object_overlap": "scenarios/s1_object_overlap",
    "s2_policy_session": "scenarios/s2_policy_session",
    "s3_cap_gap": "scenarios/s3_cap_gap",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def evaluate_scenario_checks(report: dict[str, Any], checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    decisions = report["shard_decisions"]
    plan = report["reclaim_plan"]
    expiry_all = {s["session_id"]: s for s in report["expired_sessions"]["all_sessions"]}
    expired_map = {s["session_id"]: s for s in report["expired_sessions"]["expired_sessions"]}

    for index, check in enumerate(checks):
        ctype = check["type"]
        ok = False
        detail = ""
        try:
            if ctype == "decision":
                actual = decisions[check["shard"]]["decision"]
                ok = actual == check["expect"]
                detail = f"expected {check['expect']}, actual {actual}"
            elif ctype == "source_contains":
                sources = decisions[check["shard"]]["protection_sources"]
                match = [
                    s for s in sources
                    if s["kind"] == check["kind"] and s["source_id"] == check["id"]
                    and ("version" not in check or s.get("version") == check.get("version"))
                ]
                ok = bool(match)
                detail = f"sources={[(s['kind'], s['source_id'], s.get('version')) for s in sources]}"
            elif ctype == "policy_version_on_shard":
                sources = decisions[check["shard"]]["protection_sources"]
                ok = any(
                    s["kind"] == "policy" and s["source_id"] == check["policy_id"]
                    and s.get("version") == check["version"]
                    for s in sources
                )
                detail = f"sources={[(s['source_id'], s.get('version')) for s in sources if s['kind']=='policy']}"
            elif ctype == "reclaim_ids_exact":
                actual = plan["reclaim_ids"]
                ok = actual == check["value"]
                detail = f"expected {check['value']}, actual {actual}"
            elif ctype == "session_disposition":
                actual = expiry_all[check["session"]]["disposition"]
                ok = actual == check["expect"]
                detail = f"expected {check['expect']}, actual {actual}"
            elif ctype == "blocked_shards_exact":
                session = expired_map[check["session"]]
                actual = [b["shard_id"] for b in session["blocked_shards"]]
                ok = actual == check["value"]
                detail = f"expected {check['value']}, actual {actual}"
            elif ctype == "accounting":
                actual = plan["capacity_accounting"].get(check["field"])
                ok = actual == check["expect"]
                detail = f"field {check['field']}: expected {check['expect']}, actual {actual}"
            elif ctype == "partition":
                bucket = plan["remaining_occupancy_partition"][check["bucket"]]
                ok = bucket["bytes"] == check["bytes"] and bucket["shard_count"] == check["count"]
                detail = f"bucket={bucket}"
            elif ctype == "disjoint_ok":
                actual = report["integrity_check"]["disjoint_check"]["strictly_disjoint"]
                ok = actual == check["expect"]
                detail = f"strictly_disjoint={actual}"
            elif ctype == "integrity_ok":
                actual = report["integrity_check"]["ok"]
                ok = actual == check["expect"]
                detail = f"integrity_ok={actual}"
            else:
                detail = f"未知检查类型 {ctype}"
        except KeyError as exc:
            detail = f"缺少键: {exc}"
        results.append({"index": index, "type": ctype, "ok": ok, "detail": detail, "check": check})
    return results


def _fault_injection(data_root: Path) -> dict[str, Any]:
    """注入一个裁决错误与一个越界回收，验证首个不一致/冲突能被定位。"""
    scenario_dir = data_root / "scenarios" / "s1_object_overlap"
    bundle = load_input_bundle(scenario_dir)
    good_report = analyze_bundle(bundle)
    baseline = baseline_from_dir(scenario_dir)

    # 故障 A：把同时被对象引用的 SC1-OLD#p002 错误裁成 reclaim。
    mutated = copy.deepcopy(good_report)
    target = "SC1-OLD#p002"
    mutated["shard_decisions"][target]["decision"] = "reclaim"
    mutated["shard_decisions"][target]["reason_code"] = "RECLAIM_EXPIRED_UNPROTECTED"
    cmp_fault = compare_with_report(mutated, baseline)
    locator_ok = (
        cmp_fault["first_mismatch"] is not None
        and cmp_fault["first_mismatch"]["shard_id"] == target
        and cmp_fault["first_mismatch"]["field"] == "decision"
    )

    # 故障 B：把 S2 中对象+策略双保护分片强行放入回收清单，检查冲突定位。
    s2_dir = data_root / "scenarios" / "s2_policy_session"
    s2_bundle = load_input_bundle(s2_dir)
    s2_report = analyze_bundle(s2_bundle)
    dual = "SC2-COVERED#p001"
    bad_reclaim = s2_report["reclaim_plan"]["reclaim_ids"] + [dual]
    from .catalog import normalize_catalog
    from .closure import build_protection

    catalog = normalize_catalog(s2_bundle.reports)
    protection = build_protection(catalog, s2_bundle.objects, s2_bundle.policies_doc)
    integrity = check_integrity(catalog, s2_bundle.objects, protection, bad_reclaim)
    located = [c for c in integrity["conflicts"] if c["shard_id"] == dual]
    conflict_ok = bool(located) and any(
        s["kind"] == "object" and s["source_id"] == "OBJ-S2-DUAL"
        for s in located[0]["protection_sources"]
    ) and any(
        s["kind"] == "policy" and s["source_id"] == "POL-S2-COVER" and s.get("version") == "v7"
        for s in located[0]["protection_sources"]
    )
    return {
        "mismatch_locator": {
            "injected_shard": target,
            "located_first_mismatch": cmp_fault["first_mismatch"],
            "capability_demonstrated": locator_ok,
        },
        "conflict_locator": {
            "injected_shard": dual,
            "conflicts": located,
            "capability_demonstrated": conflict_ok,
        },
    }


def run_verify(
    data_dir: Path | str = "data",
    work_dir: Path | str = "output/verify_work",
    report_path: Path | str = "output/verify_report.json",
    *,
    regenerate: bool = False,
) -> dict[str, Any]:
    data_root = Path(data_dir)
    work_root = Path(work_dir)
    report_file = Path(report_path)
    if regenerate or not (data_root / "GENERATED.json").is_file():
        generate_all(data_root, DEFAULT_SEED)
    work_root.mkdir(parents=True, exist_ok=True)
    report_file.parent.mkdir(parents=True, exist_ok=True)

    failures: list[str] = []
    datasets_report: dict[str, Any] = {}
    total_checks = 0
    passed_checks = 0

    def verify_dataset(name: str, rel_dir: str, scenario_checks_file: str | None) -> None:
        nonlocal total_checks, passed_checks
        directory = data_root / rel_dir
        bundle = load_input_bundle(directory)
        report = analyze_bundle(bundle)
        baseline = baseline_from_dir(directory)
        cmp_result = compare_with_report(report, baseline)

        embedded = None
        expectations_path = directory / "expectations.json"
        if expectations_path.is_file():
            embedded = read_json_safe(expectations_path)
            embedded_baseline = embedded.get("baseline_closure_and_catalog") if embedded else None
            from .io_utils import canonical_json_bytes

            embedded_matches = (
                canonical_json_bytes(embedded_baseline) == canonical_json_bytes(baseline)
            )
        else:
            embedded_matches = None

        check_results: list[dict[str, Any]] = []
        if scenario_checks_file:
            checks_doc = read_json_safe(directory / scenario_checks_file)
            checks = checks_doc.get("checks", []) if checks_doc else []
            check_results = evaluate_scenario_checks(report, checks)
            for result in check_results:
                total_checks += 1
                if result["ok"]:
                    passed_checks += 1
                else:
                    failures.append(
                        f"[{name}] 检查#{result['index']} {result['type']} 失败：{result['detail']}"
                    )

        datasets_report[name] = {
            "input_dir": str(directory),
            "baseline_compare": cmp_result,
            "embedded_expectations_match_reference": embedded_matches,
            "scenario_check_total": len(check_results),
            "scenario_check_passed": sum(1 for r in check_results if r["ok"]),
            "scenario_checks": check_results,
            "summary": report["summary"],
        }
        if not cmp_result["match"]:
            failures.append(
                f"[{name}] 流水线与独立基准不一致，首个分片：{cmp_result['first_mismatch']}"
            )
        if embedded_matches is False:
            failures.append(f"[{name}] 生成器内嵌基准与重算基准不一致")

    verify_dataset("main_sample", "sample", None)
    for name, rel in SCENARIO_DIRS.items():
        verify_dataset(name, rel, "scenario_checks.json")

    # 开篇要求：判定结果可与既有推送记录对账（主样本内置 4 匹配 / 1 漂移 /
    # 1 条历史回收推送含 2 个现已受保护的冲突分片）。
    main_report = analyze_bundle(load_input_bundle(data_root / "sample"))
    rec = main_report["reconciliation"]
    reconciliation_checks = [
        {
            "name": "session_report_matched_count",
            "ok": rec["matched_count"] == 4,
            "expected": 4, "actual": rec["matched_count"],
        },
        {
            "name": "session_report_drift_count",
            "ok": rec["drift_count"] == 1,
            "expected": 1, "actual": rec["drift_count"],
        },
        {
            "name": "stale_reclaim_push_conflict_pushes",
            "ok": rec["push_conflict_count"] == 1,
            "expected": 1, "actual": rec["push_conflict_count"],
        },
        {
            "name": "conflicting_shard_count",
            "ok": rec["conflicting_shard_count"] == 2,
            "expected": 2, "actual": rec["conflicting_shard_count"],
        },
        {
            "name": "conflicting_shards_located",
            "ok": {
                e["conflicting_shards"][i]["shard_id"]
                for e in rec["entries"] if e["kind"] == "reclaim_plan"
                for i in range(len(e.get("conflicting_shards", [])))
            } == {
                "HS-20261020-ST02-A#p002",
                "HS-20261105-ST05-A#p001",
            },
            "expected": ["HS-20261020-ST02-A#p002", "HS-20261105-ST05-A#p001"],
            "actual": [
                c["shard_id"]
                for e in rec["entries"] if e["kind"] == "reclaim_plan"
                for c in e.get("conflicting_shards", [])
            ],
        },
    ]
    for check in reconciliation_checks:
        if not check["ok"]:
            failures.append(f"[main_reconciliation] {check['name']} 失败：{check.get('actual')}")

    # 需求 6：策略演进增量等价（在 verify_work 内独立复现）。
    policy_summary = run_policy_evolution_demo(data_root, work_root / "policy_evolution")
    if not policy_summary["all_consistent"]:
        failures.append("策略变更增量合并结果与整体重算/基准不一致，详见 equivalence_report.json")

    # 需求 7：同会话再次提交的版本化裁决。
    resubmit_check = run_resubmit_demo(data_root / "resubmit", work_root / "resubmit")
    if not resubmit_check["history_preserved"]:
        failures.append("重新提交台账版本化核对失败：旧裁决未保留或新旧裁决未区分")

    # 需求 8：首个不一致分片与冲突定位能力（故障注入）。
    fault = _fault_injection(data_root)
    if not fault["mismatch_locator"]["capability_demonstrated"]:
        failures.append("首个不一致分片定位能力未通过故障注入验证")
    if not fault["conflict_locator"]["capability_demonstrated"]:
        failures.append("冲突分片对象/策略定位能力未通过故障注入验证")

    overall = not failures
    report = {
        "schema": "heat-reclaim/verify-report/v1",
        "generated_at": _now(),
        "seed": DEFAULT_SEED,
        "overall_pass": overall,
        "checks_total": total_checks,
        "checks_passed": passed_checks,
        "dataset_count": len(datasets_report),
        "datasets": datasets_report,
        "reconciliation_checks": reconciliation_checks,
        "policy_evolution": {
            "all_consistent": policy_summary["all_consistent"],
            "recomputed_count": policy_summary["incremental"]["recomputed_count"],
            "reused_count": policy_summary["incremental"]["reused_count"],
            "equivalence": policy_summary["equivalence"],
            "artifacts": policy_summary["artifacts"],
        },
        "resubmit": resubmit_check,
        "fault_injection": fault,
        "failures": failures,
        "next_commands": [
            "python3 run.py run --input data/sample --output output/sample",
            "python3 -m unittest discover -s tests -v",
            "bash scripts/run_demo.sh",
        ],
    }
    write_json(report_file, report)
    return report


def read_json_safe(path: Path) -> dict[str, Any] | None:
    from .io_utils import read_json

    try:
        return read_json(path)
    except Exception:
        return None


def format_console(report: dict[str, Any]) -> str:
    lines = ["=" * 72, "换热分片回收裁决 — 验收自检", "=" * 72]
    for name, data in report["datasets"].items():
        cmp = data["baseline_compare"]
        lines.append(
            f"[{'PASS' if cmp['match'] else 'FAIL'}] {name}: "
            f"逐分片比对 {cmp['compared_shards']} 个分片，差异 {cmp['mismatch_count']}；"
            f"场景断言 {data['scenario_check_passed']}/{data['scenario_check_total']}"
        )
        if not cmp["match"] and cmp["first_mismatch"]:
            fm = cmp["first_mismatch"]
            lines.append(f"      首个不一致：{fm.get('shard_id')} @ {fm.get('field')} — {fm.get('reason')}")
    pe = report["policy_evolution"]
    lines.append(
        f"[{'PASS' if pe['all_consistent'] else 'FAIL'}] 策略增量："
        f"重算 {pe['recomputed_count']} 分片 / 复用 {pe['reused_count']} 分片，"
        f"增量↔全量一致={pe['equivalence']['incremental_vs_full']['match']}"
    )
    rs = report["resubmit"]
    lines.append(
        f"[{'PASS' if rs['history_preserved'] else 'FAIL'}] 版本台账："
        f"{rs['target_shard']} 共 {rs['version_count']} 个版本，"
        f"R1={rs['round1_decision']} → R2={rs['round2_decision']}"
    )
    fi = report["fault_injection"]
    lines.append(
        f"[{'PASS' if fi['mismatch_locator']['capability_demonstrated'] else 'FAIL'}] "
        f"首个不一致定位：注入 {fi['mismatch_locator']['injected_shard']}，"
        f"定位到 {fi['mismatch_locator']['located_first_mismatch']['shard_id']}."
        f"{fi['mismatch_locator']['located_first_mismatch']['field']}"
    )
    lines.append(
        f"[{'PASS' if fi['conflict_locator']['capability_demonstrated'] else 'FAIL'}] "
        f"冲突定位：{fi['conflict_locator']['injected_shard']} 同时定位到对象与策略来源"
    )
    lines.append("-" * 72)
    lines.append(f"场景断言合计：{report['checks_passed']}/{report['checks_total']} 通过")
    if report["failures"]:
        lines.append("失败项：")
        lines.extend(f"  - {f}" for f in report["failures"])
    else:
        lines.append("总体结论：ALL CHECKS PASSED")
    lines.append("详细报告：见 verify 命令 --report 指定路径（默认 output/verify_report.json）")
    return "\n".join(lines)
