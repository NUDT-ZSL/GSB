from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .consistency import compare_report_files
from .errors import GuardRequestError
from .runner import evaluate_case_directory, evaluate_terminal
from .utils import dump_json


def _print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=False))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="layer-integrity-guard",
        description="按依赖拓扑序校验模型制品分层、诊断缓存故障并裁决装载/补取/回退",
    )
    parser.add_argument("--case-dir", help="案件目录（可直接在顶层使用）")
    parser.add_argument("--manifest", help="制品分层清单路径（单终端模式）")
    parser.add_argument("--cache", help="终端缓存状态路径（单终端模式）")
    parser.add_argument("--history", help="历史版本覆盖清单路径（单终端模式）")
    parser.add_argument("--event", help="课堂事件期望版本路径（单终端模式）")
    parser.add_argument("--output", help="JSON 报告输出路径")
    subparsers = parser.add_subparsers(dest="command")

    verify = subparsers.add_parser("verify", help="校验单个终端")
    verify.add_argument("--manifest", required=True)
    verify.add_argument("--cache", required=True)
    verify.add_argument("--history", required=True)
    verify.add_argument("--event", required=True)
    verify.add_argument("--output")

    case = subparsers.add_parser("case", help="校验案件目录下全部终端")
    case.add_argument("--case-dir", required=True)
    case.add_argument("--output")

    compare = subparsers.add_parser("compare", help="比较两次运行报告")
    compare.add_argument("--run-a", required=True)
    compare.add_argument("--run-b", required=True)
    compare.add_argument("--output")

    parser.set_defaults(command=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "verify":
            report = evaluate_terminal(
                args.manifest, args.cache, args.history, args.event
            )
        elif args.command == "compare":
            report = compare_report_files(args.run_a, args.run_b)
        elif args.case_dir:
            report = evaluate_case_directory(args.case_dir)
        elif args.manifest and args.cache and args.history and args.event:
            report = evaluate_terminal(
                args.manifest, args.cache, args.history, args.event
            )
        else:
            parser.print_help()
            return 2

        if args.output:
            dump_json(args.output, report)
            print(f"报告已写入: {Path(args.output).resolve()}", file=sys.stderr)
        else:
            _print_json(report)
        return 0
    except GuardRequestError as exc:
        error_payload = exc.to_dict()
        if getattr(args, "output", None):
            dump_json(args.output, error_payload)
            print(f"拒绝结果已写入: {Path(args.output).resolve()}", file=sys.stderr)
        else:
            _print_json(error_payload)
        return 3 if exc.business_code == "E_DEP_BROKEN" else 2


if __name__ == "__main__":
    raise SystemExit(main())
