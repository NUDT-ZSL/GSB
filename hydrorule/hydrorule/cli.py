"""命令行入口：generate / analyze / demo / versions。"""

import argparse
import json
import os
from typing import List, Optional

from .config import AnalysisConfig
from .generator import write_dataset
from .pipeline import analyze_path
from .report import (
    compare_versions,
    content_hash,
    list_versions,
    persist_versioned_report,
)
from .summary import render_summary
from .verification import verify_against_truth


def _build_config(args: argparse.Namespace) -> AnalysisConfig:
    return AnalysisConfig(
        window_seconds=args.window_seconds,
        overlap_threshold=args.overlap_threshold,
        max_trigger_frequency=args.max_trigger_frequency,
        completeness_threshold=args.completeness_threshold,
        valid_ratio_threshold=args.valid_ratio_threshold,
    )


def _add_analysis_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--window-seconds", type=int, default=3600)
    parser.add_argument("--overlap-threshold", type=float, default=0.6)
    parser.add_argument("--max-trigger-frequency", type=int, default=8)
    parser.add_argument("--completeness-threshold", type=float, default=0.8)
    parser.add_argument("--valid-ratio-threshold", type=float, default=0.8)


def cmd_generate(args: argparse.Namespace) -> int:
    output_dir = write_dataset(args.output_dir)
    print(f"deterministic dataset written to {output_dir}")
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    config = _build_config(args)
    report, dataset = analyze_path(args.input, config)
    persistence = persist_versioned_report(report, args.reports_dir)

    verification = None
    declared = dataset.get("declared_thresholds", {})
    if (
        "truth" in dataset
        and config.window_seconds == dataset.get("window_seconds")
        and config.overlap_threshold == declared.get(
            "overlap_threshold", config.overlap_threshold
        )
    ):
        verification = verify_against_truth(report, dataset)

    summary = render_summary(report, verification)
    os.makedirs(os.path.dirname(args.summary_file) or ".", exist_ok=True)
    with open(args.summary_file, "w", encoding="utf-8") as handle:
        handle.write(summary + "\n")
    print(summary)
    print("")
    print(
        f"report={persistence['report_dir']} version={persistence['version']} "
        f"reused={persistence['reused']} sha256={persistence['content_hash'][:12]}"
    )
    if verification is not None and not verification["passed"]:
        return 2
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    os.makedirs(args.workdir, exist_ok=True)
    dataset_dir = os.path.join(args.workdir, "dataset")
    reports_dir = os.path.join(args.workdir, "reports")
    summary_file = os.path.join(args.workdir, "summary.txt")
    write_dataset(dataset_dir)

    analyze_args = argparse.Namespace(
        input=dataset_dir,
        reports_dir=reports_dir,
        summary_file=summary_file,
        window_seconds=3600,
        overlap_threshold=0.6,
        max_trigger_frequency=8,
        completeness_threshold=0.8,
        valid_ratio_threshold=0.8,
    )
    first_run = cmd_analyze(analyze_args)

    report, _ = analyze_path(dataset_dir)
    second_hash = content_hash(report)
    second_persistence = persist_versioned_report(report, reports_dir)
    print("")
    print(
        "reproducibility re-run: reused="
        f"{second_persistence['reused']} sha256={second_hash[:12]}"
    )
    if second_persistence["reused"] != "true":
        return 3
    return first_run


def cmd_versions(args: argparse.Namespace) -> int:
    versions = list_versions(args.reports_dir)
    print(json.dumps(versions, ensure_ascii=False, indent=2))
    if args.compare:
        window_key, left, right = args.compare
        print(json.dumps(
            compare_versions(args.reports_dir, window_key, left, right),
            ensure_ascii=False, indent=2,
        ))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="hydrorule",
        description="水电站告警规则治理分析（标准库实现）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成确定性样本")
    generate.add_argument("--output-dir", required=True)
    generate.set_defaults(func=cmd_generate)

    analyze = subparsers.add_parser("analyze", help="执行规则治理分析")
    analyze.add_argument("--input", required=True,
                         help="dataset.json 文件或拆分文件所在目录")
    analyze.add_argument("--reports-dir", required=True)
    analyze.add_argument("--summary-file", required=True)
    _add_analysis_arguments(analyze)
    analyze.set_defaults(func=cmd_analyze)

    demo = subparsers.add_parser("demo", help="一键生成、分析并验证可复现性")
    demo.add_argument("--workdir", default="demo_output")
    demo.set_defaults(func=cmd_demo)

    versions = subparsers.add_parser("versions", help="列出历史报告版本")
    versions.add_argument("--reports-dir", required=True)
    versions.add_argument(
        "--compare", nargs=3, metavar=("WINDOW_KEY", "LEFT", "RIGHT"),
        help="例如 --compare win_W0_W1 v1 v2",
    )
    versions.set_defaults(func=cmd_versions)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

