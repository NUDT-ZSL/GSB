"""Command-line entry point for offline analysis."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .analysis import run_analysis
from .dataset import load_dataset
from .evaluation import evaluate_all
from .report import write_reports


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m guitar_analysis",
        description="离线吉他逐音共振、修削/材料归因与精度验收工具",
    )
    parser.add_argument(
        "command",
        nargs="?",
        default="all",
        choices=("all", "analyze", "evaluate"),
        help="all=诊断+验收，analyze=仅诊断，evaluate=诊断后做验收",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=Path("data"),
        help="本地输入目录（默认 data）",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path("reports"),
        help="报告输出目录（默认 reports）",
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="可选配置 JSON；默认读取 data/config.json",
    )
    parser.add_argument(
        "--truth-dir",
        type=Path,
        default=None,
        help="可选真值目录；默认读取 data/truth",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    data_dir = args.data_dir
    if not data_dir.exists():
        print(f"错误: 输入目录不存在: {data_dir}", file=sys.stderr)
        return 2

    analysis = run_analysis(
        data_dir,
        config_path=args.config,
        truth_dir=args.truth_dir,
    )
    evaluation = None
    if args.command in {"all", "evaluate"}:
        dataset = load_dataset(
            data_dir,
            args.truth_dir,
        )
        if not dataset.truth:
            print("错误: 未找到真值文件，无法执行精度验收", file=sys.stderr)
            write_reports(analysis, None, args.out_dir)
            return 2
        evaluation = evaluate_all(analysis, dataset.truth)

    written = write_reports(analysis, evaluation, args.out_dir)
    print(
        f"分析完成: {analysis['summary']['analysed_note_count']} 个音, "
        f"跳过 {analysis['summary']['skipped_note_count']} 个, "
        f"输出 {len(written)} 个文件到 {args.out_dir}"
    )
    if evaluation is not None:
        accuracy = evaluation["synthetic_accuracy"]
        pairs = evaluation["paired_validation"]
        print(
            "验收: "
            f"合成精度 {'通过' if accuracy['passed'] else '未通过'} "
            f"(音分 MAE {accuracy['metrics']['pitch_cents_error']['mean_abs']}), "
            f"配对/材料 {'通过' if pairs['passed'] else '未通过'}"
        )
        return 0 if evaluation["passed"] else 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

