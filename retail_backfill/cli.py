"""Command-line entry point for the retail backfill kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import GracefulInterrupt, __version__
from .acceptance import run_acceptance
from .analysis import build_holding_view, build_lag_report, analyze_bundle, write_lag_csv
from .diagnose import build_run_report, render_markdown, build_recovery_summary, validate_workdir, write_diagnosis_files
from .errors import BusinessError
from .fault_check import run_fault_checks
from .generator import DEFAULT_SEED, generate_sample
from .loader import detect_dependency_cycle, load_input
from .model import read_json, write_json
from .planner import build_bandwidth_plan, planned_batch_to_dict
from .runtime_state import RuntimePaths, prepare_runtime
from .control import StopController
from .runner import Runner


def _print_json(value: Any, *, stream: Any = sys.stdout) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=False), file=stream)


def command_generate_sample(args: argparse.Namespace) -> int:
    path = generate_sample(args.out, seed=args.seed)
    summary = {
        "ok": True,
        "command": "generate-sample",
        "seed": args.seed,
        "output": str(path),
        "files": ["manifest.json", "terminals.json", "policy.json", "events.jsonl", "transfer_faults.json", "sample_facts.json"],
        "note": "生成器只写目标样本目录；后续内核命令以只读方式读取该目录。",
    }
    _print_json(summary)
    return 0


def command_inspect(args: argparse.Namespace) -> int:
    bundle = load_input(args.input)
    analysis = analyze_bundle(bundle)
    view = build_holding_view(analysis)
    output = Path(args.output) if args.output else Path("runtime/reports/holding_view.json")
    write_json(output, view)
    _print_json(
        {
            "ok": True,
            "command": "inspect",
            "input": str(bundle.root),
            "output": str(output),
            "terminal_count": view["terminal_count"],
            "shard_count": view["shard_count"],
            "priority_order": build_lag_report(analysis)["priority_order"],
        }
    )
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    bundle = load_input(args.input)
    analysis = analyze_bundle(bundle)
    report = build_lag_report(analysis)
    reports_dir = Path(args.workdir) / "reports"
    json_path = reports_dir / "lag_matrix.json"
    csv_path = reports_dir / "lag_matrix.csv"
    write_json(json_path, report)
    write_lag_csv(csv_path, analysis)
    _print_json(
        {
            "ok": True,
            "command": "analyze",
            "lag_matrix_json": str(json_path),
            "lag_matrix_csv": str(csv_path),
            "priority_order": report["priority_order"],
            "total_lag_shards": report["total_lag_shards"],
            "total_lag_bytes": report["total_lag_bytes"],
            "levels": report["terminals"],
        }
    )
    return 0


def command_plan(args: argparse.Namespace) -> int:
    bundle = load_input(args.input)
    detect_dependency_cycle(bundle)
    analysis = analyze_bundle(bundle)
    batches = build_bandwidth_plan(analysis)
    report = {
        "report": "batch_plan",
        "schema": "retail-backfill-batch-plan/v1",
        "input": str(bundle.root),
        "seed": bundle.seed,
        "ordering_rule": "urgency_weight DESC, lag_count DESC, lag_level_rank DESC, terminal_id ASC",
        "bandwidth_cap_bytes": bundle.policy.batch_bandwidth_bytes,
        "rate_policy": bundle.policy.to_dict(),
        "priority_order": [item.terminal.terminal_id for item in analysis.ordered()],
        "batch_count": len(batches),
        "total_planned_bytes": sum(batch.bandwidth_bytes for batch in batches),
        "batches": [planned_batch_to_dict(batch) for batch in batches],
        "note": "该视图先满足单批带宽；运行命令再叠加源站预算、事件、重试与摘要核对。",
    }
    output = Path(args.output) if args.output else Path("runtime/reports/batch_plan.json")
    write_json(output, report)
    _print_json(
        {
            "ok": True,
            "command": "plan",
            "output": str(output),
            "batch_count": len(batches),
            "priority_order": report["priority_order"],
            "total_planned_bytes": report["total_planned_bytes"],
        }
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    bundle = load_input(args.input)
    detect_dependency_cycle(bundle)
    paths = RuntimePaths.create(args.workdir)
    repository, checkpoint, notice = prepare_runtime(bundle, args.workdir, restart=args.restart)
    controller = StopController()
    controller.install()
    runner = Runner(
        bundle,
        repository,
        checkpoint,
        controller,
        shard_delay=args.shard_delay,
        max_batches=args.max_batches,
    )

    try:
        try:
            runner.run()
        except GracefulInterrupt as interrupt:
            recovery = build_recovery_summary(repository, checkpoint.path, interrupt)
            recovery_path = paths.reports_dir / "recovery_summary.json"
            write_json(recovery_path, recovery)
            _print_json(
                {
                    "ok": False,
                    "status": "INTERRUPTED",
                    "exit_code": interrupt.exit_code,
                    "recovery_summary": str(recovery_path),
                    "last_complete_batch_seq": recovery["last_complete_batch_seq"],
                    "resume_command": recovery["resume_command"],
                }
            )
            return interrupt.exit_code

        report = build_run_report(
            bundle,
            repository,
            runner=runner,
            runtime_notice=notice,
            input_path=args.input,
        )
        write_json(paths.reports_dir / "run_report.json", report)
        diagnosis_json, diagnosis_md = write_diagnosis_files(report, paths.reports_dir)
        final_checkpoint = runner.checkpoint_data(completed=bool(report["gate"]["can_open"] and runner.status == "COMPLETED"))
        final_checkpoint["gate"] = report["gate"]
        checkpoint.write(final_checkpoint)
        _print_json(
            {
                "ok": True,
                "command": "run",
                "workdir": str(paths.root),
                "run_report": str(paths.reports_dir / "run_report.json"),
                "diagnosis_json": str(diagnosis_json),
                "diagnosis_markdown": str(diagnosis_md),
                "checkpoint": str(checkpoint.path),
                "runtime_notice": notice,
                "runner_status": runner.status,
                "gate": report["gate"],
                "batch_count": len(report["batches"]),
                "ledger_totals": report["ledger"]["totals"],
                "residual_risk_codes": [risk["code"] for risk in report["residual_risks"]],
            }
        )
        return 0
    finally:
        repository.close()


def command_diagnose(args: argparse.Namespace) -> int:
    paths = RuntimePaths.create(args.workdir)
    if args.validate:
        result = validate_workdir(args.workdir)
        _print_json({"ok": True, "command": "diagnose", "validated": result})
        return 0

    diagnosis_path = paths.reports_dir / "diagnosis.json"
    report_path = paths.reports_dir / "run_report.json"
    if diagnosis_path.is_file():
        report = read_json(diagnosis_path)
    elif report_path.is_file():
        report = read_json(report_path)
    else:
        raise BusinessError("E_DIAGNOSIS_NOT_FOUND", f"工作区尚无诊断报告: {paths.reports_dir}")
    (paths.reports_dir / "diagnosis.md").write_text(render_markdown(report), encoding="utf-8")
    _print_json(
        {
            "ok": True,
            "command": "diagnose",
            "diagnosis_json": str(diagnosis_path if diagnosis_path.is_file() else report_path),
            "diagnosis_markdown": str(paths.reports_dir / "diagnosis.md"),
            "gate": report.get("gate"),
            "residual_risks": report.get("residual_risks", []),
        }
    )
    return 0


def command_fault_check(args: argparse.Namespace) -> int:
    report = run_fault_checks(args.workdir)
    _print_json(
        {
            "ok": report["all_passed"],
            "command": "fault-check",
            "report": str(Path(args.workdir) / "fault_check_report.json"),
            "passed_count": report["passed_count"],
            "total_count": report["total_count"],
            "cases": [{"case": item["case"], "expected": item["expected_code"], "observed": item.get("observed_code"), "passed": item["passed"]} for item in report["cases"]],
        }
    )
    return 0 if report["all_passed"] else 3


def command_acceptance(_args: argparse.Namespace) -> int:
    report = run_acceptance()
    _print_json({"ok": report["ok"], "command": "acceptance", "check_count": report["check_count"], "report": str(Path(report["workdir"]) / "acceptance_report.json")})
    return 0 if report["ok"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m retail_backfill.cli",
        description="零售连锁门店终端素材限量回填内核（纯标准库）",
    )
    parser.add_argument("--version", action="version", version=f"retail-backfill {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    gen = subparsers.add_parser("generate-sample", help="用固定种子生成本地样本")
    gen.add_argument("--out", default="samples/generated", help="样本输出目录（默认 samples/generated）")
    gen.add_argument("--seed", type=int, default=DEFAULT_SEED)
    gen.set_defaults(func=command_generate_sample)

    inspect = subparsers.add_parser("inspect", help="输出按终端分组的可复核持有视图")
    inspect.add_argument("--input", required=True, help="样本目录")
    inspect.add_argument("--output", default=None, help="JSON 输出路径")
    inspect.set_defaults(func=command_inspect)

    analyze = subparsers.add_parser("analyze", help="计算落后矩阵、等级和序号差量")
    analyze.add_argument("--input", required=True)
    analyze.add_argument("--workdir", default="runtime", help="报告工作目录")
    analyze.set_defaults(func=command_analyze)

    plan = subparsers.add_parser("plan", help="生成带宽约束下的初始批次顺序")
    plan.add_argument("--input", required=True)
    plan.add_argument("--output", default=None)
    plan.set_defaults(func=command_plan)

    run = subparsers.add_parser("run", help="执行事件推进、冻结回填、核对并写入 SQLite/检查点")
    run.add_argument("--input", required=True)
    run.add_argument("--workdir", default="runtime", help="SQLite、检查点和报告目录")
    run.add_argument("--restart", action="store_true", help="归档旧状态并从零重算")
    run.add_argument("--shard-delay", type=float, default=0.0, help="每个分片模拟处理延迟秒数，用于 SIGINT 复现")
    run.add_argument("--max-batches", type=int, default=None, help="仅执行指定数量批次后暂停（测试用）")
    run.set_defaults(func=command_run)

    diagnose = subparsers.add_parser("diagnose", help="生成/校验批次诊断与开门判定")
    diagnose.add_argument("--workdir", default="runtime")
    diagnose.add_argument("--validate", action="store_true", help="校验诊断结论并在 HOLD 时返回非零")
    diagnose.set_defaults(func=command_diagnose)

    faults = subparsers.add_parser("fault-check", help="注入截断检查点、版本不匹配、越限预算、成环依赖等")
    faults.add_argument("--workdir", default="runtime/fault-check")
    faults.set_defaults(func=command_fault_check)

    acceptance = subparsers.add_parser("acceptance", help="运行端到端验收（含 SIGINT 与重启）")
    acceptance.set_defaults(func=command_acceptance)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except BusinessError as exc:
        envelope = {"ok": False, "error": exc.to_dict()}
        _print_json(envelope, stream=sys.stderr)
        try:
            error_path = Path("runtime/reports/last_business_error.json")
            write_json(error_path, envelope)
        except OSError:
            pass
        return 2
    except GracefulInterrupt as interrupt:
        _print_json(
            {"ok": False, "status": "INTERRUPTED", "exit_code": interrupt.exit_code},
            stream=sys.stderr,
        )
        return interrupt.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
