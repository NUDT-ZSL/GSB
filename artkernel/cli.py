from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .report import run_sample
from .sample import SAMPLE_ID, generate_sample


REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SAMPLE_ROOT = REPO_ROOT / "samples"


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="artifact-kernel",
        description="确定性制品镜像判定、增量/全量复核与清理内核",
    )
    subparsers = parser.add_subparsers(dest="command")

    run_parser = subparsers.add_parser(
        "run", help="运行固定种子样本并写出报告"
    )
    run_parser.add_argument(
        "sample_id",
        nargs="?",
        default=SAMPLE_ID,
        help=f"样本标识，默认 {SAMPLE_ID}",
    )
    run_parser.add_argument(
        "output_dir",
        nargs="?",
        default="out",
        help="输出目录，默认 ./out",
    )
    run_parser.add_argument(
        "--sample-id",
        "--sample",
        dest="sample_option",
        help="样本标识（等价于第一个位置参数）",
    )
    run_parser.add_argument(
        "--output-dir",
        "--out",
        dest="output_option",
        help="输出目录（等价于第二个位置参数）",
    )
    run_parser.add_argument(
        "--sample-root",
        type=Path,
        default=DEFAULT_SAMPLE_ROOT,
        help="样本根目录，样本写入 <root>/<sample_id>",
    )
    run_parser.add_argument(
        "--no-auto-generate",
        action="store_true",
        help="样本不存在时不自动生成",
    )

    generate_parser = subparsers.add_parser(
        "generate", help="生成固定种子样本文件"
    )
    generate_parser.add_argument(
        "sample_id", nargs="?", default=SAMPLE_ID
    )
    generate_parser.add_argument(
        "output_dir",
        nargs="?",
        default=str(DEFAULT_SAMPLE_ROOT),
        help="样本根目录，默认仓库内 samples/",
    )

    subparsers.add_parser("list", help="列出内置样本")
    return parser


def _normalise_argv(argv: list[str]) -> list[str]:
    if not argv:
        return ["run"]
    if argv[0] in {"run", "generate", "list", "-h", "--help"}:
        return argv
    return ["run", *argv]


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = _parser()
    args = parser.parse_args(_normalise_argv(raw_argv))

    if args.command == "list":
        print(SAMPLE_ID)
        return 0

    if args.command == "generate":
        if args.sample_id != SAMPLE_ID:
            parser.error(
                f"未知样本 {args.sample_id!r}，可用样本：{SAMPLE_ID}"
            )
        sample_dir = generate_sample(
            Path(args.output_dir), args.sample_id
        )
        print(str(sample_dir))
        return 0

    if args.sample_option:
        args.sample_id = args.sample_option
    if args.output_option:
        args.output_dir = args.output_option

    sample_dir = Path(args.sample_root) / args.sample_id
    if not sample_dir.is_dir():
        if args.no_auto_generate:
            parser.error(f"样本目录不存在：{sample_dir}")
        try:
            generate_sample(Path(args.sample_root), args.sample_id)
        except ValueError as error:
            parser.error(str(error))

    output_dir = Path(args.output_dir)
    command = "python3 main.py " + " ".join(raw_argv)
    result = run_sample(sample_dir, output_dir, command=command)
    summary = result["summary"]
    comparison = result["comparison"]
    print(
        "sample={sample} decisions={decisions} batches={batches} "
        "mirror_bytes={bytes} deferred={deferred}".format(
            sample=summary["sample_id"],
            decisions=summary["decision_count"],
            batches=summary["batch_count"],
            bytes=summary["mirror_bytes"],
            deferred=summary["deferred_total_bytes"],
        )
    )
    print(
        "incremental_vs_full={state} ledger={ledger} cleanup={cleanup} "
        "boundaries={boundaries}".format(
            state="PASS" if comparison["consistent"] else "FAIL",
            ledger="PASS" if summary["ledger_conserved"] else "FAIL",
            cleanup="PASS"
            if summary["cleanup_consistent"]
            else "FAIL",
            boundaries="PASS"
            if summary["all_boundaries_passed"]
            else "FAIL",
        )
    )
    print(f"output={output_dir.resolve()}")
    if not comparison["consistent"]:
        print(
            f"first_divergence={comparison['first_divergence']}",
            file=sys.stderr,
        )
        return 1
    if not summary["ledger_conserved"]:
        return 1
    if not summary["cleanup_consistent"]:
        return 1
    if not summary["all_dual_checkpoints_consistent"]:
        return 1
    if not summary["all_boundaries_passed"]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
