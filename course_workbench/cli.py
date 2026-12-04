"""Command-line entry point for generation and offline ranking runs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .generator import generate_samples
from .pipeline import run_pipeline


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="course-workbench",
        description="离线、确定性的选课召回与冲突排序工作台（仅使用 Python 标准库）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子样本数据")
    _add_generator_args(generate)
    generate.add_argument(
        "--output-dir", "--samples-dir", dest="samples_dir", default="samples",
        help="样本输出目录（默认 samples）",
    )

    run = subparsers.add_parser("run", help="读取样本并生成排序与报告")
    _add_run_args(run)
    run.add_argument(
        "--regenerate", action="store_true",
        help="先按生成器参数重新生成样本，再运行",
    )
    run.add_argument(
        "--generate-if-missing", action="store_true",
        help="样本目录不存在时按生成器参数生成",
    )

    demo = subparsers.add_parser("demo", help="生成样本并立即运行")
    _add_generator_args(demo)
    demo.add_argument("--samples-dir", default="samples")
    demo.add_argument("--output-dir", default="output")
    _add_runtime_args(demo)
    return parser


def _add_generator_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--seed", type=int, default=20261204, help="固定随机种子")
    parser.add_argument(
        "--course-count", "--courses", dest="course_count", type=int, default=60,
        help="课程数量（默认 60）",
    )
    parser.add_argument(
        "--prereq-depth", type=int, default=4,
        help="先修链生成深度（默认 4）",
    )
    parser.add_argument(
        "--capacity-tight-ratio", type=float, default=0.2,
        help="容量刚好占满的课程比例（默认 0.2）",
    )
    parser.add_argument(
        "--request-count", "--requests", dest="request_count", type=int, default=24,
        help="学生请求条数（默认 24）",
    )
    parser.add_argument(
        "--include-invalid", action="store_true",
        help="额外生成一条空请求，用于验证业务错误隔离",
    )


def _add_runtime_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--route-limit-factor", type=float, default=2.0,
        help="单路召回上限系数，上限=ceil(sqrt(课程数)*factor)",
    )
    parser.add_argument("--min-route-limit", type=int, default=5)
    parser.add_argument("--max-route-limit", type=int, default=40)
    parser.add_argument("--top-k", type=int, default=5, help="评估截断位置，默认 5")
    parser.add_argument(
        "--relevant-grade", type=int, default=2,
        help="标注中视为相关的最高等级阈值，默认 2",
    )


def _add_run_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--samples-dir", "--input-dir", dest="samples_dir", default="samples",
        help="输入样本目录",
    )
    parser.add_argument(
        "--output-dir", "--out-dir", dest="output_dir", default="output",
        help="输出目录",
    )
    _add_generator_args(parser)
    _add_runtime_args(parser)


def _generation_kwargs(args: argparse.Namespace) -> dict:
    return {
        "seed": args.seed,
        "course_count": args.course_count,
        "prereq_depth": args.prereq_depth,
        "capacity_tight_ratio": args.capacity_tight_ratio,
        "request_count": args.request_count,
        "include_invalid": args.include_invalid,
    }


def _runtime_kwargs(args: argparse.Namespace) -> dict:
    return {
        "route_limit_factor": args.route_limit_factor,
        "min_route_limit": args.min_route_limit,
        "max_route_limit": args.max_route_limit,
        "top_k": args.top_k,
        "relevant_grade": args.relevant_grade,
    }


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = list(sys.argv[1:])
    if argv and argv[0] not in {"generate", "run", "demo", "-h", "--help"}:
        # Convenience: `python -m course_workbench --samples-dir ...` means run.
        argv = ["run"] + argv
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        manifest = generate_samples(Path(args.samples_dir), **_generation_kwargs(args))
        print(json.dumps(manifest["counts"], ensure_ascii=False))
        return 0

    if args.command == "demo":
        generate_samples(Path(args.samples_dir), **_generation_kwargs(args))
        result = run_pipeline(
            Path(args.samples_dir),
            Path(args.output_dir),
            **_runtime_kwargs(args),
        )
        return _print_result(result, Path(args.output_dir))

    if args.command == "run":
        samples_dir = Path(args.samples_dir)
        if args.regenerate or (args.generate_if_missing and not samples_dir.exists()):
            generate_samples(samples_dir, **_generation_kwargs(args))
        result = run_pipeline(samples_dir, Path(args.output_dir), **_runtime_kwargs(args))
        return _print_result(result, Path(args.output_dir))

    parser.error("unknown command")
    return 2


def _print_result(result: dict, output_dir: Path) -> int:
    exit_code = int(result["exit_code"])
    if result["status"] == "fatal":
        fatal = result["fatal"]
        print(
            f"fatal: code={fatal.code} message={fatal.message} output={output_dir}",
            file=sys.stderr,
        )
        return exit_code
    summary = {
        "status": result["status"],
        "exit_code": exit_code,
        "requests": len(result["ranking"]["requests"]),
        "candidates": sum(
            len(request["candidates"]) for request in result["ranking"]["requests"]
        ),
        "business_errors": len(result["errors"]),
        "output_dir": str(output_dir),
    }
    print(json.dumps(summary, ensure_ascii=False))
    if exit_code:
        print(
            "partial business errors were recorded in business_errors.json; "
            "valid requests were still processed.",
            file=sys.stderr,
        )
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())

