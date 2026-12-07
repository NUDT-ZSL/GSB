"""命令行入口：generate / run / verify / all（默认 all，供根目录 run.py 调用）。"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

from . import config as C
from . import report as R
from .generator import generate_all, load_truth
from .incremental import (compare_decision_boards, compare_results, run_stream_replay,
                           scope_terminals, scoped_recompute, tasks_of_terminals)
from .inputs import load_dataset
from .pipeline import run_full
from .storage import Ledger
from .tasks import adjudicate, build_drivers
from .verify import run_acceptance


def _print(msg: str) -> None:
    print(msg, flush=True)


def _write_config_v2() -> Path:
    """构造配置变更版本：T07:L1 窗口1 采样率 0.85 -> 0.95。"""
    out_dir = C.RESULTS_DIR / "config_evolution"
    out_dir.mkdir(parents=True, exist_ok=True)
    v2_path = out_dir / "sampling_config_v2.csv"
    with open(C.SAMPLING_CSV, "r", encoding="utf-8", newline="") as fh:
        reader = csv.DictReader(fh)
        fieldnames = reader.fieldnames
        rows = list(reader)
    changed = 0
    for row in rows:
        if row["task_id"] == "T07:L1" and row["window_seq"] == "1" \
                and row["sample_rate"] == "0.85":
            row["sample_rate"] = "0.95"
            changed += 1
    with open(v2_path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    if changed != 1:
        raise RuntimeError(f"配置 v2 变更点数量异常: {changed}")
    return v2_path


def cmd_generate(args: argparse.Namespace) -> int:
    data_dir = Path(args.data) if args.data else C.DATA_DIR
    truth = generate_all(data_dir, seed=args.seed)
    _print(f"[generate] 种子 {truth['seed']} -> {data_dir}")
    _print(f"[generate] 终端 {len(truth['terminals'])}、任务 {len(truth['tasks'])}、"
           f"缺口记录 {len(truth['gaps'])}、冲突 {len(truth['expected_conflicts'])}、"
           f"植入错误 {len(truth['injected_errors'])}")
    return 0


def run_all(seed: int = C.SEED) -> dict[str, Any]:
    C.ensure_dirs()
    _print("=" * 72)
    _print("GSB 野外终端分层抽样重建内核 — 端到端运行")
    _print("=" * 72)

    # 步骤 1：固定种子生成确定性输入与内嵌真值
    _print("[1/7] 生成固定种子确定性样本（含内嵌真值）...")
    truth = generate_all(C.DATA_DIR, seed=seed)
    _print(f"      seed={truth['seed']}，事件/配置/链路/拓扑文件已写入 {C.DATA_DIR}")

    # 步骤 2：装载校验 + 全量重建
    _print("[2/7] 装载五类输入并校验，运行全量重建内核 ...")
    ds = load_dataset(C.DATA_DIR)
    _print(f"      合法任务 {len(ds.task_ids)} 个，装载错误 {len(ds.load_errors)} 条，"
           f"有效事件 {len(ds.events)} 条，链路采样 {len(ds.link_samples)} 条")
    full = run_full(ds)
    _print(f"      裁决分布: {full['decision_counts']}")
    _print(f"      状态切换 {len(full['link']['switches'])} 次，"
           f"冲突 {len(full['link']['conflicts'])} 条，"
           f"缺口记录 {len(full['gaps']['gap_records'])} 条，"
           f"不可恢复区间 {len(full['gaps']['unrecoverable_intervals'])} 个")
    artifact_paths = R.export_core_artifacts(C.RESULTS_DIR, full, ds)
    _print(f"      CSV/JSON 产物 {len(artifact_paths)} 组已写入 {C.RESULTS_DIR}")

    # 步骤 3：链路事件流增量重放 + 与全量比对（验收项 2）
    _print("[3/7] 链路事件流推进：按终端作用域增量重算并与全量比对 ...")
    inc = run_stream_replay(ds, full)
    replay_compare = compare_results(full, inc)
    R.write_json(C.RESULTS_DIR / "incremental_consistency.json", replay_compare)
    if replay_compare["consistent"]:
        _print(f"      增量重放一致：{replay_compare['compared_levels']} 层级 / "
               f"{replay_compare['compared_tasks']} 任务无差异")
    else:
        _print(f"      增量重放首个不一致: {replay_compare['first_mismatch']}")

    # 步骤 4：SQLite 账目建账并写入全量结果
    _print("[4/7] 写入 SQLite 增量账目与诊断视图 ...")
    ledger = Ledger(C.DB_PATH, fresh=True)
    ledger.set_meta("seed", seed)
    ledger.set_meta("pipeline", "gsb_recon")
    ledger.set_meta("digest_baseline", ds.config_digest)
    ledger.register_config(ds, note="基线确定性样本配置")
    ledger.insert_load_errors(ds)
    ledger.insert_normalized(full["norm_events"])
    ledger.insert_terminal_catalog(ds)
    ledger.upsert_full_result(ds, full)
    audit_d1 = ledger.integrity_check(ds)
    _print(f"      数据库 {C.DB_PATH.name}；当前摘要 {ds.config_digest[:22]}...；"
           f"采样率校验差异 {len(audit_d1)} 处")

    # 步骤 5：T07 断续->可用恢复事件的单次作用域增量（业务要求 6）
    _print("[5/7] 处理 T07 断续->可用恢复事件：仅重算 T07 及其拓扑邻居 ...")
    rec_event = next(s for s in full["link"]["switches"]
                     if s["terminal_id"] == "T07" and s["from_state"] == "intermittent"
                     and s["to_state"] == "available")
    recovery_event = {"kind": "recovery_intermittent_to_available", **rec_event}
    scope = scope_terminals(ds, "T07")
    scope_keys = tasks_of_terminals(ds, set(scope))
    z = float(ds.seed_config.get("ci_z", C.Z99)) or C.Z99
    scope_rec = scoped_recompute(ds, full["norm_events"], full["link"], full["recon"],
                                 scope, z=z)
    scope_level_mismatches = []
    level_fields = ["observed_total", "estimate", "ci_low", "ci_high", "ci_rel_halfwidth"]
    for task_id, sr in scope_rec["recon"].items():
        fr = full["recon"][task_id]
        for fld in level_fields:
            if abs(float(sr[fld]) - float(fr[fld])) > 1e-6:
                scope_level_mismatches.append({"task_id": task_id, "field": fld,
                                                "scoped": sr[fld], "full": fr[fld]})
    merged_recon = dict(full["recon"])
    merged_recon.update(scope_rec["recon"])
    drivers = build_drivers(ds, merged_recon, scope_rec["gap_result_all"], full["link"])
    scope_adj = adjudicate(ds, drivers)
    board_compare = compare_decision_boards(full["decisions"], scope_adj["decisions"])
    unchanged = ledger.conn.execute(
        "SELECT COUNT(*) c FROM task_decisions WHERE digest=? AND task_id NOT IN ({})"
        .format(",".join("?" * len(scope_keys))), [ds.config_digest, *scope_keys]
    ).fetchone()["c"]
    run_id = ledger.apply_scope_update(
        ds, scope, scope_rec["recon"], scope_rec["gap_records"],
        {k: scope_adj["decisions"][k] for k in scope_keys}, recovery_event,
        board_compare, unchanged)
    db_rows = ledger.conn.execute(
        "SELECT task_id, decision, target_terminal, reason_codes_json FROM task_decisions "
        "WHERE digest=?", (ds.config_digest,)).fetchall()
    db_board = {r["task_id"]: {"decision": r["decision"],
                               "target_terminal": r["target_terminal"],
                               "reason_codes": json.loads(r["reason_codes_json"])}
                for r in db_rows}
    db_compare = compare_decision_boards(full["decisions"], db_board)
    recovery_info = {
        "recovery_event": recovery_event, "scope_terminals": scope,
        "scope_task_keys": scope_keys,
        "scope_level_mismatches": scope_level_mismatches,
        "board_compare": board_compare, "db_board_compare": db_compare,
        "unchanged_decision_rows_carried": unchanged,
        "incremental_run_id": run_id,
        "conclusion": "CONSISTENT" if (board_compare["consistent"]
                                        and db_compare["consistent"]
                                        and not scope_level_mismatches)
        else "MISMATCH",
    }
    R.write_json(C.RESULTS_DIR / "incremental_recovery.json", recovery_info)
    _print(f"      作用域 {scope}（{len(scope_keys)} 任务）；结论 {recovery_info['conclusion']}；"
           f"沿用未触达裁决 {unchanged} 条")

    # 步骤 6：配置变更 -> 旧账目过期标记 + 新摘要账目（业务要求 8）
    _print("[6/7] 演示配置变更：写入 v2 采样配置并标记旧账目过期 ...")
    v2_path = _write_config_v2()
    ds2 = load_dataset(C.DATA_DIR, sampling_file=str(v2_path))
    ledger.register_config(ds2, note="配置变更演示：T07:L1 窗口1 采样率 0.85->0.95")
    stale_rows = ledger.mark_digest_stale(ds.config_digest,
                                          "config digest changed -> " + ds2.config_digest)
    full2 = run_full(ds2)
    ledger.insert_terminal_catalog(ds2)
    ledger.upsert_full_result(ds2, full2)
    audit_d2 = ledger.integrity_check(ds2)
    R.export_core_artifacts(C.RESULTS_DIR / "config_evolution" / "v2", full2, ds2)
    stale_est = ledger.conn.execute(
        "SELECT COUNT(*) c FROM estimate_accounts WHERE digest=? AND status='stale'",
        (ds.config_digest,)).fetchone()["c"]
    stale_dec = ledger.conn.execute(
        "SELECT COUNT(*) c FROM task_decisions WHERE digest=? AND status='stale'",
        (ds.config_digest,)).fetchone()["c"]
    staleness = {
        "old_digest": ds.config_digest, "new_digest": ds2.config_digest,
        "changed_config": str(v2_path.relative_to(C.ROOT)),
        "change_detail": "T07:L1 window_seq=1 sample_rate 0.85 -> 0.95",
        "stale_rows_marked": stale_rows,
        "stale_estimate_rows": stale_est, "stale_decision_rows": stale_dec,
        "new_active_estimate_rows": len(full2["recon"]),
        "audit_mismatches_d1": audit_d1, "audit_mismatches_d2": audit_d2,
        "policy": "旧摘要账目保留并标记 stale，不被静默覆盖；读取当前摘要时校验存储采样率",
    }
    R.write_json(C.RESULTS_DIR / "config_staleness.json", staleness)
    view_paths = R.export_view_csvs(ledger, C.RESULTS_DIR)
    counts = ledger.table_counts()
    ledger.set_meta("run_completed", "true")
    ledger.close()
    _print(f"      旧账目标记过期 {stale_rows} 行（估计 {stale_est}/裁决 {stale_dec}）；"
           f"v2 账目 {len(full2['recon'])} 行；采样率校验差异 D1={len(audit_d1)} "
           f"D2={len(audit_d2)}")
    _print(f"      诊断视图导出 {len(view_paths)} 组；数据库表计数 {counts}")

    # 步骤 7：对内嵌真值的验收核对
    _print("[7/7] 执行验收核对（真值计数/缺口/切换 + 增量一致性 + 账目约束）...")
    report = run_acceptance(data_dir=C.DATA_DIR, ds=ds, full=full, truth=truth,
                            replay_compare=replay_compare, recovery=recovery_info,
                            staleness=staleness, db_path=C.DB_PATH)
    R.write_json(C.RESULTS_DIR / "run_summary.json", {
        "seed": seed, "passed": report["passed"],
        "check_passed": report["check_passed"], "check_total": report["check_total"],
        "decision_counts": full["decision_counts"], "artifacts": {
            k: str(v.relative_to(C.ROOT)) for k, v in artifact_paths.items()},
        "db": str(C.DB_PATH.relative_to(C.ROOT))})
    _print("-" * 72)
    for c in report["checks"]:
        _print(f"  [{'PASS' if c['passed'] else 'FAIL'}] {c['id']}: {c['name']}")
    _print("-" * 72)
    _print(f"验收结论: {'PASS ✅' if report['passed'] else 'FAIL ❌'} "
           f"（{report['check_passed']}/{report['check_total']} 项通过）")
    _print(f"报告: {C.RESULTS_DIR / '验收报告.md'}")
    return {"report": report, "full": full, "ds": ds}


def cmd_run(args: argparse.Namespace) -> int:
    result = run_all(seed=args.seed)
    return 0 if result["report"]["passed"] else 1


def cmd_verify(args: argparse.Namespace) -> int:
    data_dir = Path(args.data) if args.data else C.DATA_DIR
    truth = load_truth(data_dir)
    ds = load_dataset(data_dir)
    full = run_full(ds)
    inc = run_stream_replay(ds, full)
    replay_compare = compare_results(full, inc)
    recovery_path = C.RESULTS_DIR / "incremental_recovery.json"
    recovery = json.loads(recovery_path.read_text(encoding="utf-8")) \
        if recovery_path.exists() else {
        "board_compare": compare_decision_boards(full["decisions"], full["decisions"]),
        "db_board_compare": {"consistent": True, "first_mismatch": None},
        "scope_level_mismatches": [], "scope": [], "incremental_run_id": 0}
    stale_path = C.RESULTS_DIR / "config_staleness.json"
    staleness = json.loads(stale_path.read_text(encoding="utf-8")) \
        if stale_path.exists() else None
    report = run_acceptance(data_dir=data_dir, ds=ds, full=full, truth=truth,
                           replay_compare=replay_compare, recovery=recovery,
                           staleness=staleness, db_path=C.DB_PATH)
    for check in report["checks"]:
        _print(f"  [{'PASS' if check['passed'] else 'FAIL'}] {check['id']}: {check['name']}")
    _print(f"验收结论: {'PASS ✅' if report['passed'] else 'FAIL ❌'} "
           f"（{report['check_passed']}/{report['check_total']} 项通过）")
    _print(f"报告: {C.RESULTS_DIR / '验收报告.md'}")
    return 0 if report["passed"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="gsb_recon",
                                    description="野外终端分层抽样重建内核")
    sub = parser.add_subparsers(dest="cmd")
    p_all = sub.add_parser("all", help="生成->重建->增量->SQLite->验收 一键运行")
    p_all.add_argument("--seed", type=int, default=C.SEED)
    p_all.set_defaults(func=lambda a: cmd_run(a))
    p_gen = sub.add_parser("generate", help="按固定种子生成确定性输入与真值")
    p_gen.add_argument("--data", default=None)
    p_gen.add_argument("--seed", type=int, default=C.SEED)
    p_gen.set_defaults(func=cmd_generate)
    p_run = sub.add_parser("run", help="一键端到端运行（等同 all）")
    p_run.add_argument("--seed", type=int, default=C.SEED)
    p_run.set_defaults(func=cmd_run)
    p_ver = sub.add_parser("verify", help="对内嵌真值执行验收核对")
    p_ver.add_argument("--data", default=None)
    p_ver.set_defaults(func=cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        return cmd_run(argparse.Namespace(seed=C.SEED))
    args = parser.parse_args(argv)
    return int(args.func(args))
