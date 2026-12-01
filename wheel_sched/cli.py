"""命令行入口：extract / solve / exhaustive / diff / resolve / runs。

示例：
  python run_schedule.py solve --data data --budget 8 --label baseline
  python run_schedule.py exhaustive --data data/small
  python run_schedule.py diff --old-run 1 --new-run 2
  python run_schedule.py resolve --data data_v2 --compare-run 1
"""
from __future__ import annotations

import argparse
import json
import os
import sys

from .ingest import build_wheel_inputs, load_dataset
from .optimizer import exhaustive_solve
from .pipeline import run_pipeline
from .store import diff_runs, init_db, list_runs, load_run_plan
from .tendency import apply_tendency_to_jobs, compute_tendencies
from .model import build_candidates


def _add_common_data(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data", default="data", help="数据目录（含 CSV/JSONL/JSON）")
    parser.add_argument("--output", default="output", help="报告与 CSV 输出目录")
    parser.add_argument("--db", default="output/wheel_schedule.db", help="SQLite 方案库路径")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_schedule.py",
        description="轮对入库检修离线调度内核（纯标准库）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_extract = sub.add_parser("extract", help="仅执行读取、缺陷抽取与输入表/隔离表输出")
    _add_common_data(p_extract)

    p_solve = sub.add_parser("solve", help="端到端求解并持久化方案")
    _add_common_data(p_solve)
    p_solve.add_argument("--budget", type=float, default=10.0, help="启发式时间预算（秒）")
    p_solve.add_argument("--seed", type=int, default=20261202, help="随机种子")
    p_solve.add_argument("--label", default=None, help="运行标签")
    p_solve.add_argument(
        "--verify-exhaustive", action="store_true",
        help="对小规模实例额外执行穷举核对并标记最优性",
    )
    p_solve.add_argument("--no-db", action="store_true", help="不写入 SQLite")

    p_ex = sub.add_parser("exhaustive", help="对指定数据运行穷举最优并与启发式对比")
    p_ex.add_argument("--data", default="data/small")
    p_ex.add_argument("--budget", type=float, default=2.0)
    p_ex.add_argument("--seed", type=int, default=20261202)

    p_diff = sub.add_parser("diff", help="比较数据库中两次运行的差异")
    p_diff.add_argument("--db", default="output/wheel_schedule.db")
    p_diff.add_argument("--old-run", type=int, required=True)
    p_diff.add_argument("--new-run", type=int, required=True)
    p_diff.add_argument("--out", default=None, help="差异报告 JSON 输出路径")

    p_resolve = sub.add_parser("resolve", help="用新数据重新求解并与旧运行做差异比较")
    _add_common_data(p_resolve)
    p_resolve.add_argument("--budget", type=float, default=10.0)
    p_resolve.add_argument("--seed", type=int, default=20261202)
    p_resolve.add_argument("--label", default=None)
    p_resolve.add_argument("--compare-run", type=int, required=True, help="旧方案 run_id")

    p_runs = sub.add_parser("runs", help="列出数据库中的运行记录")
    p_runs.add_argument("--db", default="output/wheel_schedule.db")
    return parser


def cmd_extract(args: argparse.Namespace) -> int:
    from .report import evaluate_extraction, write_csv, write_json
    from .ingest import build_wheel_inputs

    dataset = load_dataset(args.data)
    input_rows, quarantine, _jobs = build_wheel_inputs(
        dataset["records"], dataset["events"], dataset["profiles"],
        dataset["curve"], dataset["res"],
    )
    os.makedirs(args.output, exist_ok=True)
    write_csv(
        os.path.join(args.output, "optimization_input.csv"),
        [r.to_input_dict(dataset["res"]) for r in input_rows],
    )
    write_csv(
        os.path.join(args.output, "defect_events.csv"),
        [e.to_dict() for e in dataset["events"]],
        fieldnames=["wheel_id", "record_id", "phase", "date", "defect_type",
                   "type_label", "severity", "mileage_km", "snippet"],
    )
    write_csv(
        os.path.join(args.output, "quarantine.csv"),
        [q.to_dict() for q in quarantine],
    )
    report = {
        "wheel_count": len(input_rows),
        "event_count": len(dataset["events"]),
        "quarantine_count": len(quarantine),
        "quarantine": [q.to_dict() for q in quarantine],
    }
    if dataset["ground_truth"] is not None:
        report["extraction_accuracy"] = evaluate_extraction(
            dataset["events"], dataset["ground_truth"]
        )
    write_json(os.path.join(args.output, "extraction_report.json"), report)
    print(f"[extract] 轮对 {len(input_rows)} 只，事件 {len(dataset['events'])} 条，"
          f"隔离 {len(quarantine)} 条 -> {args.output}")
    if "extraction_accuracy" in report:
        acc = report["extraction_accuracy"]
        print(f"[extract] 抽取准确率 P={acc['precision']:.4f} R={acc['recall']:.4f} "
              f"F1={acc['f1']:.4f} 记录级 {acc['record_exact_count']}/{acc['record_count']}")
    return 0


def cmd_solve(args: argparse.Namespace) -> int:
    result = run_pipeline(
        data_dir=args.data,
        output_dir=args.output,
        db_path=None if args.no_db else args.db,
        budget_sec=args.budget,
        seed=args.seed,
        label=args.label,
        verify_exhaustive=args.verify_exhaustive,
    )
    _print_solve_summary(result)
    return 0


def cmd_exhaustive(args: argparse.Namespace) -> int:
    dataset = load_dataset(args.data)
    res = dataset["res"]
    input_rows, _quarantine, jobs_initial = build_wheel_inputs(
        dataset["records"], dataset["events"], dataset["profiles"],
        dataset["curve"], res,
    )
    tendencies = compute_tendencies(list(jobs_initial.values()), dataset["events"], res)
    jobs = {
        job.wheel_id: job
        for job in apply_tendency_to_jobs(list(jobs_initial.values()), tendencies, res)
    }
    candidates = {wid: build_candidates(job, res) for wid, job in jobs.items()}
    solver_jobs = {wid: job for wid, job in jobs.items() if candidates[wid]}
    if len(solver_jobs) > 8:
        print(f"[exhaustive] 作业数 {len(solver_jobs)} 超过安全枚举规模（<=8）；"
              f"请使用 data/small 等小规模实例，或直接使用 solve 启发式求解。")
        return 2

    from .optimizer import solve_schedule

    ex = exhaustive_solve(solver_jobs, res, candidates)
    heuristic = solve_schedule(
        solver_jobs, res, candidates, time_budget_sec=args.budget, seed=args.seed
    )
    print(f"[exhaustive] 枚举方案 {ex.schedules_evaluated} 个，可行 {ex.feasible_schedules} 个")
    print(f"[exhaustive] 穷举最优目标 = {ex.optimum_objective:.6f}")
    print(f"[exhaustive] 启发式目标   = {heuristic.best.objective:.6f} "
          f"(用时 {heuristic.elapsed_sec}s, 迭代 {heuristic.iterations})")
    if ex.optimum_objective is not None:
        match = abs(ex.optimum_objective - heuristic.best.objective) <= 1e-6
        print(f"[exhaustive] 目标值核对：{'一致 ✓' if match else '不一致 ✗'}")
        if not match:
            return 2
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    conn = init_db(args.db)
    try:
        report = diff_runs(conn, args.old_run, args.new_run)
    finally:
        conn.close()
    out_path = args.out or os.path.join(
        os.path.dirname(os.path.abspath(args.db)) or ".",
        f"diff_run{args.old_run}_vs_{args.new_run}.json",
    )
    with open(out_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    print(report["summary"])
    print(f"[diff] 报告已写入 {out_path}")
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    conn = init_db(args.db)
    try:
        result = run_pipeline(
            data_dir=args.data,
            output_dir=args.output,
            db_path=args.db,
            budget_sec=args.budget,
            seed=args.seed,
            label=args.label or f"re-solve-vs-{args.compare_run}",
            conn=conn,
        )
        new_run_id = result["meta"]["run_id"]
        report = diff_runs(conn, args.compare_run, new_run_id)
    finally:
        conn.close()
    diff_path = os.path.join(args.output, f"diff_run{args.compare_run}_vs_{new_run_id}.json")
    with open(diff_path, "w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2)
    md_path = os.path.join(args.output, f"diff_run{args.compare_run}_vs_{new_run_id}.md")
    with open(md_path, "w", encoding="utf-8") as handle:
        handle.write(_render_diff_markdown(report))
    _print_solve_summary(result)
    print(report["summary"])
    print(f"[resolve] 差异报告：{diff_path} / {md_path}")
    return 0


def cmd_runs(args: argparse.Namespace) -> int:
    if not os.path.exists(args.db):
        print(f"数据库不存在：{args.db}（先运行 solve）")
        return 1
    conn = init_db(args.db)
    try:
        runs = list_runs(conn)
        for run in runs:
            print(
                f"run_id={run['run_id']} label={run['label']} created={run['created_at']} "
                f"status={run['solver_status']} obj={run['objective_value']:.2f} "
                f"plan={run['scheduled_count']} unassigned={run['unassigned_count']} "
                f"violations={run['violation_count']} quarantine={run['quarantine_count']}"
            )
    finally:
        conn.close()
    return 0


def _print_solve_summary(result: dict) -> None:
    meta = result["meta"]
    obj = result["objective"]
    print("=" * 72)
    print(f"[solve] run_id={meta.get('run_id')} label={meta['label']} status={meta['solver_status']}")
    print(f"[solve] 目标值 total={obj['total']:.4f} "
          f"wait={obj['wait_component']:.4f} switch={obj['switch_component']:.4f}")
    print(f"[solve] 计划轮对 {len(result['plan'])}，未排 {len(result['unassigned'])}，"
          f"违背记录 {len(result['violations'])}，隔离 {len(result['quarantine'])}")
    if result.get("exhaustive"):
        ex = result["exhaustive"]
        print(f"[solve] 穷举核对：枚举 {ex['schedules_evaluated']}，"
              f"最优 {ex['optimum_objective']:.4f} vs 启发式 {ex['heuristic_objective']:.4f}，"
              f"一致={ex['matches']}")
    if result.get("extraction_accuracy"):
        acc = result["extraction_accuracy"]
        print(f"[solve] 抽取准确率 P={acc['precision']:.4f} R={acc['recall']:.4f} "
              f"F1={acc['f1']:.4f}")
    print(f"[solve] 报告与产物目录：{meta.get('output_dir') or os.path.abspath('output')}")
    print("=" * 72)


def _render_diff_markdown(report: dict) -> str:
    lines = [
        f"# 方案差异报告 run {report['old_run_id']} -> {report['new_run_id']}",
        "",
        report["summary"],
        "",
        "## 目标值",
        "",
        f"- 总目标：{report['objective']['old_total']:.4f} -> {report['objective']['new_total']:.4f}"
        f"（Δ {report['objective']['delta']:+.4f}）",
        f"- 等待分量：{report['objective']['old_wait_component']:.4f} -> {report['objective']['new_wait_component']:.4f}",
        f"- 切换分量：{report['objective']['old_switch_component']:.4f} -> {report['objective']['new_switch_component']:.4f}",
        "",
        f"## 新增违背（{len(report['violations']['new'])}）",
        "",
    ]
    for v in report["violations"]["new"]:
        lines.append(f"- `{v['violation_key']}` [{v['category']}] {v.get('wheel_id')} "
                     f"{v.get('station_id') or ''}：{v['detail']}；建议：{v['suggestion']}")
    lines += ["", f"## 消失违背（{len(report['violations']['resolved'])}）", ""]
    for v in report["violations"]["resolved"]:
        lines.append(f"- `{v['violation_key']}` [{v['category']}] {v.get('wheel_id')}：{v['detail']}")
    lines += ["", f"## 轮对等待时分变化（{len(report['wait_changes'])}）", "",
              "| 轮对 | 旧等待(min) | 新等待(min) | 变化 | 旧工位 | 新工位 |",
              "| --- | --- | --- | --- | --- | --- |"]
    for change in report["wait_changes"]:
        old_wait = "—" if change["old_wait_min"] is None else change["old_wait_min"]
        new_wait = "—" if change["new_wait_min"] is None else change["new_wait_min"]
        delta = change["wait_delta_min"] if change["wait_delta_min"] is not None else "—"
        lines.append(
            f"| {change['wheel_id']} | {old_wait} | {new_wait} | "
            f"{delta} | "
            f"{change['old_station'] or ''} | {change['new_station'] or ''} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "extract": cmd_extract,
        "solve": cmd_solve,
        "exhaustive": cmd_exhaustive,
        "diff": cmd_diff,
        "resolve": cmd_resolve,
        "runs": cmd_runs,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
