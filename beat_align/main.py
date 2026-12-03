"""对齐内核命令行入口（本机离线运行）。"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np

from .config import AlignConfig
from .persistence import (
    compare_runs,
    resume_pipeline,
    run_full_pipeline,
    write_json,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="舞蹈动作关键帧与音乐节拍本地对齐内核"
    )
    parser.add_argument(
        "--output",
        default="artifacts/alignment_report.json",
        help="完整运行报告 JSON 路径",
    )
    parser.add_argument(
        "--sample-output",
        default="artifacts/sample.json",
        help="固定种子样本 JSON 输出路径",
    )
    parser.add_argument(
        "--curve-output",
        default="artifacts/convergence_curve.json",
        help="可直接绘制的收敛曲线 JSON 路径",
    )
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--max-iter", type=int, default=None)
    parser.add_argument("--lr-shift", type=float, default=None)
    parser.add_argument("--lr-scale", type=float, default=None)
    parser.add_argument(
        "--resume",
        action="store_true",
        help="从已保存报告读取配置与最终参数续跑",
    )
    parser.add_argument(
        "--resume-output",
        default="artifacts/alignment_report_resumed.json",
    )
    parser.add_argument(
        "--check-resume",
        action="store_true",
        help="完整运行后再续跑并核对一致性",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = AlignConfig()
    if args.seed is not None:
        config.seed = args.seed
    if args.max_iter is not None:
        config.max_iter = args.max_iter
    if args.lr_shift is not None:
        config.lr_shift = args.lr_shift
    if args.lr_scale is not None:
        config.lr_scale = args.lr_scale

    output_path = Path(args.output)

    if args.resume:
        payload = resume_pipeline(output_path, Path(args.resume_output))
        _print_summary(payload, label="resume")
        return 0

    payload = run_full_pipeline(
        config,
        output_path,
        Path(args.sample_output),
        Path(args.curve_output),
    )
    _print_summary(payload, label="full")

    if args.check_resume:
        resumed = resume_pipeline(
            output_path, Path(args.resume_output)
        )
        comparison = compare_runs(payload, resumed, config)
        write_json(
            "artifacts/resume_consistency.json", comparison
        )
        print("\n[resume consistency]")
        for key, value in comparison.items():
            print(f"  {key}: {value}")

    return 0 if payload["status"] != "E_GRAD" else 2


def _print_summary(payload: dict, label: str) -> None:
    opt = payload["optimization"]
    quality = payload["quality_report"]
    truth = payload["truth_comparison"]
    grad = payload["gradient_check"]
    print(f"=== {label} run ===")
    print(f"status                 : {payload['status']}")
    print(f"gradient_check         : {grad['status']}")
    print(f"iterations             : {opt['iterations']}")
    print(f"stop_reason            : {opt['stop_reason']}")
    print(f"final_total_loss       : {opt['final_total_loss']:.3e}")
    print(
        "max truth shift error  : "
        f"{truth['max_shift_abs_error']:.3e}"
    )
    print(
        "max truth scale error  : "
        f"{truth['max_scale_abs_error']:.3e}"
    )
    print(
        "alignment_status       : "
        f"{quality['alignment_status']}"
    )
    flagged = quality["flagged_segments"]
    print(f"flagged_segments       : {len(flagged)}")
    for item in flagged:
        print(
            "  segment "
            f"{item['segment_id']}: over={item['over_tolerance_frame_count']}"
            f", max_dev={item['max_abs_deviation']:.4f}s"
        )


if __name__ == "__main__":
    raise SystemExit(main())
