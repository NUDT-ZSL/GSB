"""Command-line interface for deterministic draw simulation and audits."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .comparison import (
    build_parameter_comparison,
    build_single_run_comparison_report,
    render_parameter_comparison_markdown,
)
from .errors import InputError
from .model import (
    load_event_pool,
    load_guarantee_config,
    parse_id_list,
    resolve_rare_policy,
)
from .reporting import write_json, write_text
from .timeline import render_timeline
from .workflow import RunRequest, execute_run


def positive_integer(value: str) -> int:
    try:
        parsed = int(value, 10)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"必须是正整数: {value}") from exc
    if parsed <= 0:
        raise argparse.ArgumentTypeError(f"必须是正整数: {value}")
    return parsed


def nonnegative_float(value: str) -> float:
    try:
        parsed = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"必须是非负数字: {value}") from exc
    if parsed < 0 or parsed != parsed:
        raise argparse.ArgumentTypeError(f"必须是非负有限数字: {value}")
    return parsed


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="draw_simulator.py",
        description="固定种子加权抽取、保底核验、频率偏差与参数对比工具。",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run",
        help="运行抽取模拟并生成记录、偏差、合规、时间轴和可选对比报告。",
    )
    run_parser.add_argument("--seed", required=True, type=int, help="固定随机种子（整数）")
    run_parser.add_argument("--events", required=True, help="events.json 事件池路径")
    run_parser.add_argument("--threshold", required=True, type=positive_integer, help="保底阈值 N")
    run_parser.add_argument("--draws", required=True, type=positive_integer, help="抽取次数")
    run_parser.add_argument("--output-dir", required=True, help="结果输出目录")
    run_parser.add_argument("--guarantee-config", default=None, help="保底参数 JSON 配置路径")
    run_parser.add_argument("--rare-ids", default=None, help="显式稀有事件 ID，逗号分隔；覆盖配置")
    run_parser.add_argument("--rare-rarity", default=None, help="按稀有度标签选择稀有集合，默认 rare")
    run_parser.add_argument("--tolerance", type=nonnegative_float, default=None, help="相对偏差容差，默认 0.20")
    run_parser.add_argument(
        "--tolerance-mode",
        choices=["relative", "absolute_frequency"],
        default=None,
        help="容差比较方式：relative=相对期望次数偏差（默认）；absolute_frequency=绝对频率差",
    )
    run_parser.add_argument("--timeline-width", type=positive_integer, default=None, help="时间轴每块轮数")
    run_parser.add_argument("--timeline-start", type=positive_integer, default=None, help="局部时间轴起始轮")
    run_parser.add_argument("--timeline-end", type=positive_integer, default=None, help="局部时间轴结束轮")
    run_parser.add_argument("--compare-events", default=None, help="调整后事件池路径；提供后启用参数对比")
    run_parser.add_argument("--compare-threshold", type=positive_integer, default=None, help="调整后保底阈值")
    run_parser.add_argument("--compare-guarantee-config", default=None, help="调整后保底配置")
    run_parser.add_argument("--compare-rare-ids", default=None, help="调整后显式稀有事件 ID")
    run_parser.add_argument("--compare-rare-rarity", default=None, help="调整后稀有度标签")
    run_parser.add_argument("--compare-output-dir", default=None, help="调整后运行输出目录")

    timeline_parser = subparsers.add_parser(
        "timeline",
        help="从已有 draw_records.json 渲染指定轮次范围的文本时间轴。",
    )
    timeline_parser.add_argument("--records", required=True, help="draw_records.json 路径")
    timeline_parser.add_argument("--events", required=True, help="对应事件池路径")
    timeline_parser.add_argument("--guarantee-config", default=None, help="保底参数配置路径")
    timeline_parser.add_argument("--rare-ids", default=None, help="显式稀有事件 ID，逗号分隔")
    timeline_parser.add_argument("--rare-rarity", default=None, help="稀有度标签，默认 rare")
    timeline_parser.add_argument("--start", type=positive_integer, default=1, help="起始轮次")
    timeline_parser.add_argument("--end", type=positive_integer, default=None, help="结束轮次")
    timeline_parser.add_argument("--width", type=positive_integer, default=24, help="每块轮数")
    timeline_parser.add_argument("--output", default=None, help="写入文件；缺省输出到标准输出")

    return parser


def _print_run_summary(bundle: dict) -> None:
    paths = bundle["paths"]
    compliance = bundle["compliance_report"]
    frequency = bundle["frequency_report"]
    print("抽取模拟完成")
    print(f"  输出目录: {bundle['output_dir']}")
    print(f"  逐次记录: {paths['records']}")
    print(f"  偏差报告: {paths['frequency_markdown']}")
    print(f"  符合性清单: {paths['compliance_markdown']}")
    print(f"  文本时间轴: {paths['timeline']}")
    print(
        f"  合规状态: {compliance['status']}；"
        f"违规 {compliance['violation_count']} 条；"
        f"保底触发 {compliance['trigger_count']} 次"
    )
    outside = frequency["summary"]["outside_tolerance_event_ids"]
    print(f"  超出容差事件: {', '.join(map(str, outside)) if outside else '无'}")
    for warning in bundle["simulation"]["warnings"]:
        print(f"  告警 [{warning['code']}]: {warning['message']}")


def run_command(args: argparse.Namespace) -> int:
    try:
        base_request = RunRequest(
            seed=args.seed,
            events_path=args.events,
            threshold=args.threshold,
            draws=args.draws,
            output_dir=args.output_dir,
            guarantee_config_path=args.guarantee_config,
            rare_ids=parse_id_list(args.rare_ids),
            rare_rarity=args.rare_rarity,
            tolerance=args.tolerance,
            tolerance_mode=args.tolerance_mode,
            timeline_start=args.timeline_start,
            timeline_end=args.timeline_end,
            timeline_width=args.timeline_width,
        )
        base_bundle = execute_run(base_request)
        _print_run_summary(base_bundle)

        comparison_json_path = Path(args.output_dir) / "parameter_comparison.json"
        comparison_md_path = comparison_json_path.with_suffix(".md")

        if args.compare_events is not None or args.compare_threshold is not None:
            compare_events = args.compare_events or args.events
            compare_threshold = (
                args.compare_threshold
                if args.compare_threshold is not None
                else args.threshold
            )
            compare_output_dir = args.compare_output_dir or str(
                Path(args.output_dir) / "adjusted"
            )
            adjusted_request = RunRequest(
                seed=args.seed,
                events_path=compare_events,
                threshold=compare_threshold,
                draws=args.draws,
                output_dir=compare_output_dir,
                guarantee_config_path=(
                    args.compare_guarantee_config or args.guarantee_config
                ),
                rare_ids=parse_id_list(args.compare_rare_ids),
                rare_rarity=args.compare_rare_rarity,
                tolerance=args.tolerance,
                tolerance_mode=args.tolerance_mode,
                timeline_width=args.timeline_width,
            )
            adjusted_bundle = execute_run(adjusted_request)
            comparison = build_parameter_comparison(base_bundle, adjusted_bundle)
            write_json(comparison_json_path, comparison)
            write_text(
                comparison_md_path,
                render_parameter_comparison_markdown(comparison),
            )
            divergence = comparison["sequence_divergence"]
            print("参数对比完成")
            print(f"  对比报告: {comparison_md_path}")
            print(
                f"  保底触发: {comparison['trigger_comparison']['trigger_count_before']} -> "
                f"{comparison['trigger_comparison']['trigger_count_after']}"
            )
            first_round = divergence["first_sequence_divergence_round"]
            print(
                "  首次序列分叉: "
                + (f"第 {first_round} 轮" if first_round is not None else "未分叉")
            )
        else:
            comparison = build_single_run_comparison_report(base_bundle)
            write_json(comparison_json_path, comparison)
            write_text(
                comparison_md_path,
                render_parameter_comparison_markdown(comparison),
            )
            print(f"  参数对比占位报告: {comparison_md_path}")
            print("  提示: 追加 --compare-events/--compare-threshold 可生成真实前后对比。")

        return 0
    except InputError as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print(f"运行错误: {exc}", file=sys.stderr)
        return 1


def timeline_command(args: argparse.Namespace) -> int:
    try:
        records_path = Path(args.records)
        records_data = json.loads(records_path.read_text(encoding="utf-8"))
        if isinstance(records_data, dict):
            records = records_data.get("records")
            if not isinstance(records, list):
                raise InputError("记录文件必须是记录数组，或包含 records 数组的对象")
        elif isinstance(records_data, list):
            records = records_data
        else:
            raise InputError("抽取记录文件格式无效")

        events = load_event_pool(args.events)
        config = load_guarantee_config(args.guarantee_config)
        rare_ids = parse_id_list(args.rare_ids)
        if rare_ids is None:
            rare_ids = config.get("rare_ids")
        rare_rarity = args.rare_rarity or config.get("rare_rarity", "rare")
        policy = resolve_rare_policy(
            events,
            rare_ids=rare_ids,
            rare_rarity=rare_rarity,
        )
        timeline = render_timeline(
            records,
            events,
            policy.rare_ids,
            start_round=args.start,
            end_round=args.end,
            chunk_width=args.width,
        )
        if args.output:
            output_path = write_text(args.output, timeline)
            print(f"时间轴已写入: {output_path}")
        else:
            print(timeline, end="")
        return 0
    except InputError as exc:
        print(f"输入错误: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"文件错误: {exc}", file=sys.stderr)
        return 1


def main(argv: Sequence[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if raw_argv and raw_argv[0] not in {"run", "timeline"} and raw_argv[0] not in {
        "-h",
        "--help",
    }:
        raw_argv.insert(0, "run")

    parser = build_parser()
    if not raw_argv:
        parser.print_help()
        return 0

    args = parser.parse_args(raw_argv)
    if args.command == "timeline":
        return timeline_command(args)
    return run_command(args)
