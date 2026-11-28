"""Command-line interface for the mine survey reconstruction toolkit."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .errors import E_INTERNAL, MineSurveyError, ProcessingError, ValidationError
from .model import load_project, validate_project
from .pipeline import GEOMETRY_FILES, run_analysis, run_demo
from .sample import adjusted_copy, write_sample
from .util import sha256_file, write_json


def _print_json(value: Any, *, stream: Any = sys.stdout) -> None:
    print(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2),
        file=stream,
    )


def _read_json(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    try:
        value = json.loads(source.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ValidationError("E001_IO", f"cannot read {source}: {exc}", str(source))
    except json.JSONDecodeError as exc:
        raise ValidationError(
            "E100_SCHEMA",
            f"invalid JSON: {exc.msg}",
            f"{source}:{exc.lineno}:{exc.colno}",
        )
    if not isinstance(value, dict):
        raise ValidationError("E100_SCHEMA", "top-level JSON must be an object", "$")
    return value


def command_generate(args: argparse.Namespace) -> int:
    project_path, truth_path = write_sample(
        args.out,
        seed=args.seed,
        profile=args.profile,
    )
    _print_json(
        {
            "ok": True,
            "project": str(project_path.resolve()),
            "truth": str(truth_path.resolve()),
            "project_sha256": sha256_file(project_path),
            "truth_sha256": sha256_file(truth_path),
        }
    )
    return 0


def command_validate(args: argparse.Namespace) -> int:
    project = load_project(args.input)
    _print_json(
        {
            "ok": True,
            "project_id": project["project_id"],
            "centerline_points": len(project["centerline_points"]),
            "branches": len(project["branches"]),
            "sections": len(project["sections"]),
            "connections": len(project["connections"]),
        }
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    project = load_project(args.input)
    truth_path = Path(args.truth) if args.truth else Path(args.input).with_name("truth.json")
    truth = _read_json(truth_path) if truth_path.is_file() else None
    previous = load_project(args.previous_input) if args.previous_input else None
    summary = run_analysis(
        project,
        truth,
        args.out,
        cache_sources=args.cache_from or [],
        previous_project=previous,
        reference_out=args.reference_out,
    )
    if not args.quiet:
        _print_json(summary)
    return 0 if summary["overall_pass"] else 1


def command_adjust(args: argparse.Namespace) -> int:
    project = load_project(args.input)
    adjusted = adjusted_copy(
        project,
        section_id=args.section,
        chainage=float(args.chainage),
    )
    validate_project(adjusted)
    write_json(args.output, adjusted)
    _print_json(
        {
            "ok": True,
            "output": str(Path(args.output).resolve()),
            "section_id": args.section,
            "new_chainage": float(args.chainage),
        }
    )
    return 0


def command_compare(args: argparse.Namespace) -> int:
    left = Path(args.left)
    right = Path(args.right)
    result: dict[str, Any] = {
        "ok": True,
        "left": str(left.resolve()),
        "right": str(right.resolve()),
        "files": {},
    }
    all_equal = True
    for name in GEOMETRY_FILES:
        left_path = left / name
        right_path = right / name
        if not left_path.is_file() or not right_path.is_file():
            result["files"][name] = {
                "equal": False,
                "error": "missing file",
            }
            all_equal = False
            continue
        left_hash = sha256_file(left_path)
        right_hash = sha256_file(right_path)
        equal = left_hash == right_hash
        all_equal = all_equal and equal
        result["files"][name] = {
            "equal": equal,
            "left_sha256": left_hash,
            "right_sha256": right_hash,
        }
    result["ok"] = all_equal
    result["byte_identical"] = all_equal
    _print_json(result)
    return 0 if all_equal else 1


def command_demo(args: argparse.Namespace) -> int:
    acceptance = run_demo(args.out, seed=args.seed, profile=args.profile)
    if not args.quiet:
        _print_json(acceptance)
    return 0 if acceptance["status"] == "pass" else 1


def command_selftest(args: argparse.Namespace) -> int:
    import tempfile

    with tempfile.TemporaryDirectory(prefix="mine-survey-selftest-") as directory:
        acceptance = run_demo(directory, seed=args.seed, profile="standard")
    _print_json(
        {
            "ok": acceptance["status"] == "pass",
            "acceptance": acceptance,
        }
    )
    return 0 if acceptance["status"] == "pass" else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mine-survey",
        description=(
            "矿山巷道断面/中心线重建、连续镶嵌、分层描边、QC 与增量核验。"
        ),
    )
    parser.add_argument("--version", action="version", version=__version__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子样本与解析真值")
    generate.add_argument("--out", default="workspace/sample", help="输出目录")
    generate.add_argument("--seed", type=int, default=20261129, help="确定性种子")
    generate.add_argument(
        "--profile",
        choices=("standard", "degraded", "critical"),
        default="standard",
        help="标准或低置信度/稀疏退化样本",
    )
    generate.set_defaults(func=command_generate)

    validate = subparsers.add_parser("validate", help="只校验工程输入，不生成几何")
    validate.add_argument("--input", required=True, help="project.json")
    validate.set_defaults(func=command_validate)

    run = subparsers.add_parser("run", help="执行全量重建并输出报告与展示图")
    run.add_argument("--input", required=True, help="project.json")
    run.add_argument("--truth", help="truth.json；省略时读取输入同目录 truth.json")
    run.add_argument("--out", required=True, help="输出目录")
    run.add_argument(
        "--cache-from",
        action="append",
        default=[],
        help="可复用缓存目录（可重复）",
    )
    run.add_argument("--previous-input", help="上一版 project.json，用于标出变化断面")
    run.add_argument("--reference-out", help="全量参考输出目录，用于逐字节对比")
    run.add_argument("--quiet", action="store_true", help="不打印运行摘要")
    run.set_defaults(func=command_run)

    adjust = subparsers.add_parser("adjust", help="移动单个断面测站里程并写新工程")
    adjust.add_argument("--input", required=True, help="原 project.json")
    adjust.add_argument("--output", required=True, help="调整后 project.json")
    adjust.add_argument("--section", required=True, help="断面 id")
    adjust.add_argument("--chainage", required=True, type=float, help="新里程")
    adjust.set_defaults(func=command_adjust)

    compare = subparsers.add_parser("compare", help="逐字节比较两个输出目录的几何")
    compare.add_argument("--left", required=True, help="输出目录 A")
    compare.add_argument("--right", required=True, help="输出目录 B")
    compare.set_defaults(func=command_compare)

    demo = subparsers.add_parser(
        "demo",
        help="一键生成样本、全量、非法输入、增量与全量对照",
    )
    demo.add_argument("--out", default="workspace", help="演示工作目录")
    demo.add_argument("--seed", type=int, default=20261129, help="确定性种子")
    demo.add_argument(
        "--profile",
        choices=("standard", "degraded", "critical"),
        default="standard",
        help="标准或退化样本",
    )
    demo.add_argument("--quiet", action="store_true", help="不打印验收摘要")
    demo.set_defaults(func=command_demo)

    selftest = subparsers.add_parser("selftest", help="在临时目录执行完整验收")
    selftest.add_argument("--seed", type=int, default=20261129, help="确定性种子")
    selftest.set_defaults(func=command_selftest)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except MineSurveyError as exc:
        _print_json(exc.as_dict(), stream=sys.stderr)
        return exc.exit_code
    except KeyboardInterrupt:
        error = ProcessingError(E_INTERNAL, "interrupted", "$")
        _print_json(error.as_dict(), stream=sys.stderr)
        return error.exit_code
    except Exception as exc:  # noqa: BLE001 - stable CLI boundary
        error = ProcessingError(
            E_INTERNAL,
            f"unhandled processing error: {type(exc).__name__}: {exc}",
            "$",
        )
        _print_json(error.as_dict(), stream=sys.stderr)
        return error.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
