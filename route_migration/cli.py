from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from .analysis import analyze_dataset, heat_csv_rows
from .common import BusinessError, write_csv, write_json
from .config import DEFAULT_SEED, Workspace
from .executor import execute_plan, reset_execution_state
from .generator import replay_verification, write_dataset
from .planner import batch_item_csv_rows, build_batch_plan, plan_csv_rows
from .reconcile import build_execution_reconciliation
from .report import build_migration_report, render_markdown
from .dataset import load_dataset


def write_analysis_artifacts(workspace: Workspace, analysis: dict[str, Any]) -> None:
    write_json(workspace.heat_path, analysis["heat"])
    write_csv(
        workspace.heat_csv_path,
        ["resource_id", "access_count", "last_access_ms", "heat_score"],
        heat_csv_rows(analysis["heat"]),
    )
    write_json(workspace.capacity_path, analysis["capacity"])
    write_json(workspace.candidates_path, analysis["candidates"])
    write_csv(
        workspace.candidates_csv_path,
        [
            "candidate_rank",
            "resource_id",
            "resource_type",
            "size_bytes",
            "heat_score",
            "access_count",
            "last_access_ms",
            "source_tier",
            "target_tier",
            "source_used_bytes_initial",
            "source_capacity_bytes",
            "source_used_after_move_bytes",
            "capacity_margin_after_move_bytes",
            "target_remaining_after_move_bytes",
            "pressure_reason",
        ],
        analysis["candidates"]["rows"],
    )
    write_json(workspace.recalls_path, analysis["recalls"])
    write_csv(
        workspace.recalls_csv_path,
        [
            "recall_priority",
            "resource_id",
            "recall_time_ms",
            "original_tier",
            "target_tier",
            "heat_score",
            "access_count",
            "post_cutoff_access_count",
            "routing_rule",
        ],
        analysis["recalls"]["rows"],
    )


def write_plan_artifacts(workspace: Workspace, plan: dict[str, Any]) -> None:
    write_json(workspace.plan_path, plan)
    write_csv(
        workspace.plan_csv_path,
        [
            "batch_no",
            "batch_id",
            "direction",
            "direction_label_zh",
            "operation_kind",
            "migration_path",
            "source_tier",
            "target_tier",
            "resource_count",
            "total_bytes",
            "bandwidth_budget_bytes",
            "bandwidth_remaining_bytes",
            "resource_ids",
        ],
        plan_csv_rows(plan),
    )
    write_csv(
        workspace.batch_items_csv_path,
        [
            "batch_no",
            "batch_id",
            "direction",
            "operation_kind",
            "resource_id",
            "source_tier",
            "target_tier",
            "size_bytes",
            "heat_score",
            "priority_order",
        ],
        batch_item_csv_rows(plan),
    )


def write_report_artifacts(
    workspace: Workspace,
    config: dict[str, Any],
    resources: list[dict[str, Any]],
    events: list[dict[str, Any]],
    analysis: dict[str, Any],
    plan: dict[str, Any],
    state: dict[str, Any],
    reconciliation: dict[str, Any],
) -> dict[str, Any]:
    report = build_migration_report(
        config, resources, events, analysis, plan, state, reconciliation
    )
    write_json(workspace.report_path, report)
    workspace.report_md_path.write_text(render_markdown(report), encoding="utf-8")
    write_json(workspace.reconciliation_path, reconciliation)
    return report


def cmd_generate(args: argparse.Namespace) -> int:
    workspace = Workspace(args.data_dir).ensure_dirs()
    manifest = write_dataset(workspace, args.seed)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    print(f"已生成确定性样本：{workspace.input_dir}")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    workspace = Workspace(args.data_dir).ensure_dirs()
    config, resources, events = load_dataset(workspace)
    analysis = analyze_dataset(resources, events, config)
    write_analysis_artifacts(workspace, analysis)
    print(f"热度资源数：{len(analysis['heat']['rows'])}")
    print(f"越限层级：{analysis['capacity']['over_capacity_tiers']}")
    print(f"迁出候选：{analysis['candidates']['candidate_count']}")
    print(f"召回记录：{analysis['recalls']['record_count']}")
    print(f"输出目录：{workspace.output_dir}")
    return 0


def cmd_plan(args: argparse.Namespace) -> int:
    workspace = Workspace(args.data_dir).ensure_dirs()
    config, resources, events = load_dataset(workspace)
    analysis = analyze_dataset(resources, events, config)
    plan = build_batch_plan(resources, analysis)
    write_analysis_artifacts(workspace, analysis)
    write_plan_artifacts(workspace, plan)
    print(f"批次计划：{plan['batch_count']} 批，{plan['planned_operation_count']} 个迁移操作")
    print(f"预计传输总量：{plan['total_transfer_bytes']} bytes")
    for batch in plan["batches"]:
        print(
            f"  {batch['batch_id']} {batch['direction_label_zh']} "
            f"{batch['migration_path']} {batch['resource_count']} 资源 "
            f"{batch['total_bytes']} bytes"
        )
    return 0


def _execute_and_report(args: argparse.Namespace, reset: bool = False) -> tuple[Workspace, dict[str, Any], dict[str, Any]]:
    workspace = Workspace(args.data_dir).ensure_dirs()
    config, resources, events = load_dataset(workspace)
    if not workspace.plan_path.exists():
        raise BusinessError(
            "E_PLAN_NOT_FOUND",
            "批次计划不存在，请先运行 python3 main.py plan",
            {"path": str(workspace.plan_path)},
        )
    plan = json.loads(workspace.plan_path.read_text(encoding="utf-8"))
    if reset:
        reset_execution_state(workspace)
    state = execute_plan(workspace, plan, resources, config, max_batches=args.limit)
    analysis = analyze_dataset(resources, events, config)
    reconciliation = build_execution_reconciliation(state, plan, resources, config)
    report = write_report_artifacts(
        workspace, config, resources, events, analysis, plan, state, reconciliation
    )
    summary = {
        "data_dir": str(workspace.data_dir),
        "seed": config["seed"],
        "state_status": state["status"],
        "completed_batches": reconciliation["completed_batches"],
        "planned_batches": reconciliation["planned_batches"],
        "reconciliation_ok": reconciliation["ok"],
        "over_capacity_tiers_initial": analysis["capacity"]["over_capacity_tiers"],
        "edge_hit_before": report["edge_hit_summary"]["before"]["edge_direct_hit_count"],
        "edge_hit_after": report["edge_hit_summary"]["after"]["edge_direct_hit_count"],
        "edge_hit_count_delta": report["edge_hit_summary"]["delta"]["edge_direct_hit_count_delta"],
        "edge_hit_rate_delta": report["edge_hit_summary"]["delta"]["edge_hit_rate_delta"],
        "recall_records": analysis["recalls"]["record_count"],
        "artifacts": {
            "heat_ranking": str(workspace.heat_path),
            "candidates": str(workspace.candidates_path),
            "recall_records": str(workspace.recalls_path),
            "batch_plan": str(workspace.plan_path),
            "state": str(workspace.state_path),
            "report_json": str(workspace.report_path),
            "report_markdown": str(workspace.report_md_path),
            "reconciliation": str(workspace.reconciliation_path),
        },
    }
    write_json(workspace.run_summary_path, summary)
    return workspace, summary, report


def cmd_execute(args: argparse.Namespace) -> int:
    workspace, summary, report = _execute_and_report(args, reset=False)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if summary["state_status"] != "completed":
        print(f"已执行到限制批次，状态为 {summary['state_status']}；再次运行 execute/resume 可续做。")
        return 0
    if not summary["reconciliation_ok"]:
        raise BusinessError("E_RECONCILIATION_FAILED", "执行后对账未通过")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    workspace = Workspace(args.data_dir).ensure_dirs()
    manifest = write_dataset(workspace, args.seed)
    config, resources, events = load_dataset(workspace)
    analysis = analyze_dataset(resources, events, config)
    plan = build_batch_plan(resources, analysis)
    write_analysis_artifacts(workspace, analysis)
    write_plan_artifacts(workspace, plan)
    if args.reset:
        reset_execution_state(workspace)
    execute_args = argparse.Namespace(data_dir=args.data_dir, limit=args.limit)
    _, summary, report = _execute_and_report(execute_args, reset=False)
    summary["dataset_fingerprint"] = manifest["dataset_fingerprint"]
    write_json(workspace.run_summary_path, summary)
    print("迁移编排全流程完成")
    print(f"种子：{summary['seed']}；事件：{len(events)}；资源：{len(resources)}")
    print(f"热度 Top 3：")
    for row in analysis["heat"]["rows"][:3]:
        print(f"  {row['resource_id']} count={row['access_count']} score={row['heat_score']:.6f}")
    print(f"初始越限层级：{summary['over_capacity_tiers_initial']}")
    print(f"批次：{summary['planned_batches']}；完成：{summary['completed_batches']}")
    print(
        f"边缘命中：{summary['edge_hit_before']} -> {summary['edge_hit_after']} "
        f"(Δ={summary['edge_hit_count_delta']:+d}, rate Δ={summary['edge_hit_rate_delta']:+.6f})"
    )
    print(f"召回记录：{summary['recall_records']}")
    print(f"对账：{'通过' if summary['reconciliation_ok'] else '失败'}")
    print(f"报告：{workspace.report_md_path}")
    return 0 if summary["reconciliation_ok"] and summary["state_status"] == "completed" else 2


def cmd_replay(args: argparse.Namespace) -> int:
    workspace = Workspace(args.data_dir).ensure_dirs()
    result = replay_verification(args.seed)
    write_json(workspace.output_dir / "replay_verification.json", result)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["replay_matches"] else 1


def cmd_selftest(_args: argparse.Namespace) -> int:
    selftest_path = Path(__file__).resolve().parent.parent / "selftest.py"
    completed = subprocess.run([sys.executable, str(selftest_path)], check=False)
    return completed.returncode


def add_data_dir(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--data-dir",
        default=argparse.SUPPRESS,
        help="本地数据目录，默认 data",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 main.py",
        description="文化路线平台边缘缓存/区域存储/冷归档迁移编排",
    )
    parser.add_argument("--data-dir", default="data", help="本地数据目录，默认 data")
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="用固定种子生成确定性样本")
    add_data_dir(generate)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.set_defaults(handler=cmd_generate)

    analyze = subparsers.add_parser("analyze", help="计算热度、容量候选与召回记录")
    add_data_dir(analyze)
    analyze.set_defaults(handler=cmd_analyze)

    plan = subparsers.add_parser("plan", help="生成带宽约束批次计划")
    add_data_dir(plan)
    plan.set_defaults(handler=cmd_plan)

    execute = subparsers.add_parser("execute", help="执行计划并持久化进度")
    add_data_dir(execute)
    execute.add_argument("--limit", type=int, default=None, help="本次最多执行的待完成批次数")
    execute.set_defaults(handler=cmd_execute)

    resume = subparsers.add_parser("resume", help="从持久化状态续做未完成批次")
    add_data_dir(resume)
    resume.add_argument("--limit", type=int, default=None)
    resume.set_defaults(handler=cmd_execute)

    run = subparsers.add_parser("run", help="生成样本、分析、计划、执行、报告全流程")
    add_data_dir(run)
    run.add_argument("--seed", type=int, default=DEFAULT_SEED)
    run.add_argument("--reset", action="store_true", help="清除已有执行状态后重新执行")
    run.add_argument("--limit", type=int, default=None, help="仅执行前 N 个待完成批次")
    run.set_defaults(handler=cmd_run)

    replay = subparsers.add_parser("replay", help="两次生成并校验确定性重放")
    add_data_dir(replay)
    replay.add_argument("--seed", type=int, default=DEFAULT_SEED)
    replay.set_defaults(handler=cmd_replay)

    selftest = subparsers.add_parser("selftest", help="运行内置端到端自检")
    add_data_dir(selftest)
    selftest.set_defaults(handler=cmd_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    if hasattr(sys.stderr, "reconfigure"):
        sys.stderr.reconfigure(encoding="utf-8")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "run"
        args.seed = DEFAULT_SEED
        args.reset = True
        args.limit = None
    try:
        return int(args.handler(args))
    except BusinessError as error:
        print(f"业务错误 {error.code}: {error.message}", file=sys.stderr)
        if error.details:
            print(json.dumps(error.details, ensure_ascii=False, indent=2), file=sys.stderr)
        return 3


if __name__ == "__main__":
    raise SystemExit(main())
