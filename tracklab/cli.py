from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from .analyzer import WorkspaceAnalyzer
from .config import AssociationConfig
from .dataset import DatasetLoader
from .evaluation import evaluate_analysis, evaluate_manual_rebind
from .synthetic import (
    generate_dataset,
    mutate_boundary_time,
    mutate_library,
)
from .util import read_json, write_json


DEFAULT_DATA = Path("data")
DEFAULT_STATE = Path("runtime/state.json")
DEFAULT_ANALYSIS_OUT = Path("artifacts/analysis.json")
DEFAULT_ACCEPTANCE_OUT = Path("artifacts/acceptance.json")


def _config_from_args(args: argparse.Namespace) -> AssociationConfig:
    config = AssociationConfig()
    if getattr(args, "config_json", None):
        payload = read_json(Path(args.config_json))
        config = AssociationConfig.from_dict(payload)
    for field_name in (
        "appearance_weight",
        "motion_weight",
        "max_missing_frames",
        "cross_review_threshold",
        "cross_max_time_gap",
    ):
        value = getattr(args, field_name, None)
        if value is not None:
            setattr(config, field_name, value)
    total = config.appearance_weight + config.motion_weight
    if total <= 0:
        raise ValueError("appearance_weight + motion_weight must be positive")
    if config.appearance_weight < 0 or config.motion_weight < 0:
        raise ValueError("appearance_weight and motion_weight must be non-negative")
    if config.max_missing_frames < 0:
        raise ValueError("max_missing_frames must be non-negative")
    if not 0 <= config.cross_review_threshold <= 1:
        raise ValueError("cross_review_threshold must be in [0, 1]")
    return config


def _print_summary(analysis: dict[str, Any]) -> None:
    stats = analysis["stats"]
    summary = analysis["run_summary"]
    print(
        f"数据: {analysis['dataset']['name']} | 有效镜头 {stats['shot_count']} | "
        f"候选 {stats['candidate_count']} | 轨迹 {stats['track_count']} | "
        f"跨镜关联 {stats['cross_link_count']}"
    )
    print(
        f"本次模式: {summary['mode']} | 重算镜头: "
        f"{', '.join(summary['affected_shots']) or '无'} | 沿用镜头: "
        f"{', '.join(summary['preserved_shots']) or '无'}"
    )
    print(
        f"待复核跨镜关联 {stats['pending_review_link_count']} | "
        f"待复核轨迹 {stats['track_review_count']} | "
        f"跳过镜头 {stats['skipped_shot_count']}"
    )
    if analysis["decision_warnings"]:
        print("人工决策提示: " + "；".join(analysis["decision_warnings"]))


def _run_analysis(args: argparse.Namespace, persist: bool = True) -> dict[str, Any]:
    analyzer = WorkspaceAnalyzer(
        args.data,
        args.state,
        _config_from_args(args),
    )
    analysis = analyzer.analyze(
        incremental=not args.full,
        clear_cache=args.reset_cache,
        persist=persist,
    )
    out = Path(args.out)
    write_json(out, analysis)
    _print_summary(analysis)
    return analysis


def _write_evaluation(data_dir: str | Path, analysis: dict[str, Any], out: Path) -> dict[str, Any]:
    dataset = DatasetLoader(data_dir).load()
    evaluation = evaluate_analysis(dataset, analysis)
    manual_rebind = evaluate_manual_rebind(data_dir)
    evaluation["manual_review_rebind"] = manual_rebind
    evaluation["passed"] = bool(evaluation["passed"] and manual_rebind["passed"])
    write_json(out, evaluation)
    print(
        "验收: "
        + (
            "通过"
            if evaluation["passed"]
            else "未通过"
        )
        + f" | 镜头内准确率 {evaluation['intra_shot']['candidate_association_accuracy']:.2%}"
        + f" | 跨镜准确率 {evaluation['cross_shot']['precision']:.2%}"
        + " | 低置信待复核 "
        + ("全部标记" if evaluation["review_guards"]["low_confidence_links_all_flagged"] else "存在遗漏")
        + " | 人工改绑 "
        + ("可保留" if manual_rebind["passed"] else "未保留")
    )
    return evaluation


def command_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(
        args.out,
        seed=args.seed,
        with_invalid_shots=args.with_invalid_shots,
    )
    print(
        f"已生成 {args.out} | seed={manifest['seed']} | "
        f"镜头 {len(manifest['shot_files'])} | 特征库 {manifest['library_version']}"
    )
    return 0


def command_analyze(args: argparse.Namespace) -> int:
    analysis = _run_analysis(args)
    if args.evaluate:
        _write_evaluation(args.data, analysis, Path(args.evaluate_out))
    return 0


def command_evaluate(args: argparse.Namespace) -> int:
    analysis = _run_analysis(args)
    evaluation = _write_evaluation(args.data, analysis, Path(args.out))
    return 0 if evaluation["passed"] else 2


def command_mutate(args: argparse.Namespace) -> int:
    if args.kind == "library":
        mutate_library(
            args.data,
            subject_id=args.subject,
            drift=args.drift,
            version_suffix=args.suffix,
        )
        print(f"已修改特征库主体 {args.subject}，漂移强度 {args.drift}")
    else:
        mutate_boundary_time(
            args.data,
            shot_id=args.shot,
            shift_seconds=args.shift,
        )
        print(f"已调整镜头 {args.shot} 的边界时间 {args.shift:+.3f}s")
    return 0


def command_serve(args: argparse.Namespace) -> int:
    from .server import serve

    if not (Path(args.data) / "library.json").exists():
        generate_dataset(args.data, seed=args.seed)
        print(f"未发现样本，已生成默认数据: {args.data}")
    analyzer = WorkspaceAnalyzer(
        args.data,
        args.state,
        _config_from_args(args),
    )
    analysis = analyzer.analyze(incremental=not args.full, clear_cache=False)
    write_json(Path(args.out), analysis)
    _print_summary(analysis)
    serve(analyzer, host=args.host, port=args.port, open_browser=args.open_browser)
    return 0


def command_demo(args: argparse.Namespace) -> int:
    if not (Path(args.data) / "library.json").exists() or args.regenerate:
        generate_dataset(args.data, seed=args.seed)
        print(f"已生成默认样本: {args.data}")
    args.full = bool(args.full) or not Path(args.state).exists()
    args.reset_cache = False
    analysis = _run_analysis(args)
    _write_evaluation(args.data, analysis, Path(args.acceptance_out))
    return 0


def _add_config_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--config-json", help="关联参数 JSON 文件")
    parser.add_argument("--appearance-weight", type=float)
    parser.add_argument("--motion-weight", type=float)
    parser.add_argument("--max-missing-frames", type=int)
    parser.add_argument("--cross-review-threshold", type=float)
    parser.add_argument("--cross-max-time-gap", type=float)


def _add_analysis_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data", default=str(DEFAULT_DATA), help="样本目录")
    parser.add_argument("--state", default=str(DEFAULT_STATE), help="持久化状态文件")
    parser.add_argument("--out", default=str(DEFAULT_ANALYSIS_OUT), help="分析结果 JSON")
    parser.add_argument("--full", action="store_true", help="强制全量重算")
    parser.add_argument("--reset-cache", action="store_true", help="清空增量缓存")
    _add_config_arguments(parser)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tracklab",
        description="影视素材多镜轨迹关联与人工复核工作台",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子样本")
    generate.add_argument("--out", default=str(DEFAULT_DATA))
    generate.add_argument("--seed", type=int, default=20260701)
    generate.add_argument("--with-invalid-shots", action="store_true")
    generate.set_defaults(handler=command_generate)

    analyze = subparsers.add_parser("analyze", help="计算轨迹与跨镜关联")
    _add_analysis_arguments(analyze)
    analyze.add_argument("--evaluate", action="store_true", help="同时输出验收报告")
    analyze.add_argument("--evaluate-out", default=str(DEFAULT_ACCEPTANCE_OUT))
    analyze.set_defaults(handler=command_analyze)

    evaluate = subparsers.add_parser("evaluate", help="计算并执行验收核验")
    _add_analysis_arguments(evaluate)
    evaluate.set_defaults(handler=command_evaluate)

    mutate = subparsers.add_parser("mutate", help="修改样本以演示增量重算")
    mutate.add_argument("--data", default=str(DEFAULT_DATA))
    mutate.add_argument("--kind", choices=["library", "boundary"], default="boundary")
    mutate.add_argument("--subject", default="SUBJ_E")
    mutate.add_argument("--drift", type=float, default=0.15)
    mutate.add_argument("--suffix", default="v2")
    mutate.add_argument("--shot", default="S02")
    mutate.add_argument("--shift", type=float, default=0.5)
    mutate.set_defaults(handler=command_mutate)

    serve = subparsers.add_parser("serve", help="启动本地交互式复核工作台")
    _add_analysis_arguments(serve)
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--seed", type=int, default=20260701)
    serve.add_argument("--open-browser", action="store_true")
    serve.set_defaults(handler=command_serve)

    demo = subparsers.add_parser("demo", help="生成样本、计算并输出验收报告")
    _add_analysis_arguments(demo)
    demo.add_argument("--seed", type=int, default=20260701)
    demo.add_argument("--regenerate", action="store_true")
    demo.add_argument("--acceptance-out", default=str(DEFAULT_ACCEPTANCE_OUT))
    demo.set_defaults(handler=command_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        return 1

