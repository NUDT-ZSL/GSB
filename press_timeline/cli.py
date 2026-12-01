"""Command-line interface for the newspaper timeline workbench."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Sequence

from . import __version__
from .errors import WorkbenchError
from .persistence import replay_graph_file
from .pipeline import DEFAULT_GOLD, DEFAULT_ISSUES, DEFAULT_OCR, DEFAULT_OUTPUT, run_workbench


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m press_timeline",
        description="民国报刊版面 OCR 时间归一、事件梳理与关系图谱工作台（仅标准库）",
    )
    parser.add_argument("--version", action="version", version=f"press-timeline {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="读取三类输入并生成全部结果")
    run_parser.add_argument("--ocr", default=DEFAULT_OCR, help=f"OCR 正文（.txt/.json/.jsonl），默认 {DEFAULT_OCR}")
    run_parser.add_argument("--issues", default=DEFAULT_ISSUES, help=f"刊期对照表 CSV，默认 {DEFAULT_ISSUES}")
    run_parser.add_argument("--gold", default=DEFAULT_GOLD, help=f"金标样本 JSON，默认 {DEFAULT_GOLD}；不存在时跳过自检")
    run_parser.add_argument("--output", default=DEFAULT_OUTPUT, help=f"输出目录，默认 {DEFAULT_OUTPUT}")
    run_parser.add_argument("--tolerance-days", type=int, default=0, help="归一日期端点容差（天），默认 0")

    replay_parser = subparsers.add_parser("replay", help="按版本策略重读关系图并校验字段一致性")
    replay_parser.add_argument("graph", nargs="?", default=f"{DEFAULT_OUTPUT}/relation_graph.json", help="relation_graph.json 路径")
    replay_parser.add_argument("--no-write-check", action="store_true", help="只打印校验结果，不写 replay_check.json")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "run":
            result = run_workbench(
                ocr_path=args.ocr,
                issues_path=args.issues,
                gold_path=args.gold,
                output_dir=args.output,
                tolerance_days=args.tolerance_days,
            )
            counts = result["counts"]
            print("工作台运行完成")
            print(f"输出目录：{result['output_dir']}")
            print(
                "计数："
                f"事件 {counts['events']}，时间条目 {result.get('time_records') and len(result['time_records'])}，"
                f"先后边 {counts['temporal_before_edges']}，共时边 {counts['co_temporal_edges']}，"
                f"共时组 {counts['co_temporal_groups']}，未排序组 {counts['unresolved_groups']}，"
                f"合并簇 {counts['merge_clusters']}，歧义对 {counts['ambiguous_report_pairs']}"
            )
            if result.get("evaluation"):
                evaluation = result["evaluation"]
                print(
                    "自检："
                    f"时间 P={evaluation['time_recognition']['precision']:.4f} "
                    f"R={evaluation['time_recognition']['recall']:.4f} "
                    f"归一准确率={evaluation['normalization']['date_accuracy']} "
                    f"合并正确率={evaluation['merge_judgement']['accuracy']}"
                )
            print(f"重读校验：roundtrip_exact={result['replay_check']['roundtrip_exact']}")
            return 0

        if args.command == "replay":
            check = replay_graph_file(args.graph, write_check=not args.no_write_check)
            print(json.dumps(check, ensure_ascii=False, indent=2))
            return 0

        parser.error(f"未知命令：{args.command}")
        return 2
    except WorkbenchError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"错误：缺少文件：{exc}", file=sys.stderr)
        return 2
