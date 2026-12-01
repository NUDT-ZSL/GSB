#!/usr/bin/env python3
"""Command-line entry point for the pathology slide cache kernel.

Examples:
    python3 main.py generate
    python3 main.py analyze
    python3 main.py audit
    python3 main.py incremental
    python3 main.py verify
    python3 main.py all
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from pathology_kernel.audit import audit_directory
from pathology_kernel.generator import generate_sample
from pathology_kernel.incremental import run_all_scenarios
from pathology_kernel.io_utils import load_dataset, write_json
from pathology_kernel.pipeline import analyze_dataset
from pathology_kernel.report import write_report
from pathology_kernel.verify import run_verification
from pathology_kernel.policy import SEED

ROOT = Path(__file__).resolve().parent
DEFAULT_DATA_DIR = ROOT / "data"
DEFAULT_OUTPUT_DIR = ROOT / "output"


def add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR), help="输入数据根目录")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR), help="结构化输出目录")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pathology-kernel",
        description="病理切片缓存热点、归属账目与失败归因内核（仅标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="按固定种子生成四类输入与真值")
    add_common_arguments(generate_parser)
    generate_parser.add_argument("--seed", type=int, default=20261202)

    analyze_parser = subparsers.add_parser("analyze", help="运行主处理链并输出 analysis.json")
    add_common_arguments(analyze_parser)

    audit_parser = subparsers.add_parser("audit", help="运行独立归属与聚合复算")
    add_common_arguments(audit_parser)

    incremental_parser = subparsers.add_parser(
        "incremental", help="运行新增事件、容量修正和作业改派的局部/全量比对"
    )
    add_common_arguments(incremental_parser)

    verify_parser = subparsers.add_parser("verify", help="按内嵌真值执行完整验收")
    add_common_arguments(verify_parser)

    all_parser = subparsers.add_parser("all", help="生成样本、分析、审计、局部比对和验收")
    add_common_arguments(all_parser)
    all_parser.add_argument("--seed", type=int, default=20261202)
    return parser


def run_generate(args: argparse.Namespace) -> int:
    summary = generate_sample(Path(args.data_dir), seed=args.seed)
    print("生成完成：")
    for key, value in summary.items():
        print(f"  {key}: {value}")
    return 0


def run_analyze(args: argparse.Namespace) -> dict:
    data_dir = Path(args.data_dir)
    output_dir = Path(args.output_dir)
    dataset = load_dataset(data_dir / "input")
    result = analyze_dataset(dataset)
    write_json(output_dir / "analysis.json", result)
    report_path = write_report(output_dir, result)
    summary = result["summary"]
    print(f"分析完成：{summary['event_record_count']} 条事件，{summary['ranked_shard_count']} 个分片")
    print(f"  热点 Top {result['policy']['hot_top_n']}: "
          + ", ".join(item["shard_id"] for item in result["hot_ranking"][: result["policy"]["hot_top_n"]]))
    print(f"  归属问题 {summary['attribution_issue_count']} 条；标记冲突 {summary['marker_conflict_count']} 条")
    print(f"  失败归因：回源超时 {summary['origin_timeout_count']}，节点失联 {summary['node_unreachable_count']}")
    print(f"  守恒检查：{'通过' if result['conservation']['passed'] else '未通过'}")
    print(f"  输出：{output_dir / 'analysis.json'}")
    print(f"  报告：{report_path}")
    return result


def run_audit(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    output_dir = Path(args.output_dir)
    dataset = load_dataset(data_dir / "input")
    result = analyze_dataset(dataset)
    audit = audit_directory(data_dir, result)
    write_json(output_dir / "audit.json", audit)
    print(audit["conclusion"])
    print(f"独立审计：{'通过' if audit['passed'] else '未通过'}")
    print(f"输出：{output_dir / 'audit.json'}")
    return 0 if audit["passed"] else 1


def run_incremental(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    output_dir = Path(args.output_dir)
    dataset = load_dataset(data_dir / "input")
    base_result = analyze_dataset(dataset)
    report = run_all_scenarios(data_dir, dataset, base_result)
    write_json(output_dir / "incremental_comparison.json", report)
    for scenario in report["scenarios"]:
        comparison = scenario["shard_comparison"]
        print(
            f"{scenario['scenario_id']}: 影响 {len(scenario['affected_shard_ids'])} 分片，"
            f"逐分片比对 {comparison['compared_shard_count']}，"
            f"分歧 {comparison['divergent_shard_count']}，"
            f"全局一致={scenario['all_match']}"
        )
        if comparison["first_divergent_shard_id"]:
            print(f"  首个分歧：{comparison['first_divergent_shard_id']} {comparison['first_difference']}")
    print(f"输出：{output_dir / 'incremental_comparison.json'}")
    return 0 if report["all_scenarios_match"] else 1


def run_verify(args: argparse.Namespace) -> int:
    report = run_verification(Path(args.data_dir), Path(args.output_dir))
    print(f"验收检查 {report['passed_check_count']}/{report['check_count']} 通过")
    for check in report["checks"]:
        marker = "PASS" if check["passed"] else "FAIL"
        print(f"  [{marker}] {check['check_id']}: {check['name']}")
        if not check["passed"]:
            print(f"    detail: {check['detail']}")
    print(f"验收结论：{'全部通过' if report['passed'] else '存在失败'}")
    print(f"输出：{Path(args.output_dir) / 'verification.json'}")
    return 0 if report["passed"] else 1


def run_all(args: argparse.Namespace) -> int:
    data_dir = Path(args.data_dir)
    output_dir = Path(args.output_dir)
    generate_sample(data_dir, seed=args.seed)

    dataset = load_dataset(data_dir / "input")
    result = analyze_dataset(dataset)
    write_json(output_dir / "analysis.json", result)

    audit = audit_directory(data_dir, result)
    write_json(output_dir / "audit.json", audit)

    incremental = run_all_scenarios(data_dir, dataset, result)
    write_json(output_dir / "incremental_comparison.json", incremental)

    verification = run_verification(data_dir, output_dir)
    write_report(output_dir, result, audit, incremental)

    print("=== 交付流水线完成 ===")
    print(f"分析守恒：{'通过' if result['conservation']['passed'] else '未通过'}")
    print(f"独立审计：{'通过' if audit['passed'] else '未通过'}")
    print(f"局部重算：{'全部无分歧' if incremental['all_scenarios_match'] else '存在分歧'}")
    print(f"真值验收：{'全部通过' if verification['passed'] else '存在失败'}")
    print(f"结构化结果目录：{output_dir}")
    print(f"人类可读报告：{output_dir / 'report.md'}")
    return 0 if verification["passed"] and audit["passed"] and incremental["all_scenarios_match"] else 1


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        return run_all(
            argparse.Namespace(
                command="all",
                data_dir=str(DEFAULT_DATA_DIR),
                output_dir=str(DEFAULT_OUTPUT_DIR),
                seed=SEED,
            )
        )
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        return run_generate(args)
    if args.command == "analyze":
        run_analyze(args)
        return 0
    if args.command == "audit":
        return run_audit(args)
    if args.command == "incremental":
        return run_incremental(args)
    if args.command == "verify":
        return run_verify(args)
    if args.command == "all":
        return run_all(args)
    parser.error(f"未知命令：{args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
