"""Command-line interface for the planning toolkit."""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from typing import Any

from . import (
    ProjectValidationError,
    build_acceptance_project,
    generate_project,
    incremental_replan,
    plan_project,
    validate_project,
)
from .patch import apply_project_patch


def _read_text(source: str) -> str:
    if source == "-":
        return sys.stdin.read()
    with open(source, "r", encoding="utf-8") as handle:
        return handle.read()


def _load_json(source: str) -> Any:
    return json.loads(_read_text(source))


def _load_json_or_literal(value: str | None) -> Any:
    if value is None:
        return None
    if os.path.exists(value):
        return _load_json(value)
    return json.loads(value)


def _dump_json(value: Any, destination: str | None, *, pretty: bool = True) -> None:
    text = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2 if pretty else None,
        separators=None if pretty else (",", ":"),
        allow_nan=False,
    )
    if destination in (None, "-"):
        sys.stdout.write(text)
        sys.stdout.write("\n")
        return
    directory = os.path.dirname(os.path.abspath(destination))
    os.makedirs(directory, exist_ok=True)
    file_descriptor, temporary_path = tempfile.mkstemp(
        prefix=".grid-comm-", suffix=".json", dir=directory, text=True
    )
    try:
        with os.fdopen(file_descriptor, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.write("\n")
        os.replace(temporary_path, destination)
    finally:
        if os.path.exists(temporary_path):
            os.unlink(temporary_path)


def _print_error(exc: Exception, destination: str | None = None) -> None:
    if isinstance(exc, ProjectValidationError):
        _dump_json(exc.as_dict(), destination)
        return
    _dump_json(
        {
            "valid": False,
            "rejected": True,
            "error_count": 1,
            "errors": [
                {
                    "code": "E_RUNTIME",
                    "field_path": "$",
                    "message": str(exc),
                    "station_id": None,
                    "path_id": None,
                    "flow_id": None,
                    "event_id": None,
                }
            ],
        },
        destination,
    )


def _add_common_output(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out", default="-", help="输出 JSON 文件，默认写到标准输出")
    parser.add_argument(
        "--compact", action="store_true", help="不缩进输出 JSON"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="grid-comm-planner",
        description="电网计量通信确定性路径规划器（Python 标准库实现）",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="按固定种子生成工程")
    generate.add_argument("--seed", type=int, default=42)
    generate.add_argument("--sites", type=int, default=4)
    generate.add_argument("--times", type=int, default=12)
    _add_common_output(generate)

    fixture = subparsers.add_parser("fixture", help="输出人工验收样本")
    _add_common_output(fixture)

    validate = subparsers.add_parser("validate", help="校验工程并只输出校验报告")
    validate.add_argument("--input", required=True, help="工程 JSON 文件或 -")
    _add_common_output(validate)

    plan = subparsers.add_parser("plan", help="全量计算路径规划")
    plan.add_argument("--input", required=True, help="工程 JSON 文件或 -")
    plan.add_argument(
        "--patch",
        help="先应用参数补丁；可以是文件路径或内联 JSON",
    )
    _add_common_output(plan)

    incremental = subparsers.add_parser(
        "incremental", help="参数调整后增量重算并做全量逐流逐时刻复核"
    )
    incremental.add_argument("--input", required=True, help="原始工程 JSON")
    incremental.add_argument(
        "--patch", required=True, help="参数补丁文件或内联 JSON"
    )
    incremental.add_argument(
        "--baseline",
        help="原工程的基线 plan JSON；省略时由 --input 自动全量计算",
    )
    _add_common_output(incremental)

    demo = subparsers.add_parser(
        "demo", help="运行人工验收样本、参数调整和增量一致性演示"
    )
    demo.add_argument("--seed", type=int, default=42)
    _add_common_output(demo)
    return parser


def command_generate(args: argparse.Namespace) -> int:
    project = generate_project(
        seed=args.seed,
        site_count=args.sites,
        time_count=args.times,
    )
    _dump_json(project, args.out, pretty=not args.compact)
    return 0


def command_fixture(args: argparse.Namespace) -> int:
    _dump_json(build_acceptance_project(), args.out, pretty=not args.compact)
    return 0


def command_validate(args: argparse.Namespace) -> int:
    project = _load_json(args.input)
    report = validate_project(project)
    _dump_json(report, args.out, pretty=not args.compact)
    return 0 if report["valid"] else 2


def command_plan(args: argparse.Namespace) -> int:
    project = _load_json(args.input)
    patch = _load_json_or_literal(args.patch)
    if patch is not None:
        project = apply_project_patch(project, patch)
    result = plan_project(project)
    _dump_json(result, args.out, pretty=not args.compact)
    return 0


def command_incremental(args: argparse.Namespace) -> int:
    project = _load_json(args.input)
    patch = _load_json_or_literal(args.patch)
    baseline = _load_json(args.baseline) if args.baseline else None
    result = incremental_replan(project, patch, baseline_plan=baseline)
    _dump_json(result, args.out, pretty=not args.compact)
    return 0 if result["comparison"]["consistent"] else 3


def command_demo(args: argparse.Namespace) -> int:
    fixture_project = build_acceptance_project()
    fixture_plan = plan_project(fixture_project)
    patch = {
        "paths": {
            "P1": {"health_thresholds": {"max_latency_ms": 8}},
            "P3": {"first_hop": "FH-X"},
        }
    }
    incremental = incremental_replan(
        fixture_project,
        patch,
        baseline_plan=fixture_plan,
    )
    generated = generate_project(seed=args.seed)
    generated_plan = plan_project(generated)
    generated_patch = {
        "paths": {
            "P-01-1": {"health_thresholds": {"max_latency_ms": 8}},
        }
    }
    generated_incremental = incremental_replan(
        generated,
        generated_patch,
        baseline_plan=generated_plan,
    )
    report = {
        "fixture": {
            "valid": validate_project(fixture_project)["valid"],
            "summary": fixture_plan["summary"],
            "switches": fixture_plan["switches"],
            "contention_records": fixture_plan["contention_records"],
            "flapping_flow_ids": fixture_plan["flapping_flows"],
            "incremental": {
                "patch": patch,
                "affected_flow_ids": incremental["affected_flow_ids"],
                "reused_flow_ids": incremental["reused_flow_ids"],
                "comparison": incremental["comparison"],
            },
        },
        "generated": {
            "seed": args.seed,
            "fingerprint_repeatable": generate_project(seed=args.seed)
            == generated,
            "summary": generated_plan["summary"],
            "incremental": {
                "patch": generated_patch,
                "affected_flow_ids": generated_incremental["affected_flow_ids"],
                "reused_flow_ids": generated_incremental["reused_flow_ids"],
                "comparison": generated_incremental["comparison"],
            },
        },
    }
    report["all_checks_passed"] = bool(
        report["fixture"]["valid"]
        and report["fixture"]["incremental"]["comparison"]["consistent"]
        and report["generated"]["fingerprint_repeatable"]
        and report["generated"]["incremental"]["comparison"]["consistent"]
    )
    _dump_json(report, args.out, pretty=not args.compact)
    return 0 if report["all_checks_passed"] else 3


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        "generate": command_generate,
        "fixture": command_fixture,
        "validate": command_validate,
        "plan": command_plan,
        "incremental": command_incremental,
        "demo": command_demo,
    }
    try:
        return handlers[args.command](args)
    except (ProjectValidationError, ValueError, OSError, json.JSONDecodeError) as exc:
        _print_error(exc, getattr(args, "out", None))
        return 2
