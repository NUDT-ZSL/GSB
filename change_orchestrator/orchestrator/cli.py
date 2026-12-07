"""命令行入口：生成样本 / 裁决 / 基准核对 / 增量演练 / 回读查询 / HTTP 服务。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import samplegen, storage
from .baseline import verify_baseline_dir
from .incremental import run_incremental_scenario
from .pipeline import adjudicate_dir, write_report
from .server import serve as serve_http

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLES = PROJECT_ROOT / "samples"
DEFAULT_DB = PROJECT_ROOT / "data" / "orchestrator.db"
DEFAULT_OUTPUTS = PROJECT_ROOT / "outputs"


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _short_result_summary(result: Any) -> None:
    s = result.summary()
    print("=" * 72)
    print(f"窗口 {s['window_id']}  长度 {s['window_minutes']} 分钟")
    print(f"申请 {s['applications_total']}：有效 {s['valid_changes']} / 无效 {s['invalid_applications']}")
    print(f"冲突对 {s['conflict_pairs']}（类型边计数 {s['conflict_type_edge_counts']}）")
    print(f"主类型归因 {s['primary_type_counts']}")
    print(f"最小冲突批次下界(精确团) {s['min_conflict_batches_proven']}；"
          f"有序最小批次 {s['ordered_min_batches']}；实际落地批次 {s['planned_batches']}；"
          f"最优性证明={s['solve_optimal_proven']}")
    print(f"已编排 {s['scheduled_changes']} 个变更；无法入批 {s['unscheduled_changes']} 个；"
          f"次序校验 {'通过' if s['order_verification_ok'] else '存在违规'}")
    print("-" * 72)
    print("批次与批内顺序：")
    for batch in result.batches:
        flag = " [容量切分]" if batch.capacity_split else ""
        print(f"  B{batch.batch_index:02d} ({batch.duration_minutes}min"
              f"/并行跨度{batch.span_minutes}min){flag}: "
              + " → ".join(batch.ordered_change_ids))
    if result.advice:
        print("-" * 72)
        print("无法入批变更处置建议：")
        for item in result.advice:
            targets = ", ".join(
                f"{t['change_id']}({'/'.join(t['conflict_types'])})"
                for t in item.targets) or "无冲突边"
            print(f"  {item.change_id}: [{item.action_label}] 度数={item.conflict_degree} "
                  f"原因={item.reason_code}；冲突对象: {targets}")
            print(f"      依据: {item.reason}")
    if result.invalid:
        print("-" * 72)
        print("无效申请：")
        for inv in result.invalid:
            reasons = "; ".join(f"{i.code}@{i.field}({i.source})" for i in inv.issues)
            print(f"  {inv.change_id or inv.ref}: {reasons}")
    print("=" * 72)


def cmd_generate(args: argparse.Namespace) -> int:
    written = samplegen.generate_all(args.root or PROJECT_ROOT, args.seed)
    total = sum(len(v) for v in written.values())
    print(f"[generate] seed={args.seed} 写入 {total} 个样本文件")
    return 0


def cmd_adjudicate(args: argparse.Namespace) -> int:
    window_dir = Path(args.window_dir)
    result = adjudicate_dir(window_dir)
    out_path = Path(args.out) if args.out else (
        DEFAULT_OUTPUTS / f"adjudication_{result.window.window_id}.json")
    write_report(result, out_path)
    print(f"[adjudicate] 报告已写出: {out_path}")
    db_info = None
    if not args.no_db:
        db_path = Path(args.db) if args.db else DEFAULT_DB
        db_info = storage.persist_result(db_path, result, seed=args.seed)
        print(f"[adjudicate] 已持久化 SQLite: {db_path} ({db_info['counts']})")
    _short_result_summary(result)
    if args.json:
        _print_json(result.to_report_dict())
    return 0


def cmd_verify_baseline(args: argparse.Namespace) -> int:
    baseline_dir = Path(args.window_dir) if args.window_dir else DEFAULT_SAMPLES / "baseline_small"
    verification = verify_baseline_dir(baseline_dir)
    out_path = Path(args.out) if args.out else DEFAULT_OUTPUTS / "baseline_verification.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(verification, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(f"[verify-baseline] 核对报告: {out_path}")
    for check in verification["checks"]:
        mark = "PASS" if check["ok"] else "FAIL"
        print(f"  [{mark}] {check['check_id']}: {check['name']}")
    print(f"[verify-baseline] 总体结论: {'通过' if verification['ok'] else '未通过'}")
    if not verification["ok"]:
        print(f"  失败项: {verification['failed_checks']}", file=sys.stderr)
        return 1
    return 0


def _load_mutations(case_dir: Path) -> list[dict[str, Any]]:
    doc = json.loads((case_dir / "mutations.json").read_text(encoding="utf-8"))
    return doc.get("cases", [])


def cmd_incremental_demo(args: argparse.Namespace) -> int:
    case_dir = Path(args.case_dir) if args.case_dir else DEFAULT_SAMPLES / "incremental_case"
    cases = _load_mutations(case_dir)
    if args.case and args.case != "all":
        cases = [c for c in cases if c.get("case") == args.case]
    reports = []
    all_ok = True
    for mutation in cases:
        report = run_incremental_scenario(case_dir, mutation)
        reports.append(report)
        comp = report.get("comparison", {})
        ok = bool(comp.get("consistent")) and "error" not in report
        all_ok = all_ok and ok
        print(f"[incremental] 场景 {report.get('case')} ({report.get('kind')}): "
              f"比对 {comp.get('compared_change_count')} 个变更 -> "
              f"{'逐变更一致' if ok else '存在差异'}")
        if not ok:
            print(f"  结论: {comp.get('conclusion') or report.get('error')}")
            if comp.get("first_diff"):
                fd = comp["first_diff"]
                print(f"  首个差异变更: {fd['change_id']} 字段: {fd['differing_fields']}")
    payload = {"case_dir": str(case_dir), "scenario_count": len(reports),
               "all_consistent": all_ok, "scenarios": reports}
    out_path = Path(args.out) if args.out else DEFAULT_OUTPUTS / "incremental_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(f"[incremental] 完整比对报告: {out_path}")
    return 0 if all_ok else 1


def cmd_incremental_run(args: argparse.Namespace) -> int:
    """对任意单个变异（add/remove）执行局部重算并与全量逐变更比对。"""
    window_dir = Path(args.window_dir) if args.window_dir else DEFAULT_SAMPLES / "seed_window"
    mutation = json.loads(Path(args.mutation_file).read_text(encoding="utf-8"))
    report = run_incremental_scenario(window_dir, mutation)
    comp = report.get("comparison", {})
    out_path = Path(args.out) if args.out else (
        DEFAULT_OUTPUTS / f"incremental_{mutation.get('case', mutation.get('kind', 'mutation'))}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    print(f"[incremental-run] 报告: {out_path}")
    if "error" in report:
        print(f"[incremental-run] 错误: {report['error']}")
        _print_json(report)
        return 2
    print(f"[incremental-run] 受影响子图: {report['affected_subgraph']['node_count']} 节点 / "
          f"{report['affected_subgraph']['edge_count']} 边")
    print(f"[incremental-run] 比对 {comp.get('compared_change_count')} 个变更：{comp.get('conclusion')}")
    if comp.get("first_diff"):
        fd = comp["first_diff"]
        print(f"[incremental-run] 首个差异变更: {fd['change_id']}；差异字段: "
              f"{', '.join(fd['differing_fields'])}")
    if args.json:
        _print_json(report)
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    db_path = Path(args.db) if args.db else DEFAULT_DB
    payload = storage.readback_change(db_path, args.window, args.change)
    _print_json(payload)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    db_path = Path(args.db) if args.db else DEFAULT_DB
    serve_http(db_path, host=args.host, port=args.port)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.root) if args.root else PROJECT_ROOT
    outputs = root / "outputs"
    outputs.mkdir(parents=True, exist_ok=True)
    db_path = root / "data" / "orchestrator.db"
    checks: list[dict[str, Any]] = []

    def check(cid: str, name: str, ok: bool, detail: Any = None) -> None:
        checks.append({"check_id": cid, "name": name, "ok": bool(ok), "detail": detail})
        print(f"  [{'PASS' if ok else 'FAIL'}] {cid}: {name}")

    print("#" * 72)
    print("# 变更窗口裁决内核 · 端到端验收演示")
    print("#" * 72)

    print("\n[1/6] 生成固定种子样本与人工标注基准 ...")
    samplegen.generate_all(root, samplegen.SEED)
    check("generate", "固定种子样本/标注/增量场景已生成",
          (root / "samples" / "seed_window" / "changes.json").exists())

    print("\n[2/6] 主种子窗口裁决 ...")
    seed_dir = root / "samples" / "seed_window"
    result = adjudicate_dir(seed_dir)
    write_report(result, outputs / "adjudication_seed_window.json")
    persist_info = storage.persist_result(db_path, result, seed=samplegen.SEED)
    _short_result_summary(result)
    incident = result.analysis.pair_between("CHG-TRD-CFG-01", "CHG-ACC-CFG-01")
    check("incident_pair_multi_type",
          "复盘式对端被识别为 UD(传递闭包)+共享资源 双类型冲突",
          incident is not None
          and {"upstream_downstream", "shared_resource"} <= set(incident.conflict_types),
          incident.to_dict() if incident else None)
    check("invalid_applications", "6 条无效申请全部标记并记录字段来源",
          len(result.invalid) == 6,
          [i.change_id or i.ref for i in result.invalid])
    check("ordering_verification", "批次独立性/偏序/容量校验全部通过",
          result.verification.ok, result.verification.violations)
    check("advice_each_unscheduled", "每个无法入批变更均有逐条建议与依据",
          len(result.advice) == len(result.unplaced) and len(result.advice) >= 3,
          [a.change_id for a in result.advice])

    print("\n[3/6] 人工标注基准核对 ...")
    baseline = verify_baseline_dir(root / "samples" / "baseline_small")
    (outputs / "baseline_verification.json").write_text(
        json.dumps(baseline, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    check("baseline_annotation", "标注冲突边/类型/最小批次数/批内先后全部核对通过",
          baseline["ok"], baseline["failed_checks"])

    print("\n[4/6] 新增/撤销增量 vs 全量逐变更比对 ...")
    case_dir = root / "samples" / "incremental_case"
    inc_reports = []
    inc_ok = True
    for mutation in _load_mutations(case_dir):
        report = run_incremental_scenario(case_dir, mutation)
        inc_reports.append(report)
        ok = bool(report.get("comparison", {}).get("consistent")) and "error" not in report
        inc_ok = inc_ok and ok
        print(f"    - {report.get('case')}: {'一致' if ok else '差异'}")
    (outputs / "incremental_report.json").write_text(
        json.dumps({"all_consistent": inc_ok, "scenarios": inc_reports},
                    ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    check("incremental_consistency", "新增与撤销场景增量局部重算与全量逐变更一致", inc_ok)

    print("\n[5/6] 固定输入重跑稳定性 ...")
    rerun = adjudicate_dir(seed_dir)
    stable = rerun.result_fingerprint == result.result_fingerprint
    check("determinism", "同输入两次裁决 result_fingerprint 完全一致", stable,
          {"first": result.result_fingerprint, "second": rerun.result_fingerprint})

    print("\n[6/6] SQLite 回读凭证 ...")
    readback = storage.readback_change(db_path, "WIN-SEED-20261215", "CHG-TRD-CFG-01")
    rb_conflict_types = {t for c in readback["conflicts"] for t in c["conflict_types"]}
    rb_ok = (readback["change"] is not None
             and readback["batch_assignment"] is not None
             and {"upstream_downstream", "shared_resource"} <= rb_conflict_types)
    check("sqlite_readback", "可按窗口+变更回读冲突类型、批次归属与建议依据",
          rb_ok, {"conflicts": [c["pair_key"] for c in readback["conflicts"]],
                  "batch": readback["batch_assignment"]})
    windows = storage.list_windows(db_path)

    overall = all(c["ok"] for c in checks)
    demo_report = {
        "acceptance_passed": overall,
        "checks": checks,
        "persistence": persist_info,
        "windows_in_db": windows,
        "artifacts": {
            "seed_report": str(outputs / "adjudication_seed_window.json"),
            "baseline_verification": str(outputs / "baseline_verification.json"),
            "incremental_report": str(outputs / "incremental_report.json"),
            "sqlite_db": str(db_path),
        },
    }
    (outputs / "demo_report.json").write_text(
        json.dumps(demo_report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("\n" + "#" * 72)
    print(f"# 验收结论: {'全部通过 ✅' if overall else '存在失败项 ❌'}")
    print(f"# 报告目录: {outputs}")
    print(f"# SQLite:   {db_path}")
    print("#" * 72)
    return 0 if overall else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="change-orchestrator",
        description="云变更窗口冲突裁决内核（纯标准库）：归一化/冲突归因/互斥批次/批内序/建议/增量/SQLite")
    sub = parser.add_subparsers(dest="command", required=True)

    p_gen = sub.add_parser("generate", help="生成固定种子样本与人工标注基准")
    p_gen.add_argument("--root", default=str(PROJECT_ROOT))
    p_gen.add_argument("--seed", type=int, default=samplegen.SEED)
    p_gen.set_defaults(func=cmd_generate)

    p_adj = sub.add_parser("adjudicate", help="对一个窗口目录执行完整裁决")
    p_adj.add_argument("--window-dir", default=str(DEFAULT_SAMPLES / "seed_window"))
    p_adj.add_argument("--db", default=str(DEFAULT_DB))
    p_adj.add_argument("--out", default=None)
    p_adj.add_argument("--no-db", action="store_true")
    p_adj.add_argument("--json", action="store_true", help="stdout 额外输出完整 JSON 报告")
    p_adj.add_argument("--seed", type=int, default=samplegen.SEED)
    p_adj.set_defaults(func=cmd_adjudicate)

    p_base = sub.add_parser("verify-baseline", help="核对人工标注冲突样本")
    p_base.add_argument("--window-dir", default=None)
    p_base.add_argument("--out", default=None)
    p_base.set_defaults(func=cmd_verify_baseline)

    p_inc = sub.add_parser("incremental-demo", help="运行新增/撤销增量一致性场景")
    p_inc.add_argument("--case-dir", default=None)
    p_inc.add_argument("--case", default="all")
    p_inc.add_argument("--out", default=None)
    p_inc.set_defaults(func=cmd_incremental_demo)

    p_inc_run = sub.add_parser("incremental-run",
                               help="对任意新增/撤销变异执行局部重算并与全量逐变更比对")
    p_inc_run.add_argument("--window-dir", default=None)
    p_inc_run.add_argument("--mutation-file", required=True,
                           help="变异 JSON：{\"kind\":\"add\",\"change\":{...}} 或 "
                                "{\"kind\":\"remove\",\"change_id\":\"...\"}")
    p_inc_run.add_argument("--out", default=None)
    p_inc_run.add_argument("--json", action="store_true")
    p_inc_run.set_defaults(func=cmd_incremental_run)

    p_query = sub.add_parser("query", help="按窗口与变更标识从 SQLite 回读")
    p_query.add_argument("--window", required=True)
    p_query.add_argument("--change", required=True)
    p_query.add_argument("--db", default=str(DEFAULT_DB))
    p_query.set_defaults(func=cmd_query)

    p_serve = sub.add_parser("serve", help="启动本地只读 HTTP 回读服务")
    p_serve.add_argument("--host", default="127.0.0.1")
    p_serve.add_argument("--port", type=int, default=8765)
    p_serve.add_argument("--db", default=str(DEFAULT_DB))
    p_serve.set_defaults(func=cmd_serve)

    p_demo = sub.add_parser("demo", help="一键端到端验收（生成+裁决+基准+增量+稳定性+回读）")
    p_demo.add_argument("--root", default=str(PROJECT_ROOT))
    p_demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
