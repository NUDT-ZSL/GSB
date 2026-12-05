"""Command-line entry point for the greenhouse gray verification kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .generator import DEFAULT_SEED, generate_both_samples, generate_sample
from .ledger import Ledger, LedgerNotFound
from .pipeline import run_pipeline


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False))


def _print_config_errors(result: dict[str, Any]) -> None:
    for section_name in ("routing", "mirror", "batch"):
        config = result["config"][section_name]
        for error in config.get("errors", []):
            print(f"[CONFIG-ERROR] {error['location']} :: {error['code']} :: {error['message']}", file=sys.stderr)
    target_errors = result["validation_report"].get("target_manifest", {}).get("errors", [])
    for error in target_errors:
        print(f"[CONFIG-ERROR] {error['location']} :: {error['code']} :: {error['message']}", file=sys.stderr)


def _print_run_summary(result: dict[str, Any]) -> None:
    summary = result["summary"]
    print("=" * 72)
    print(f"运行编号: {result['run_id']}")
    print(f"输入目录: {result['input_dir']}")
    print(f"输出目录: {result['output_dir']}")
    print(
        f"消息: total={summary.get('message_total')} "
        f"validation_passed={summary.get('validation_passed_count')} "
        f"rejected={summary.get('final_rejected_count')} "
        f"routed={summary.get('routed_count')}"
    )
    print(
        f"镜像: copied={summary.get('mirror_selected_count')} "
        f"skipped={summary.get('mirror_skip_count')} batches={summary.get('batch_count')}"
    )
    if result.get("consistency"):
        consistency = result["consistency"]
        cs = consistency["summary"]
        print(
            f"一致性: {'PASS' if consistency['all_consistent'] else 'FAIL'} "
            f"consistent_batches={cs['consistent_batch_count']}/{cs['batch_count']} "
            f"missing={cs['missing_message_count']} duplicate_ids={cs['duplicate_message_count']} "
            f"extra={cs['unexpected_receipt_message_count']}"
        )
        first = cs.get("first_inconsistent")
        if first:
            print(
                f"首个不一致: batch={first['batch_no']} message={first['message_id']} "
                f"type={first['issue_type']} terminal={first['terminal_id']} version={first['firmware_version']}"
            )
    if result.get("expected_verification"):
        verification = result["expected_verification"]
        print(
            f"真值核对: {'PASS' if verification['passed'] else 'FAIL'} "
            f"messages={verification['checked_message_count']} batches={verification['checked_batch_count']} "
            f"mismatches={verification['mismatch_count']}"
        )
    if result.get("ledger_path"):
        print(f"账目: {result['ledger_path']}")
    report_path = Path(result["output_dir"]) / "report.md" if result.get("output_dir") else None
    print(f"报告: {report_path or '-'}")
    print("=" * 72)


def _print_diagnostic_summary(result: dict[str, Any]) -> None:
    view = result.get("terminal_view") or {}
    summary = view.get("summary", {})
    print(
        f"终端诊断: terminals={view.get('terminal_count')} healthy={summary.get('healthy_terminal_count')} "
        f"mirror_issue_terminals={summary.get('mirror_issue_terminal_count')} "
        f"route_deviation_terminals={summary.get('route_deviation_terminal_count')}"
    )
    for item in view.get("inconsistent_terminals", []):
        issues = ", ".join(
            f"batch {issue['batch_no']}:{issue['message_id']}({issue['issue_type']})"
            for issue in item["issues"][:5]
        )
        print(
            f"- {item['terminal_id']} [{item['classification']}] "
            f"batches={item['inconsistent_batch_numbers']} versions={item['firmware_version_groups']} "
            f"issues={item['issue_count']} route_deviations={item['route_deviation_count']}"
        )
        if issues:
            print(f"    {issues}")


def cmd_generate(args: argparse.Namespace) -> int:
    if args.both:
        paths = generate_both_samples(args.seed, args.samples_dir)
        print("已生成确定性样本：")
        for profile, path in paths.items():
            print(f"- {profile}: {path}")
        return 0
    path = generate_sample(args.seed, args.out, args.profile)
    print(f"已生成 {args.profile} 样本: {path} (seed={args.seed})")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    ledger_path = args.ledger or str(Path(args.output) / "ledger.sqlite3")
    result = run_pipeline(
        args.input,
        args.output,
        persist_ledger=not args.no_ledger,
        ledger_path=ledger_path,
    )
    if result["status"] == "config_invalid":
        print("[RUN-FAILED] 配置或目标清单校验未通过，消息未进入路由。", file=sys.stderr)
        _print_config_errors(result)
        return 2
    _print_run_summary(result)
    _print_diagnostic_summary(result)
    if args.strict and (
        not result["consistency"]["all_consistent"]
        or (result.get("expected_verification") and not result["expected_verification"]["passed"])
    ):
        return 1
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    ledger_path = args.ledger or str(Path(args.output) / "ledger.sqlite3")
    result = run_pipeline(
        args.input,
        args.output,
        persist_ledger=not args.no_ledger,
        ledger_path=ledger_path,
    )
    if result["status"] == "config_invalid":
        _print_config_errors(result)
        return 2
    verification = result.get("expected_verification")
    if verification is None:
        print("[VERIFY-FAILED] 输入目录缺少 expected.json，无法核对内嵌真值。", file=sys.stderr)
        return 2
    _print_json(verification)
    integrity = result["partition_integrity"]
    integrity_ok = (
        integrity["unique_message_count"] == integrity["total_assignments"]
        and not integrity["overlapping_message_ids"]
        and integrity["counts_match"]
        and integrity["sequence_monotonic"]
    )
    print(f"批次划分完整性: {'PASS' if integrity_ok else 'FAIL'} {json.dumps(integrity, ensure_ascii=False)}")
    if args.require_consistency and not result["consistency"]["all_consistent"]:
        print("[VERIFY-FAILED] 影子回执一致性未通过。", file=sys.stderr)
        return 1
    return 0 if verification["passed"] and integrity_ok else 1


def cmd_diagnose(args: argparse.Namespace) -> int:
    ledger_path = args.ledger or str(Path(args.output) / "ledger.sqlite3")
    result = run_pipeline(
        args.input,
        args.output,
        persist_ledger=not args.no_ledger,
        ledger_path=ledger_path,
    )
    if result["status"] == "config_invalid":
        _print_config_errors(result)
        return 2
    _print_run_summary(result)
    _print_diagnostic_summary(result)
    if args.terminal:
        view = next(
            (item for item in result["terminal_view"]["terminal_views"] if item["terminal_id"] == args.terminal),
            None,
        )
        if view is None:
            print(f"[DIAGNOSE-FAILED] 找不到终端 {args.terminal}", file=sys.stderr)
            return 2
        _print_json(view)
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    ledger = Ledger(args.ledger)
    try:
        if args.terminal:
            payload = ledger.query_terminal(args.terminal, args.run_id)
        elif args.batch is not None:
            payload = ledger.query_batch(args.batch, args.run_id)
        elif args.message:
            payload = ledger.query_message(args.message, args.run_id)
        else:
            print("query 需要 --terminal、--batch 或 --message 之一", file=sys.stderr)
            return 2
    except LedgerNotFound as exc:
        print(f"[QUERY-FAILED] {exc}", file=sys.stderr)
        return 2

    if args.format == "json":
        _print_json(payload)
        return 0

    print(f"run_id={payload['run_id']} query={payload['query_type']}")
    if args.terminal:
        print(f"终端: {payload['terminal_id']} 消息数: {payload['message_count']}")
        for message in payload["messages"]:
            print(
                f"  #{message['source_index']:03d} {message['message_id']} "
                f"{message['logical_time']} bucket={message['routing_bucket']} "
                f"rule={message['rule_id']} target={message['target_service_id']} "
                f"decision={message['route_decision']} mirror={message['mirror_selected']} "
                f"mirror_rule={message['mirror_rule_id']} batch={message['batch_no']}"
            )
    elif args.batch is not None:
        batch = payload["batch"]
        print(f"批次 {batch['batch_no']} ({batch['batch_code']}) count={batch['message_count']}")
        print(f"时间范围: {batch['first_logical_time']} .. {batch['last_logical_time']}")
        if payload["consistency_report"]:
            report = payload["consistency_report"]
            print(f"一致性: {report['status']} first={report['first_inconsistent_message_id']}")
        for message in payload["messages"]:
            print(f"  {message['message_id']} terminal={message['terminal_id']} version={message['firmware_version']}")
    else:
        message = payload["message"]
        for key in (
            "message_id",
            "terminal_id",
            "firmware_version",
            "config_digest",
            "logical_time",
            "routing_bucket",
            "rule_id",
            "target_service_id",
            "route_decision",
            "mirror_selected",
            "mirror_rule_id",
            "mirror_sample",
            "batch_no",
        ):
            print(f"{key}: {message.get(key)}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    paths = generate_both_samples(args.seed, args.samples_dir)
    clean_result = run_pipeline(paths["clean"], "output/default", run_id="DEMO-CLEAN")
    fault_result = run_pipeline(paths["fault_demo"], "output/fault_demo", run_id="DEMO-FAULT")
    print("\n--- 干净样本 ---")
    _print_run_summary(clean_result)
    print("\n--- 故障注入样本 ---")
    _print_run_summary(fault_result)
    _print_diagnostic_summary(fault_result)
    print("\n下一步：")
    print("  python main.py verify --input samples/default --output output/default")
    print("  python main.py query --terminal GH-T-013")
    print("  python main.py query --batch 1 --ledger output/fault_demo/ledger.sqlite3")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="温室灰度路由与镜像核验内核（Python 标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成确定性样本")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--out", default="samples/default", help="单个样本输出目录")
    generate.add_argument("--profile", choices=("clean", "fault"), default="clean")
    generate.add_argument("--both", action="store_true", help="同时生成 default 与 fault_demo")
    generate.add_argument("--samples-dir", default="samples")
    generate.set_defaults(func=cmd_generate)

    run = subparsers.add_parser("run", help="运行完整核验流水线")
    run.add_argument("--input", default="samples/default")
    run.add_argument("--output", default="output/default")
    run.add_argument("--ledger", default=None)
    run.add_argument("--no-ledger", action="store_true")
    run.add_argument("--strict", action="store_true", help="一致性或真值失败时返回退出码 1")
    run.set_defaults(func=cmd_run)

    verify = subparsers.add_parser("verify", help="逐条核对内嵌真值与独立哈希")
    verify.add_argument("--input", default="samples/default")
    verify.add_argument("--output", default="output/default")
    verify.add_argument("--ledger", default=None)
    verify.add_argument("--no-ledger", action="store_true")
    verify.add_argument("--require-consistency", action="store_true")
    verify.set_defaults(func=cmd_verify)

    diagnose = subparsers.add_parser("diagnose", help="运行并输出终端诊断视图")
    diagnose.add_argument("--input", default="samples/default")
    diagnose.add_argument("--output", default="output/default")
    diagnose.add_argument("--ledger", default=None)
    diagnose.add_argument("--no-ledger", action="store_true")
    diagnose.add_argument("--terminal", default=None)
    diagnose.set_defaults(func=cmd_diagnose)

    query = subparsers.add_parser("query", help="从 SQLite 账目回溯消息、终端或批次")
    query.add_argument("--ledger", default="output/default/ledger.sqlite3")
    query.add_argument("--run-id", default=None)
    query.add_argument("--terminal", default=None)
    query.add_argument("--batch", type=int, default=None)
    query.add_argument("--message", default=None)
    query.add_argument("--format", choices=("json", "table"), default="json")
    query.set_defaults(func=cmd_query)

    demo = subparsers.add_parser("demo", help="生成两套样本并运行干净/故障演示")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument("--samples-dir", default="samples")
    demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
