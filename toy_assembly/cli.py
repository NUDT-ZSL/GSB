from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .generator import generate_dataset
from .pipeline import process_dataset, replace_step, reproduce, run_pipeline


def _parse_color(value: str) -> list[int]:
    text = value.strip()
    if text.startswith("#"):
        text = text[1:]
    if "," in text:
        parts = [part.strip() for part in text.split(",")]
        base = 10
    else:
        if len(text) != 6:
            raise argparse.ArgumentTypeError("颜色必须为 #RRGGBB 或 R,G,B")
        parts = [text[0:2], text[2:4], text[4:6]]
        base = 16
    try:
        color = [int(part, base) for part in parts]
    except ValueError as error:
        raise argparse.ArgumentTypeError(f"无效颜色: {value}") from error
    if len(color) != 3 or any(component < 0 or component > 255 for component in color):
        raise argparse.ArgumentTypeError("RGB 分量必须在 0..255")
    return color


def _print_summary(report: dict) -> None:
    summary = report["summary"]
    print(f"status={summary['status']} quality_digest={report['quality_digest'][:16]}")
    print(
        "parts={part_count} views={view_count} mask_iou_mean={mask_iou_mean:.4f} "
        "mask_iou_min={mask_iou_min:.4f}".format(**summary)
    )
    print(
        "alpha_band_mae_max={alpha_band_mae_max:.5f} "
        "composite_psnr_min={composite_psnr_min_db:.2f}dB "
        "PNG_background_preserved={background_preserved_all}".format(**summary)
    )
    print(
        "seams={seam_count} manual_review={seam_manual_review_count} "
        "translucent_attribution={contamination_attribution_count} "
        "business_errors={business_error_count}".format(**summary)
    )
    if report.get("business_error_codes"):
        print("business_error_codes=" + ",".join(report["business_error_codes"]))


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toy-assembly",
        description="固定种子积木样张生成、逐件 RGBA 抠取与质量核验",
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成多视角样张与解析真值")
    generate.add_argument("--seed", type=int, default=20261130)
    generate.add_argument("--output", type=Path, default=Path("generated"), help="数据集输出目录")

    process = subparsers.add_parser("process", help="从既有数据集执行抠取与核验")
    process.add_argument("--dataset", type=Path, default=Path("generated"), help="含 dataset.json 的目录")
    process.add_argument("--output", type=Path, default=Path("results"), help="结果输出目录")
    process.add_argument(
        "--only-parts",
        default=None,
        help="逗号分隔的零件 ID；仅重算这些零件，其余从 --previous-layers 复用",
    )
    process.add_argument(
        "--previous-layers",
        type=Path,
        default=None,
        help="--only-parts 时复用图层的基础结果目录",
    )

    run = subparsers.add_parser("run", help="按固定种子生成并完成全量核验")
    run.add_argument("--seed", type=int, default=20261130)
    run.add_argument("--output", type=Path, default=Path("."), help="工作区目录")

    reproduce_parser = subparsers.add_parser(
        "reproduce", help="重跑当前数据集及固定种子生成，核验结论一致"
    )
    reproduce_parser.add_argument("--dataset", type=Path, default=Path("generated"))
    reproduce_parser.add_argument("--results", type=Path, default=Path("results"))
    reproduce_parser.add_argument("--work-dir", type=Path, default=None)

    replace = subparsers.add_parser(
        "replace-step", help="替换某步骤零件颜色并验证局部重算与全量重算一致"
    )
    replace.add_argument("--dataset", type=Path, default=Path("generated"))
    replace.add_argument("--results", type=Path, default=Path("results"), help="基础结果目录")
    replace.add_argument("--step", type=int, required=True)
    replace.add_argument("--color", type=_parse_color, required=True, help="#RRGGBB 或 R,G,B")
    replace.add_argument("--output", type=Path, default=None)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "generate":
            manifest = generate_dataset(args.output, seed=args.seed)
            print(
                json.dumps(
                    {
                        "dataset": str(args.output / "dataset.json"),
                        "seed": manifest["seed"],
                        "views": [view["id"] for view in manifest["views"]],
                        "parts": [part["id"] for part in manifest["parts"]],
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if args.command == "process":
            only_parts = (
                {part.strip() for part in args.only_parts.split(",") if part.strip()}
                if args.only_parts
                else None
            )
            report = process_dataset(
                args.dataset,
                args.output,
                only_parts=only_parts,
                previous_layers=args.previous_layers,
            )
            _print_summary(report)
            print(f"report={args.output / 'quality_report.json'}")
            return 0
        if args.command == "run":
            report = run_pipeline(args.seed, args.output)
            _print_summary(report)
            print(f"dataset={args.output / 'generated' / 'dataset.json'}")
            print(f"report={args.output / 'results' / 'quality_report.json'}")
            return 0
        if args.command == "reproduce":
            result = reproduce(args.dataset, args.results, work_dir=args.work_dir)
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
            return 0 if result["passed"] else 1
        if args.command == "replace-step":
            result = replace_step(
                args.dataset,
                args.results,
                args.step,
                args.color,
                output_dir=args.output,
            )
            print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
            return 0 if result["passed"] else 1
    except (FileNotFoundError, ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 2
    parser.error("unknown command")
    return 2

