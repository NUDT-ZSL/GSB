"""Command-line entry points for generation, analysis and SQLite trace."""

from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .config import load_config
from .database import query_cycle, query_interval
from .generator import generate_dataset
from .pipeline import run_pipeline


def _print_json(payload: Any) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mooring-link-kernel",
        description="离线船岸双向探测对齐、窗口分级、归因与维护优先级内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="按固定种子生成输入与真值文件")
    generate_parser.add_argument("--config", required=True, help="样例配置 JSON 路径")
    generate_parser.add_argument("--output", required=True, help="生成目录")
    generate_parser.add_argument("--seed", type=int, default=None, help="覆盖配置中的种子")

    run_parser = subparsers.add_parser("run", help="执行完整处理流水线")
    run_parser.add_argument("--config", required=True, help="阈值与规则配置 JSON 路径")
    run_parser.add_argument("--input", required=True, help="生成器输入目录")
    run_parser.add_argument("--output", required=True, help="报告与数据库输出目录")
    run_parser.add_argument("--db-filename", default=None, help="SQLite 文件名")

    query_parser = subparsers.add_parser("query-cycle", help="按链路和周期回溯劣化证据")
    query_parser.add_argument("--db", required=True, help="SQLite 数据库路径")
    query_parser.add_argument("--link", required=True, help="链路 ID，如 MOOR-C03")
    query_parser.add_argument("--cycle", default=None, help="周期 ID，如 C0078")
    query_parser.add_argument("--cycle-index", type=int, default=None, help="周期序号，如 78")

    interval_parser = subparsers.add_parser("query-interval", help="按区间 ID 查询归因与维护条目")
    interval_parser.add_argument("--db", required=True)
    interval_parser.add_argument("--interval", required=True)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        config = load_config(args.config)
        if args.seed is not None:
            config["seed"] = args.seed
        truth = generate_dataset(config, Path(args.output))
        print(
            f"已生成确定性数据集: {args.output} "
            f"(seed={truth['seed']}, probes={truth['input_files']['probes.jsonl']['record_count']})"
        )
        return 0

    if args.command == "run":
        config = load_config(args.config)
        result = run_pipeline(
            config,
            input_dir=Path(args.input),
            output_dir=Path(args.output),
            db_filename=args.db_filename,
        )
        summary = result["summary"]
        print(f"处理完成: {args.output}")
        print(f"SQLite 回溯库: {summary['database']}")
        print(
            "计数: "
            f"接收探针={summary['counts']['probe_received']}, "
            f"拒绝={summary['counts']['rejections']}, "
            f"窗口={summary['counts']['windows']}, "
            f"劣化窗口={summary['counts']['degraded_windows']}, "
            f"区间={summary['counts']['intervals']}, "
            f"维护动作={summary['counts']['maintenance_actions']}"
        )
        for item in summary["maintenance_ranking"]:
            print(
                f"  #{item['rank']} {item['action_id']} {item['link_id']} "
                f"{item['priority']} score={item['priority_score']}"
            )
        return 0

    if args.command == "query-cycle":
        payload = query_cycle(
            Path(args.db),
            link_id=args.link,
            cycle_id=args.cycle,
            cycle_index=args.cycle_index,
        )
        _print_json(payload)
        return 0 if payload.get("found") else 2

    if args.command == "query-interval":
        payload = query_interval(Path(args.db), args.interval)
        _print_json(payload)
        return 0 if payload.get("found") else 2

    parser.error(f"未知命令: {args.command}")
    return 2


if __name__ == "__main__":
    sys.exit(main())
