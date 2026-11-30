#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from wheel_review.audit import audit_directory
from wheel_review.evaluator import AnnotationError, evaluate_annotations
from wheel_review.parser import WorkOrderParseError
from wheel_review.report import write_audit_outputs, write_evaluation_outputs
from wheel_review.rules import RuleTableError, load_rule_table


ROOT = Path(__file__).resolve().parent
DEFAULT_WORK_ORDERS = ROOT / "samples" / "work_orders"
DEFAULT_ANNOTATIONS = ROOT / "samples" / "annotations"
DEFAULT_RULES = ROOT / "samples" / "rules" / "state_transitions.csv"
DEFAULT_OUTPUT = ROOT / "output"


def _add_common_paths(parser: argparse.ArgumentParser, include_annotations: bool = False) -> None:
    parser.add_argument(
        "--work-orders",
        type=Path,
        default=DEFAULT_WORK_ORDERS,
        help=f"工单目录（默认：{DEFAULT_WORK_ORDERS}）",
    )
    if include_annotations:
        parser.add_argument(
            "--annotations",
            type=Path,
            default=DEFAULT_ANNOTATIONS,
            help=f"人工标注目录（默认：{DEFAULT_ANNOTATIONS}）",
        )
    parser.add_argument(
        "--rules",
        type=Path,
        default=DEFAULT_RULES,
        help=f"状态转移规则 CSV（默认：{DEFAULT_RULES}）",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"输出目录（默认：{DEFAULT_OUTPUT}）",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="铁路轮对检修工单缺陷抽取、状态时间线与合规审核"
    )
    subparsers = parser.add_subparsers(dest="command")

    audit_parser = subparsers.add_parser("audit", help="审核一批工单")
    _add_common_paths(audit_parser)

    evaluate_parser = subparsers.add_parser("evaluate", help="对人工标注样本评估")
    _add_common_paths(evaluate_parser, include_annotations=True)

    validate_parser = subparsers.add_parser("validate-rules", help="校验规则表格式")
    validate_parser.add_argument("--rules", type=Path, default=DEFAULT_RULES)

    subparsers.add_parser("demo", help="运行审核与评估并写入默认输出目录")
    return parser


def command_audit(args: argparse.Namespace) -> int:
    rules = load_rule_table(args.rules)
    result = audit_directory(args.work_orders, rules)
    write_audit_outputs(result, args.output)
    overview = result["overview"]
    print(
        f"审核完成：{overview['wheel_count']} 个轮对，"
        f"{overview['warning_count']} 条告警，"
        f"{overview['noncompliant_wheel_count']} 个不合规，"
        f"{overview['risk_wheel_count']} 个存在风险。"
    )
    print(f"输出：{args.output / 'audit_result.json'}、{args.output / 'audit_summary.md'}")
    return 0


def command_evaluate(args: argparse.Namespace) -> int:
    evaluation = evaluate_annotations(
        args.work_orders,
        args.annotations,
        args.rules,
    )
    write_evaluation_outputs(evaluation, args.output)
    print(json.dumps(evaluation["baseline"], ensure_ascii=False, indent=2))
    print(f"输出：{args.output / 'evaluation.json'}、{args.output / 'evaluation_summary.md'}")
    return 0


def command_validate_rules(args: argparse.Namespace) -> int:
    table = load_rule_table(args.rules)
    print(f"规则表有效：{len(table.rules)} 条规则，{len(table.columns)} 列。")
    return 0


def command_demo() -> int:
    audit_args = argparse.Namespace(
        work_orders=DEFAULT_WORK_ORDERS,
        rules=DEFAULT_RULES,
        output=DEFAULT_OUTPUT,
    )
    command_audit(audit_args)
    evaluate_args = argparse.Namespace(
        work_orders=DEFAULT_WORK_ORDERS,
        annotations=DEFAULT_ANNOTATIONS,
        rules=DEFAULT_RULES,
        output=DEFAULT_OUTPUT,
    )
    command_evaluate(evaluate_args)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command is None:
        args.command = "demo"
    try:
        if args.command == "audit":
            return command_audit(args)
        if args.command == "evaluate":
            return command_evaluate(args)
        if args.command == "validate-rules":
            return command_validate_rules(args)
        return command_demo()
    except (RuleTableError, WorkOrderParseError, AnnotationError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
