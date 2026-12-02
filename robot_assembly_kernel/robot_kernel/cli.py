"""命令行入口：生成样本与运行内核。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Sequence

from . import __version__
from .engine import run_kernel
from .io_utils import write_json
from .report import render_markdown

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SEED = 20261203
DEFAULT_INPUT = PROJECT_ROOT / "data" / "sample"
DEFAULT_OUTPUT = PROJECT_ROOT / "results" / "result.json"


def _build_generate_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="generate_sample.py",
        description="按固定种子生成整套机器人拼装弱网场景输入文件（确定性）。",
    )
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED,
                        help=f"随机种子（默认 {DEFAULT_SEED}）")
    parser.add_argument("--out", type=Path, default=DEFAULT_INPUT,
                        help=f"输入文件输出目录（默认 {DEFAULT_INPUT}）")
    parser.add_argument("--tick-end", type=int, default=60,
                        help="逻辑时间窗结束 tick（默认 60）")
    return parser


def _build_run_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_kernel.py",
        description="装载场景并运行预测-回滚内核，输出结构化结果与 Markdown 报告。",
    )
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT,
                        help=f"场景输入目录（默认 {DEFAULT_INPUT}）")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT,
                        help=f"result.json 输出路径（默认 {DEFAULT_OUTPUT}）")
    parser.add_argument("--no-report", action="store_true",
                        help="只写 result.json，不写 report.md")
    return parser


def generate(argv: Sequence[str] | None = None) -> int:
    args = _build_generate_parser().parse_args(argv)
    from .generator import generate_scenario

    manifest = generate_scenario(
        seed=args.seed,
        out_dir=args.out,
        tick_end=args.tick_end,
    )
    print(f"[generate] seed={args.seed} -> {args.out}")
    for name, digest in manifest["files"].items():
        print(f"  {name}  sha256={digest}")
    return 0


def run(argv: Sequence[str] | None = None) -> int:
    args = _build_run_parser().parse_args(argv)
    result = run_kernel(args.input)
    output_path = args.output
    if output_path.suffix != ".json":
        output_path = output_path / "result.json"
    write_json(output_path, result)
    print(f"[run] result -> {output_path}")
    if not args.no_report:
        report_path = output_path.parent / "report.md"
        report_path.write_text(render_markdown(result), encoding="utf-8")
        print(f"[run] report -> {report_path}")
    summary = result["summary"]
    print(
        f"[run] students={summary['student_count']} "
        f"accepted={summary['command_accepted']} "
        f"rejected_entries={summary['rejection_entries']} "
        f"completed={summary['completed_count']} "
        f"e_replay_students={summary['replay_error_student_count']}"
    )
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m robot_kernel.cli generate|run`` 分发。"""
    arguments = list(sys.argv[1:] if argv is None else argv)
    if not arguments:
        print("用法: python -m robot_kernel.cli [generate|run] [选项]", file=sys.stderr)
        return 2
    command, rest = arguments[0], arguments[1:]
    if command == "generate":
        return generate(rest)
    if command == "run":
        return run(rest)
    print(f"未知子命令: {command}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
