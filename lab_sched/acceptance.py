"""端到端流水线与验收核对（被 ``run.py`` / CLI 与单元测试共用）。"""

from __future__ import annotations

import pathlib
import tempfile
from typing import Any

from .compare import compare_traces, fault_inject_trace
from .generator import DEFAULT_SEED, generate
from .incremental import all_change_events, incremental_recompute
from .model import canonical_json
from .normalize import normalize_raw
from .reference import run_reference
from .reports import (
    write_acceptance_report,
    write_generated_inputs,
    write_incremental_report,
    write_normalization_report,
    write_quota_report,
    write_reference_report,
    write_schedule_report,
)
from .storage import Store


def detect_boundaries(result: Any) -> dict[str, Any]:
    """从主流程 trace 中核验两类脚本锚点边界是否被真实覆盖。"""
    findings: list[dict[str, Any]] = []
    records_by_task: dict[str, list[dict[str, Any]]] = {}
    for rec in result.records:
        records_by_task.setdefault(rec["task_id"], []).append(rec)
    final = result.task_final
    cp_by_time = {cp["time"]: cp for cp in result.checkpoints}

    def rec_at(task_id: str, t: int) -> dict[str, Any] | None:
        return next((r for r in records_by_task.get(task_id, []) if r["time"] == t), None)

    # 边界一：t=45 容量恰好不足（3 个同优先级同刻任务 vs 2 个 MS 空闲槽）
    a45 = {tid: next((r for r in records_by_task.get(tid, []) if r["time"] == 45), None)
           for tid in ("T-A01", "T-A02", "T-A03")}
    exact_ok = (
        a45["T-A01"] and a45["T-A01"]["decision"] == "admit"
        and final["T-A01"]["admit_time"] == 45 and final["T-A01"]["instrument_id"] == "INST-MS-A"
        and final["T-A02"]["admit_time"] == 45 and final["T-A02"]["instrument_id"] == "INST-MS-A"
        and a45["T-A03"] and a45["T-A03"]["decision"] == "queue"
        and a45["T-A03"]["waited"] == 0 and "no_free_slot:CAP-MS" in a45["T-A03"]["reason"]
        and final["T-A03"]["admit_time"] == 55
        and final["T-A03"]["instrument_id"] == "INST-MS-B"
        and any(rel.get("job_id") == "BASE-MS-B1"
                for rel in cp_by_time.get(55, {}).get("baseline_released", []))
    )
    findings.append({
        "name": "容量恰好不足（t=45，3 任务 / 2 槽）",
        "time": 45,
        "matched": bool(exact_ok),
        "evidence": (
            f"T-A01->{final['T-A01']['instrument_id']}@45, "
            f"T-A02->{final['T-A02']['instrument_id']}@45, "
            f"T-A03 排队(rank_no={a45['T-A03']['rank_no'] if a45['T-A03'] else '?'}, "
            f"轮后位置={a45['T-A03']['queue_position'] if a45['T-A03'] else '?'})，"
            f"t=55 BASE-MS-B1 完成释放 INST-MS-B 槽位，T-A03 当轮准入 "
            f"{final['T-A03']['instrument_id']}（等待 {final['T-A03']['wait_min']} 分钟）"
        ),
    })

    # 边界二：同优先级等待时长接近（t=125 GC 竞争组：G04 等待 7 vs G05 等待 6，差 1 分钟）。
    # 全局队列还含跨能力的 T-Q03，故在同一能力(CAP-GC)竞争组内核验相对次序与槽位归属。
    g125 = {tid: rec_at(tid, 125) for tid in ("T-G04", "T-G05", "T-G03")}
    cp125 = cp_by_time.get(125, {})
    close_ok = (
        g125["T-G04"] and g125["T-G04"]["decision"] == "admit"
        and g125["T-G04"]["waited"] == 7
        and final["T-G04"]["instrument_id"] == "INST-GC-B" and final["T-G04"]["admit_time"] == 125
        and g125["T-G05"] and g125["T-G05"]["decision"] == "queue" and g125["T-G05"]["waited"] == 6
        and g125["T-G04"]["priority_level"] == g125["T-G05"]["priority_level"] == 2
        and abs(g125["T-G04"]["waited"] - g125["T-G05"]["waited"]) == 1
        and g125["T-G04"]["rank_no"] < g125["T-G05"]["rank_no"]
        and "no_free_slot:CAP-GC" in g125["T-G05"]["reason"]
        and g125["T-G03"] and g125["T-G03"]["priority_level"] == 1
        and any(rel.get("job_id") == "BASE-GC-B1"
                for rel in cp125.get("baseline_released", []))
    )
    findings.append({
        "name": "同优先级等待时长接近（t=125，等待 7′ vs 6′，1 个释放槽）",
        "time": 125,
        "matched": bool(close_ok),
        "evidence": (
            f"t=125 BASE-GC-B1 释放 INST-GC-B 唯一空闲槽；GC 组内 T-G04(P2,waited=7,rank="
            f"{g125['T-G04']['rank_no'] if g125['T-G04'] else '?'}) 凭更长等待准入 "
            f"{final['T-G04']['instrument_id']}；T-G05(P2,waited=6,rank="
            f"{g125['T-G05']['rank_no'] if g125['T-G05'] else '?'}) 因槽满排队；"
            f"T-G03(P3,waited=25) 优先级更低；全局队列同刻还含跨能力任务 T-Q03"
        ),
    })

    # 通用扫描：额外发现“本轮候选数 > 可用槽位且按规则截断”的轮次
    rounds: dict[int, list[dict[str, Any]]] = {}
    for rec in result.records:
        rounds.setdefault(rec["time"], []).append(rec)
    shortage_rounds = []
    for t, rows in sorted(rounds.items()):
        admits = [r for r in rows if r["decision"] == "admit"]
        queues = [r for r in rows if r["decision"] == "queue"]
        if queues and admits:
            shortage_rounds.append({"time": t, "admitted": [r["task_id"] for r in admits],
                                    "queued": [r["task_id"] for r in queues]})
    return {"findings": findings, "shortage_rounds": shortage_rounds}


def run_pipeline(seed: int = DEFAULT_SEED, out_dir: str | pathlib.Path = "outputs",
                 db_path: str | pathlib.Path | None = None,
                 persist: bool = True) -> dict[str, Any]:
    out = pathlib.Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if db_path is None:
        db_path = out / "lab_scheduler.db"
    db_path = pathlib.Path(db_path)

    checks: list[dict[str, Any]] = []

    def add_check(name: str, passed: bool, detail: str = "") -> bool:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})
        return bool(passed)

    # 1) 确定性生成 + 落盘原始样本
    raw = generate(seed)
    generated_path = write_generated_inputs(out, raw)

    # 2) 独立重建一致性（同种子再次生成必须逐字节同构）
    raw_again = generate(seed)
    rebuild_equal = canonical_json(raw.to_dict()) == canonical_json(raw_again.to_dict())
    add_check("固定种子确定性生成（两次生成完全一致）", rebuild_equal,
              f"seed={seed}，任务 {len(raw.tasks)}，事件 {len(raw.events)}")

    # 3) 解析与归一
    norm = normalize_raw(raw)
    bundle = norm.bundle
    schema_versions = {s.schema_version for s in bundle.quota_specs}
    diffs_have_sources = all(
        d["from_version"].get("schema_version") is not None
        and d["to_version"].get("schema_version") is not None
        and d["from_version"].get("raw_path") and d["to_version"].get("raw_path")
        for d in norm.diffs
    )
    spot_checks = {
        "QD-RC-R1#W1": 120,   # 2.0 hour
        "QD-RC-R2#W1": 180,   # 180 minute
        "QD-RC-R3#W1": 360,   # 6.0 hour
        "QD-RA-R1#W1": 900,   # 15.0 hour
        "QD-RM-R1#W1": 720,   # 720 min
    }
    spec_limit = {s.spec_id: s.limit_min for s in bundle.quota_specs}
    conversion_ok = all(spec_limit.get(k) == v for k, v in spot_checks.items())
    norm_ok = (schema_versions == {1, 2, 3} and len(norm.field_mappings) >= 30
               and len(norm.diffs) >= 8 and diffs_have_sources and conversion_ok)
    add_check("三 schema 配额归一/字段映射/跨版本差异", norm_ok,
              f"schema 版本={sorted(schema_versions)}，映射行={len(norm.field_mappings)}，"
              f"差异条={len(norm.diffs)}，单位换算抽查={'通过' if conversion_ok else '失败'}")
    norm_paths = write_normalization_report(out, norm)

    # 4) 主流程调度 + SQLite 持久化
    store = Store.open_fresh(db_path) if persist else None
    try:
        if store is not None:
            store.set_meta("seed", str(seed))
            store.set_meta("run_id", "main")

        from .engine import Scheduler
        main_sim = Scheduler(bundle, norm=norm, run_id="main", mode="main")
        main_result = main_sim.run()
        if store is not None:
            store.persist_run(main_result, bundle=bundle, norm=norm)

        # 5) 独立参考排队器（同一 bundle）
        ref_payload = run_reference(bundle)
        ref_trace = ref_payload["trace"]
        main_trace = main_result.trace_view()
        comparison = compare_traces(main_trace, ref_trace, "main", "reference")
        comparison["_main_order"] = main_trace["admission_order"]
        comparison["_ref_order"] = ref_trace["admission_order"]
        add_check("独立参考排队器逐任务逐时刻核对（裁决/队列/账目/顺序）",
                  comparison["matched"],
                  f"比较点 {comparison['compared_points']}，差异 {comparison['mismatch_count']}，"
                  f"检查点 {comparison['checkpoint_count_a']}，任务 {comparison['task_count_a']}")

        # 5b) 参考器从种子独立重建输入并复跑，与主流程一致
        rebuilt_norm = normalize_raw(generate(seed))
        ref_rebuilt = run_reference(rebuilt_norm.bundle)["trace"]
        rebuild_ref_compare = compare_traces(main_trace, ref_rebuilt, "main", "reference-rebuilt")
        add_check("同种子由参考排队器重建完全相同输入并得到相同裁决",
                  rebuild_equal and rebuild_ref_compare["matched"],
                  f"重建事件 {len(rebuilt_norm.bundle.events)}，"
                  f"复跑比对差异 {rebuild_ref_compare['mismatch_count']}")

        # 6) 边界检测
        boundary = detect_boundaries(main_result)
        for finding in boundary["findings"]:
            add_check(f"边界覆盖：{finding['name']}", finding["matched"], finding["evidence"])
        schedule_paths = write_schedule_report(out, main_result, boundary)

        # 7) 配额账目报告
        key_times = sorted({45, 56, 60, 95, 96, 125, 130, 150, 170, 180}
                           | {cp["time"] for cp in main_result.checkpoints if cp["time"] <= 210})
        quota_paths = write_quota_report(out, main_result, key_times)

        # 8) 增量重算（对所有容量/配额变更事件）
        outcomes = []
        for event in all_change_events(bundle):
            outcome = incremental_recompute(bundle, norm, event, main_result)
            outcomes.append(outcome)
            if store is not None:
                store.persist_recompute("main", outcome)

        inc_all_ok = all(
            o["suffix_equality"]["matched"]
            and o["closure_completeness"]["matched"]
            and o["merged_ledger"]["matched"]
            for o in outcomes
        )
        add_check(f"增量重算 vs 全量重算（{len(outcomes)} 个变更事件，闭包+后缀+账目）",
                  inc_all_ok,
                  "；".join(
                      f"#{o['event_seq']}({o['kind']}@t{o['time']}):"
                      f"后缀{'✓' if o['suffix_equality']['matched'] else '✗'}/"
                      f"闭包{'✓' if o['closure_completeness']['matched'] else '✗'}/"
                      f"账目{'✓' if o['merged_ledger']['matched'] else '✗'}"
                      for o in outcomes if not (
                          o["suffix_equality"]["matched"]
                          and o["closure_completeness"]["matched"]
                          and o["merged_ledger"]["matched"])) or
                  f"{len(outcomes)} 个场景全部一致")

        # 8b) 主变更场景必须产生可观测的前后差异（证明场景有效）
        cap60 = next(o for o in outcomes if o["event_seq"] == next(
            e.seq for e in bundle.events if e.kind == "capacity_change" and e.time == 60))
        quota95 = next(o for o in outcomes if o["event_seq"] == next(
            e.seq for e in bundle.events if e.kind == "quota_decl" and e.data.get("doc_id") == "QD-RC-R3"))
        cap_change_ok = any(c["task_id"] == "T-B01" for c in cap60["before_after"]["changed_closure_tasks"])
        quota_change_ok = any(c["task_id"] == "T-Q02" for c in quota95["before_after"]["changed_closure_tasks"])
        add_check("主变更场景前后对比可观测（扩容提前准入 / 配额上调放行）",
                  cap_change_ok and quota_change_ok,
                  f"t=60 扩容改变 T-B01 裁决={cap_change_ok}；t=95 配额上调改变 T-Q02 裁决={quota_change_ok}")

        # 9) 首差异定位器故障注入自检
        mutated = fault_inject_trace(main_trace, "T-A03", 45, "queue_position", 999)
        loc_compare = compare_traces(mutated, main_trace, "faulty", "main")
        fd = loc_compare.get("first_diff")
        locator_ok = bool(fd and fd.get("task_id") == "T-A03" and fd.get("field") == "queue_position"
                          and fd.get("time") == 45)
        locator_self_test = {
            "injected_task": "T-A03", "injected_time": 45,
            "injected_field": "queue_position", "injected_value": 999,
            "located": locator_ok, "first_diff": fd,
        }
        add_check("首差异定位器（故障注入可定位首个差异任务与事件序号）", locator_ok,
                  f"定位={fd['task_id'] if fd else None}@t{fd['time'] if fd else None}，"
                  f"event_seq={fd['event_seq'] if fd else None}，field={fd['field'] if fd else None}")

        # 10) 参考报告与增量报告
        ref_paths = write_reference_report(out, comparison, ref_payload)
        inc_paths = write_incremental_report(out, outcomes, locator_self_test)

        # 11) SQLite 回查验证
        db_counts = store.table_counts() if store is not None else {}
        basis_rows = store.query_decisions("T-A03", at_time=60) if store is not None else []
        ledger_rows = store.query_ledger("T-Q02") if store is not None else []
        db_ok = (
            store is not None and db_counts.get("decisions", 0) > 100
            and db_counts.get("ledger_entries", 0) > 100
            and db_counts.get("admission_order", 0) == len(main_result.admission_order)
            and len(basis_rows) >= 1 and basis_rows[-1]["task_id"] == "T-A03"
            and any(r["kind"] == "debit" for r in ledger_rows)
        )
        add_check("SQLite 持久化与按任务/时刻回查", db_ok,
                  f"表行数={db_counts}；T-A03@≤60 裁决行={len(basis_rows)}；T-Q02 账本行={len(ledger_rows)}")

        artifacts = {
            "原始样本 generated_inputs.json": str(generated_path),
            "归一模型 normalized_model.json": str(norm_paths["json"]),
            "归一报告 normalization_report.md": str(norm_paths["markdown"]),
            "调度轨迹 schedule_trace.json": str(schedule_paths["json"]),
            "调度报告 schedule_report.md": str(schedule_paths["markdown"]),
            "配额账本 quota_ledger.csv": str(quota_paths["csv"]),
            "配额账目 quota_accounts.json": str(quota_paths["json"]),
            "配额报告 quota_report.md": str(quota_paths["markdown"]),
            "参考核对 reference_comparison.json": str(ref_paths["json"]),
            "参考报告 reference_report.md": str(ref_paths["markdown"]),
            "增量结果 incremental_result.json": str(inc_paths["json"]),
            "增量报告 incremental_report.md": str(inc_paths["markdown"]),
            "SQLite 数据库": str(db_path),
        }
        acceptance_paths = write_acceptance_report(out, checks, db_counts, artifacts)
        artifacts["验收总报告 acceptance_report.md"] = str(acceptance_paths["markdown"])
        artifacts["验收摘要 acceptance_summary.json"] = str(acceptance_paths["json"])

        all_passed = all(c["passed"] for c in checks)
        return {
            "all_passed": all_passed,
            "checks": checks,
            "seed": seed,
            "out_dir": str(out),
            "db_path": str(db_path),
            "db_counts": db_counts,
            "artifacts": artifacts,
            "comparison": {k: v for k, v in comparison.items() if not k.startswith("_")},
            "boundary": boundary,
            "incremental_outcomes": outcomes,
            "locator_self_test": locator_self_test,
            "main_result": main_result,
            "norm": norm,
            "raw": raw,
        }
    finally:
        if store is not None:
            store.close()


def run_pipeline_in_temp(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """测试辅助：在临时目录运行完整流水线。"""
    with tempfile.TemporaryDirectory(prefix="lab_sched_") as tmp:
        return run_pipeline(seed=seed, out_dir=tmp, db_path=pathlib.Path(tmp) / "test.db")
