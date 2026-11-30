from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .analysis import analyze_dataset
from .synthetic import generate_dataset
from .validation import validate_dataset


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = str(PROJECT_ROOT / "config" / "default.json")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="aquaculture-acoustics",
        description="确定性多通道养殖场摄食声学分析与结果校验",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    synth = subparsers.add_parser("synth", help="生成确定性合成样本")
    synth.add_argument("--output", required=True, help="样本输出目录")
    synth.add_argument("--seed", type=int, default=20261201, help="随机种子")
    synth.add_argument(
        "--scenario",
        choices=["nominal", "degraded"],
        default="nominal",
        help="nominal 为完整样本，degraded 演示可恢复降级",
    )

    analyze = subparsers.add_parser("analyze", help="运行完整检测与报告链")
    analyze.add_argument("--dataset", required=True, help="包含 manifest.json 的样本目录")
    analyze.add_argument("--output", required=True, help="分析结果输出目录")
    analyze.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help="分析配置 JSON；相对路径按当前工作目录解析",
    )

    validate = subparsers.add_parser("validate", help="运行独立结果校验")
    validate.add_argument("--dataset", required=True, help="含真值的合成样本目录")
    validate.add_argument("--output", required=True, help="校验结果输出目录")
    validate.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help="分析配置 JSON；相对路径按当前工作目录解析",
    )

    demo = subparsers.add_parser("demo", help="生成样本、分析并校验")
    demo.add_argument("--output", required=True, help="完整演示输出根目录")
    demo.add_argument("--seed", type=int, default=20261201, help="随机种子")
    demo.add_argument(
        "--scenario",
        choices=["nominal", "degraded"],
        default="nominal",
        help="样本场景",
    )
    demo.add_argument(
        "--config",
        default=DEFAULT_CONFIG_PATH,
        help="分析配置 JSON",
    )
    return parser


def _print_json(value: dict) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "synth":
            result = generate_dataset(args.output, seed=args.seed, scenario=args.scenario)
            _print_json(result)
            return 0
        if args.command == "analyze":
            result = analyze_dataset(args.dataset, args.output, args.config)
            _print_json(
                {
                    "status": result["status"],
                    "output_dir": result["output_dir"],
                    "accepted_events": len(result["accepted_events"]),
                    "review_events": len(result["review_events"]),
                    "feeding_records": len(result["feeding_response"]),
                    "business_codes": result["business_codes"],
                    "report": result["output_files"]["report_markdown"],
                }
            )
            return 0
        if args.command == "validate":
            result = validate_dataset(args.dataset, args.output, args.config)
            _print_json(
                {
                    "status": result["status"],
                    "recall": result["recall"],
                    "mean_boundary_error_s": result["mean_boundary_error_s"],
                    "median_snr_improvement_db": result["separation"][
                        "median_snr_improvement_db"
                    ],
                    "report": str(Path(args.output).expanduser().resolve() / "validation_report.json"),
                }
            )
            return 0 if result["status"] == "passed" else 1
        if args.command == "demo":
            root = Path(args.output).expanduser().resolve()
            dataset_dir = root / "dataset"
            synth_result = generate_dataset(
                dataset_dir, seed=args.seed, scenario=args.scenario
            )
            analysis_dir = root / "analysis"
            analysis_result = analyze_dataset(
                dataset_dir, analysis_dir, args.config
            )
            validation_result = None
            if args.scenario == "nominal":
                validation_result = validate_dataset(
                    dataset_dir, root / "validation", args.config
                )
            _print_json(
                {
                    "status": (
                        validation_result["status"]
                        if validation_result is not None
                        else "completed"
                    ),
                    "dataset": synth_result,
                    "analysis": {
                        "output_dir": analysis_result["output_dir"],
                        "accepted_events": len(analysis_result["accepted_events"]),
                        "review_events": len(analysis_result["review_events"]),
                        "business_codes": analysis_result["business_codes"],
                    },
                    "validation": (
                        {
                            "status": validation_result["status"],
                            "recall": validation_result["recall"],
                            "mean_boundary_error_s": validation_result[
                                "mean_boundary_error_s"
                            ],
                            "median_snr_improvement_db": validation_result[
                                "separation"
                            ]["median_snr_improvement_db"],
                        }
                        if validation_result is not None
                        else None
                    ),
                }
            )
            if validation_result is not None and validation_result["status"] != "passed":
                return 1
            return 0
    except Exception as exc:  # noqa: BLE001 - CLI should explain recoverable context
        print(f"错误: {exc}", file=sys.stderr)
        return 2
    return 2
