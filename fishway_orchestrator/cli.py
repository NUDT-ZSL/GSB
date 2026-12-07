from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .common import load_json, write_json_atomic
from .diagnostics import render_diagnostic_markdown
from .engine import pipeline_summary, run_pipeline
from .generator import DEFAULT_SEED, generate_bundle
from .ledger import load_ledger, query_ledger
from .reporting import write_bundle_reports

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_STATE_PATH = PROJECT_ROOT / "state" / "tombstone_ledger.json"
DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "output"


def _load_optional_json(path: Optional[str]) -> Optional[Dict[str, Any]]:
    if not path or not os.path.exists(path):
        return None
    return load_json(path)


def _print_json(data: Any) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False))


def _print_run_summary(bundle: Dict[str, Any], paths: Optional[Dict[str, str]] = None) -> None:
    summary = pipeline_summary(bundle)
    lineage = summary["lineage"]
    notifications = summary["notifications"]
    tombstones = summary["tombstones"]
    reconciliation = summary["reconciliation"]

    print("=" * 72)
    print(f"鱼道配置订阅分发编排完成，逻辑时刻 T={bundle['evaluation_logical_time']}")
    print(
        f"谱系：{lineage['config_count']} 个配置项，{lineage['accepted_version_count']} 个接受版本，"
        f"{lineage['withdrawal_count']} 个撤回事件，{lineage['rejection_count']} 条拒绝"
    )
    print(
        f"通知：新增 {notifications['add_count']}，修改 {notifications['modify_count']}，"
        f"撤回 {notifications['withdraw_count']}，已一致 {notifications['up_to_date_count']}，"
        f"异常读版本 {notifications['issue_count']}"
    )
    for notification in bundle["notifications"]["notifications"]:
        target = (
            f"v{notification['to_version']}"
            if notification["to_version"] is not None
            else f"撤回事件 {notification['withdrawal_event_id']}"
        )
        source = f"v{notification['from_version']}" if notification["from_version"] is not None else "无读版本"
        print(
            f"  - [{notification['kind']:>7}] {notification['section_id']}/"
            f"{notification['terminal_id']} {notification['config_id']}: {source} -> {target} "
            f"({notification['decision_basis_code']} @{notification['decision_logical_time']})"
        )

    print(
        f"墓碑：保护 {tombstones['protected_count']}，清理前可清理候选 {tombstones.get('evaluated_cleanable_count', tombstones['cleanable_count'])}，"
        f"延迟 {tombstones['delayed_count']}，已清理 {tombstones['cleaned_count']}；"
        f"本次新清理 {tombstones.get('newly_cleaned_count', 0)}"
    )
    for tombstone in bundle["tombstones"]["tombstones"]:
        cleanup_time = (tombstone.get("cleanup") or {}).get("cleaned_at_logical_time")
        print(
            f"  - [{tombstone['status']:>8}] {tombstone['tombstone_id']} "
            f"withdraw@{tombstone['withdrawn_at']} live_refs={tombstone['live_ref_count']} "
            f"residual={tombstone['residual_reference_count']} alt_ok={tombstone['alternative_ok']} "
            f"cleanup_at={cleanup_time}"
        )

    print(
        f"核验：活跃订阅关系 {reconciliation['active_items']}，一致 {reconciliation['consistent_count']}，"
        f"不一致 {reconciliation['inconsistent_count']}，归因 {reconciliation['attribution_counts']}"
    )
    for item in bundle["reconciliation"]["inconsistent_items"]:
        print(
            f"  ! {item['section_id']}/{item['terminal_id']} {item['config_id']} -> "
            f"{item['attribution']}"
        )
        print(f"    {item.get('diagnosis', '')}")

    verification = bundle.get("verification")
    if verification is not None:
        status = "PASS" if verification["passed"] else "FAIL"
        print(f"真值核对：{status}（{verification['check_passed']}/{verification['check_total']} 项通过）")
        if not verification["passed"]:
            for check in verification["checks"]:
                if not check["passed"]:
                    print(f"  - FAIL {check['name']}: {check['message']}")

    if paths:
        print("报告：")
        for label, path in paths.items():
            print(f"  - {label}: {path}")
    print("=" * 72)


def cmd_generate(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    sample, truth = generate_bundle(args.seed)
    sample_path = data_dir / "sample_input.json"
    truth_path = data_dir / "ground_truth.json"
    write_json_atomic(str(sample_path), sample)
    write_json_atomic(str(truth_path), truth)
    print(f"已用固定种子 {args.seed} 生成确定性样本：{sample_path}")
    print(f"已写入内嵌真值：{truth_path}")
    print("覆盖：乱序提交、重复版本号、撤回后恢复、终端中途订阅、保护/清理/延迟分支与三类归因。")
    return 0


def _execute_run(args: argparse.Namespace, write_reports: bool = True) -> tuple[Dict[str, Any], Optional[Dict[str, str]]]:
    sample = load_json(args.input)
    truth = _load_optional_json(getattr(args, "truth", None))
    bundle = run_pipeline(
        sample=sample,
        truth=truth,
        state_path=args.state,
        now=getattr(args, "now", None),
        reset_state=bool(getattr(args, "reset_state", False)),
        persist_state=True,
    )
    paths = write_bundle_reports(args.output_dir, bundle) if write_reports else None
    return bundle, paths


def cmd_run(args: argparse.Namespace) -> int:
    bundle, paths = _execute_run(args)
    _print_run_summary(bundle, paths)
    verification = bundle.get("verification")
    if verification is not None and not verification["passed"]:
        return 1
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    args.output_dir = args.output_dir or str(DEFAULT_OUTPUT_DIR)
    bundle, paths = _execute_run(args)
    verification = bundle.get("verification")
    if verification is None:
        print("未提供真值文件，无法执行真值核对。")
        return 2
    verification_path = Path(args.output_dir) / "verification_report.json"
    write_json_atomic(str(verification_path), verification)
    _print_run_summary(bundle, paths)
    print(f"核验报告：{verification_path}")
    return 0 if verification["passed"] else 1


def cmd_diagnose(args: argparse.Namespace) -> int:
    sample = load_json(args.input)
    bundle = run_pipeline(
        sample=sample,
        truth=None,
        state_path=args.state,
        now=getattr(args, "now", None),
        reset_state=bool(getattr(args, "reset_state", False)),
        persist_state=True,
    )
    markdown = render_diagnostic_markdown(bundle["diagnostic"], args.section)
    if args.section:
        print(markdown)
        return 0
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = output_dir / "diagnostic_view.md"
    markdown_path.write_text(markdown, encoding="utf-8")
    write_bundle_reports(str(output_dir), bundle)
    print(f"诊断视图已写入：{markdown_path}")
    print("可使用 `python -m fishway_orchestrator.cli diagnose --section S01` 查看单个断面。")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    ledger = load_ledger(args.state)
    result = query_ledger(
        ledger,
        config_id=args.config,
        terminal_id=args.terminal,
        at_time=args.at_time,
    )
    _print_json(result)
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    generate_args = argparse.Namespace(seed=args.seed, data_dir=str(DEFAULT_DATA_DIR))
    if cmd_generate(generate_args) != 0:
        return 1
    run_args = argparse.Namespace(
        input=str(DEFAULT_DATA_DIR / "sample_input.json"),
        truth=str(DEFAULT_DATA_DIR / "ground_truth.json"),
        state=str(DEFAULT_STATE_PATH),
        output_dir=str(DEFAULT_OUTPUT_DIR),
        now=None,
        reset_state=args.reset_state,
    )
    return cmd_run(run_args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m fishway_orchestrator.cli",
        description="鱼道监测平台配置订阅分发编排内核（仅标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="用固定种子生成样本与真值")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    generate_parser.set_defaults(func=cmd_generate)

    run_parser = subparsers.add_parser("run", help="运行完整编排并写出报告/账目")
    run_parser.add_argument("--input", default=str(DEFAULT_DATA_DIR / "sample_input.json"))
    run_parser.add_argument("--truth", default=str(DEFAULT_DATA_DIR / "ground_truth.json"))
    run_parser.add_argument("--state", default=str(DEFAULT_STATE_PATH))
    run_parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    run_parser.add_argument("--now", type=int, default=None)
    run_parser.add_argument("--reset-state", action="store_true")
    run_parser.set_defaults(func=cmd_run)

    verify_parser = subparsers.add_parser("verify", help="使用内嵌真值核对完整链路")
    verify_parser.add_argument("--input", default=str(DEFAULT_DATA_DIR / "sample_input.json"))
    verify_parser.add_argument("--truth", default=str(DEFAULT_DATA_DIR / "ground_truth.json"))
    verify_parser.add_argument("--state", default=str(DEFAULT_STATE_PATH))
    verify_parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    verify_parser.add_argument("--now", type=int, default=None)
    verify_parser.add_argument("--reset-state", action="store_true")
    verify_parser.set_defaults(func=cmd_verify)

    diagnose_parser = subparsers.add_parser("diagnose", help="查看断面诊断视图")
    diagnose_parser.add_argument("--section", default=None, help="只输出指定断面，例如 S01")
    diagnose_parser.add_argument("--input", default=str(DEFAULT_DATA_DIR / "sample_input.json"))
    diagnose_parser.add_argument("--state", default=str(DEFAULT_STATE_PATH))
    diagnose_parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    diagnose_parser.add_argument("--now", type=int, default=None)
    diagnose_parser.add_argument("--reset-state", action="store_true")
    diagnose_parser.set_defaults(func=cmd_diagnose)

    query_parser = subparsers.add_parser("query", help="回查墓碑账目与清理历史")
    query_parser.add_argument("--config", default=None, help="配置项 ID，例如 S01.trigger_threshold")
    query_parser.add_argument("--terminal", default=None, help="终端 ID，例如 T-S01-A")
    query_parser.add_argument("--at-time", type=int, default=None, help="逻辑时刻快照")
    query_parser.add_argument("--state", default=str(DEFAULT_STATE_PATH))
    query_parser.set_defaults(func=cmd_query)

    demo_parser = subparsers.add_parser("demo", help="重新生成样本并运行完整验收")
    demo_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo_parser.add_argument("--reset-state", action="store_true")
    demo_parser.set_defaults(func=cmd_demo)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
