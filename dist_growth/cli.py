"""Command-line interface for the offline growth-attribution tool."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .analysis import AnalysisOptions, analyze_files
from .generator import generate_bundle
from .reporter import write_reports
from .util import read_json


DEFAULT_SEED = 20261207


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 main.py",
        description=(
            "离线分发实例增长归因工具：稳健斜率、同角色偏离、"
            "发布事件关联、容量耗尽外推与处置排序。"
        ),
    )
    subparsers = parser.add_subparsers(dest="command")

    demo = subparsers.add_parser(
        "demo",
        help="生成确定性样本并立即分析、核对内嵌真值",
    )
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.add_argument(
        "--data-dir", default="samples/demo", help="生成样本输出目录"
    )
    demo.add_argument(
        "--report-dir", default="reports/demo", help="分析报告输出目录"
    )
    demo.add_argument("--sample-count", type=int, default=41)
    demo.add_argument("--interval-seconds", type=int, default=60)
    demo.add_argument("--start-time", type=int, default=1_000_000)
    _add_analysis_overrides(demo)

    generate = subparsers.add_parser(
        "generate", help="只生成固定种子遥测、事件、角色与真值文件"
    )
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument(
        "--output-dir", default="samples/demo", help="样本输出目录"
    )
    generate.add_argument("--sample-count", type=int, default=41)
    generate.add_argument("--interval-seconds", type=int, default=60)
    generate.add_argument("--start-time", type=int, default=1_000_000)

    analyze = subparsers.add_parser(
        "analyze", help="装载输入文件、执行归因并写出报告"
    )
    analyze.add_argument(
        "--input-dir",
        default=None,
        help=(
            "包含 telemetry.json、events.json、roles.json（可选 truth.json）"
            "的目录"
        ),
    )
    analyze.add_argument("--telemetry", default=None)
    analyze.add_argument("--events", default=None)
    analyze.add_argument("--roles", default=None)
    analyze.add_argument(
        "--truth",
        default=None,
        help="真值文件；默认尝试 INPUT/truth.json",
    )
    analyze.add_argument(
        "--output-dir", default="reports/demo", help="报告输出目录"
    )
    analyze.add_argument(
        "--config",
        default=None,
        help="JSON 配置；命令行覆盖值优先",
    )
    analyze.add_argument(
        "--allow-partial",
        action="store_true",
        help="存在装载错误时仍以退出码 0 返回（报告仍会写出）",
    )
    analyze.add_argument(
        "--ignore-truth-failure",
        action="store_true",
        help="真值核对失败时仍以退出码 0 返回",
    )
    analyze.add_argument(
        "--print",
        choices=("summary", "full", "none"),
        default="summary",
        dest="print_mode",
    )
    _add_analysis_overrides(analyze)

    return parser


def _add_analysis_overrides(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--quantile", type=float, default=None)
    parser.add_argument("--window-size", type=int, default=None)
    parser.add_argument("--growth-threshold-ratio", type=float, default=None)
    parser.add_argument("--event-pre-window-seconds", type=int, default=None)
    parser.add_argument("--mad-scale", type=float, default=None)
    parser.add_argument("--zero-mad-variance-floor", type=float, default=None)
    parser.add_argument("--priority-horizon-seconds", type=int, default=None)
    parser.add_argument("--weight-exhaustion", type=float, default=None)
    parser.add_argument("--weight-affected-metrics", type=float, default=None)
    parser.add_argument("--weight-event-strength", type=float, default=None)


def _config_mapping(path: str | None) -> dict[str, Any]:
    if path is None:
        return {}
    payload = read_json(path)
    if not isinstance(payload, dict):
        raise ValueError("配置根节点必须是 JSON 对象")
    if isinstance(payload.get("analysis"), dict):
        payload = payload["analysis"]
    return payload


def _apply_overrides(config: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    merged = json.loads(json.dumps(config))
    mapping = {
        "quantile": args.quantile,
        "window_size": args.window_size,
        "growth_threshold_ratio": args.growth_threshold_ratio,
        "event_pre_window_seconds": args.event_pre_window_seconds,
        "mad_scale": args.mad_scale,
        "zero_mad_variance_floor": args.zero_mad_variance_floor,
    }
    for key, value in mapping.items():
        if value is not None:
            merged[key] = value

    priority = merged.setdefault("priority", {})
    if args.priority_horizon_seconds is not None:
        priority["horizon_seconds"] = args.priority_horizon_seconds
    weight_values = {
        "exhaustion": args.weight_exhaustion,
        "affected_metrics": args.weight_affected_metrics,
        "event_strength": args.weight_event_strength,
    }
    if any(value is not None for value in weight_values.values()):
        weights = priority.setdefault("weights", {})
        for key, value in weight_values.items():
            if value is not None:
                weights[key] = value
    return merged


def _options(args: argparse.Namespace) -> AnalysisOptions:
    config_path = getattr(args, "config", None)
    return AnalysisOptions.from_mapping(
        _apply_overrides(_config_mapping(config_path), args)
    )


def _resolve_analyze_paths(args: argparse.Namespace) -> tuple[Path, Path, Path, Path | None]:
    input_dir = Path(args.input_dir) if args.input_dir else None
    telemetry = Path(args.telemetry) if args.telemetry else None
    events = Path(args.events) if args.events else None
    roles = Path(args.roles) if args.roles else None
    if input_dir is not None:
        telemetry = telemetry or input_dir / "telemetry.json"
        events = events or input_dir / "events.json"
        roles = roles or input_dir / "roles.json"
    if telemetry is None or events is None or roles is None:
        raise ValueError(
            "必须提供 --input-dir，或同时提供 --telemetry/--events/--roles"
        )
    if args.truth:
        truth: Path | None = Path(args.truth)
    elif input_dir is not None and (input_dir / "truth.json").exists():
        truth = input_dir / "truth.json"
    else:
        truth = None
    return telemetry, events, roles, truth


def _print_summary(report: dict[str, Any], files: Sequence[str]) -> None:
    summary = report["summary"]
    print(
        json.dumps(
            {
                "summary": summary,
                "actions": [
                    {
                        "rank": action["rank"],
                        "instance_id": action["instance_id"],
                        "priority_score": action["priority_score"],
                        "suggested_action": action["suggested_action"],
                        "target_quota_adjustment": action[
                            "target_quota_adjustment"
                        ],
                    }
                    for action in report["actions"]
                ],
                "report_files": list(files),
            },
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
        )
    )


def _run_generate(args: argparse.Namespace) -> int:
    manifest = generate_bundle(
        args.seed,
        args.output_dir,
        sample_count=args.sample_count,
        interval_seconds=args.interval_seconds,
        start_time=args.start_time,
    )
    print(json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


def _run_analyze(args: argparse.Namespace) -> int:
    telemetry, events, roles, truth = _resolve_analyze_paths(args)
    options = _options(args)
    report = analyze_files(
        telemetry,
        events,
        roles,
        truth_path=truth,
        options=options,
    )
    files = write_reports(report, args.output_dir)
    if args.print_mode == "full":
        print(json.dumps(report, ensure_ascii=False, sort_keys=True, indent=2))
    elif args.print_mode == "summary":
        _print_summary(report, files)

    if report["load"]["errors"] and not args.allow_partial:
        return 2
    truth_validation = report.get("truth_validation")
    if (
        truth_validation is not None
        and not truth_validation.get("all_passed", False)
        and not args.ignore_truth_failure
    ):
        return 3
    return 0


def _run_demo(args: argparse.Namespace) -> int:
    generate_bundle(
        args.seed,
        args.data_dir,
        sample_count=args.sample_count,
        interval_seconds=args.interval_seconds,
        start_time=args.start_time,
    )
    analyze_args = argparse.Namespace(
        input_dir=args.data_dir,
        telemetry=None,
        events=None,
        roles=None,
        truth=None,
        output_dir=args.report_dir,
        config=None,
        allow_partial=False,
        ignore_truth_failure=False,
        print_mode="summary",
        quantile=args.quantile,
        window_size=args.window_size,
        growth_threshold_ratio=args.growth_threshold_ratio,
        event_pre_window_seconds=args.event_pre_window_seconds,
        mad_scale=args.mad_scale,
        zero_mad_variance_floor=args.zero_mad_variance_floor,
        priority_horizon_seconds=args.priority_horizon_seconds,
        weight_exhaustion=args.weight_exhaustion,
        weight_affected_metrics=args.weight_affected_metrics,
        weight_event_strength=args.weight_event_strength,
    )
    return _run_analyze(analyze_args)


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments:
        arguments = ["demo"]
    args = parser.parse_args(arguments)
    if args.command is None:
        parser.print_help()
        return 0
    try:
        if args.command == "generate":
            return _run_generate(args)
        if args.command == "analyze":
            return _run_analyze(args)
        if args.command == "demo":
            return _run_demo(args)
    except (
        ValueError,
        TypeError,
        KeyError,
        AttributeError,
        json.JSONDecodeError,
    ) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"I/O 错误: {exc}", file=sys.stderr)
        return 2
    parser.print_help()
    return 2

