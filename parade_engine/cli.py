"""Command-line entry points for the parade experience engine."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from .engine import (
    build_report,
    compile_project,
    frame_result_sha256,
)
from .generator import generate_project
from .revision import error_catalog, evaluate_demo_revisions
from .utils import canonical_json
from .validation import validate_project


def _json_dump(payload: Any, pretty: bool = True) -> str:
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        indent=2 if pretty else None,
        separators=None if pretty else (",", ":"),
    )


def _warnings_by_code(report: dict[str, Any]) -> dict[str, int]:
    counts = Counter(item.get("code", "UNKNOWN") for item in report.get("warnings", []))
    return dict(sorted(counts.items()))


def build_demo_report(seed: int) -> tuple[dict[str, Any], dict[str, Any]]:
    project = generate_project(seed)
    compiled = compile_project(project)
    report = build_report(compiled)
    report["business_error_catalog"] = error_catalog()

    replay_project = generate_project(seed)
    replay_compiled = compile_project(replay_project)
    deterministic_replay = (
        project.fingerprint == replay_project.fingerprint
        and frame_result_sha256(compiled.frames)
        == frame_result_sha256(replay_compiled.frames)
        and canonical_json(report["frames"])
        == canonical_json(build_report(replay_compiled)["frames"])
    )

    revisions = evaluate_demo_revisions(project, compiled)
    report["revisions"] = revisions
    warning_codes = {
        warning["code"]
        for frame in compiled.frames
        for warning in frame["warnings"]
    }
    over_limit_items = [
        item
        for frame in compiled.frames
        for item in frame["over_limit_devices"]
    ]
    applied_revisions = [
        revision for revision in revisions if revision["status"] == "applied"
    ]
    rejected_revisions = [
        revision for revision in revisions if revision["status"] == "rejected"
    ]
    report["acceptance_checks"] = {
        "deterministic_same_seed_replay": deterministic_replay,
        "frame_count": len(compiled.frames),
        "all_revision_incremental_results_match_full": all(
            revision.get("comparison", {}).get("match") is True
            for revision in applied_revisions
        ),
        "applied_revision_count": len(applied_revisions),
        "rejected_revision_count": len(rejected_revisions),
        "rejected_revision_error_codes": sorted(
            {
                error["code"]
                for revision in rejected_revisions
                for error in revision["business_errors"]
            }
        ),
        "exact_internal_segment_boundary_observed": "W_SEGMENT_BOUNDARY_OVERLAP"
        in warning_codes,
        "route_overshoot_observed": "W_ROUTE_OVERSHOOT" in warning_codes,
        "audio_channel_excess_observed": any(
            item["audio_channel_excess"] for item in over_limit_items
        ),
        "light_fixture_excess_observed": any(
            item["light_fixture_excess"] for item in over_limit_items
        ),
        "response_latency_excess_observed": any(
            item["response_latency_excess_frames"] for item in over_limit_items
        ),
        "business_errors_empty": not report["business_errors"],
    }
    summary_envelope = {
        "seed": seed,
        "project_fingerprint": project.fingerprint,
        "frame_count": len(compiled.frames),
        "summary": report["summary"],
        "business_errors": report["business_errors"],
        "warnings_by_code": _warnings_by_code(report),
        "acceptance_checks": report["acceptance_checks"],
        "revisions": [
            {
                "id": revision["id"],
                "status": revision["status"],
                "affected_segments": revision.get("affected", {}).get("segments", []),
                "affected_trigger_ids": revision.get("affected", {}).get("triggers", []),
                "comparison_match": revision.get("comparison", {}).get("match"),
                "first_mismatch": revision.get("comparison", {}).get("first_mismatch"),
                "business_errors": revision["business_errors"],
            }
            for revision in revisions
        ],
    }
    return report, summary_envelope


def _write_report(report: dict[str, Any], output: str | None, pretty: bool) -> str | None:
    if not output or output == "-":
        return None
    path = Path(output)
    if path.parent and str(path.parent) != ".":
        path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json_dump(report, pretty=pretty) + "\n", encoding="utf-8")
    return str(path)


def command_demo(args: argparse.Namespace) -> int:
    report, summary = build_demo_report(args.seed)
    output_path = _write_report(report, args.output, not args.compact)
    if output_path:
        summary = {**summary, "report_path": output_path}
    if args.print_mode == "full":
        print(_json_dump(report, pretty=not args.compact))
    elif args.print_mode == "summary":
        print(_json_dump(summary, pretty=not args.compact))
    errors = report.get("business_errors", [])
    if errors:
        print(
            f"{len(errors)} business error(s); see report for details",
            file=sys.stderr,
        )
        return 1
    checks = report.get("acceptance_checks", {})
    if not all(
        checks.get(key, False)
        for key in (
            "deterministic_same_seed_replay",
            "all_revision_incremental_results_match_full",
            "business_errors_empty",
        )
    ):
        print("acceptance check failed; see report for details", file=sys.stderr)
        return 1
    return 0


def command_validate(args: argparse.Namespace) -> int:
    project = generate_project(args.seed)
    errors = validate_project(project)
    payload = {
        "seed": args.seed,
        "project_fingerprint": project.fingerprint,
        "valid": not errors,
        "business_errors": [error.to_dict() for error in errors],
    }
    print(_json_dump(payload, pretty=not args.compact))
    return 0 if not errors else 1


def command_revisions(args: argparse.Namespace) -> int:
    project = generate_project(args.seed)
    compiled = compile_project(project)
    revisions = evaluate_demo_revisions(project, compiled)
    payload = {
        "seed": args.seed,
        "project_fingerprint": project.fingerprint,
        "revisions": revisions,
        "business_error_catalog": error_catalog(),
    }
    output_path = _write_report(payload, args.output, not args.compact)
    if output_path:
        print(_json_dump({"report_path": output_path, "revision_count": len(revisions)}, pretty=True))
    else:
        print(_json_dump(payload, pretty=not args.compact))
    return 0 if all(
        revision["status"] == "applied"
        and revision.get("comparison", {}).get("match") is True
        for revision in revisions
        if not revision["id"].startswith("rev-rejected")
    ) else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="parade-engine",
        description="确定性花车巡游体验工程编排与局部修订引擎",
    )
    subparsers = parser.add_subparsers(dest="command")

    demo = subparsers.add_parser("demo", help="生成固定种子示例并输出完整报告")
    demo.add_argument("--seed", type=int, default=42, help="固定种子，默认 42")
    demo.add_argument(
        "--output",
        default="artifacts/demo_report.json",
        help="报告输出路径；使用 - 不写文件",
    )
    demo.add_argument(
        "--print",
        dest="print_mode",
        choices=("summary", "full", "none"),
        default="summary",
        help="stdout 输出模式：摘要、完整报告或不输出",
    )
    demo.add_argument("--compact", action="store_true", help="输出紧凑 JSON")
    demo.set_defaults(handler=command_demo)

    validate = subparsers.add_parser("validate", help="生成并校验示例工程")
    validate.add_argument("--seed", type=int, default=42)
    validate.add_argument("--compact", action="store_true")
    validate.set_defaults(handler=command_validate)

    revisions = subparsers.add_parser("revisions", help="运行局部修订与增量/全量比对")
    revisions.add_argument("--seed", type=int, default=42)
    revisions.add_argument("--output", default=None)
    revisions.add_argument("--compact", action="store_true")
    revisions.set_defaults(handler=command_revisions)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    if not raw_args or (
        raw_args[0] not in {"demo", "validate", "revisions", "-h", "--help"}
    ):
        # `python -m parade_engine` and `./run_demo.py` run the example.
        raw_args = ["demo", *raw_args]
    args = parser.parse_args(raw_args)
    return int(args.handler(args))
