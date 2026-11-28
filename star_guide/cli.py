"""Command-line entry point for the guidance kernel."""

from __future__ import annotations

import argparse
import json
import sys
import traceback
from pathlib import Path
from typing import Any

from .errors import (
    EXIT_INCREMENTAL_MISMATCH,
    EXIT_INTERNAL,
    EXIT_INVALID_INPUT,
    EXIT_REFERENCE_MISMATCH,
    GuideError,
)
from .generator import DEFAULT_SEED, generate_sample
from .incremental import run_incremental
from .io_utils import load_json, sha256_file, write_json, write_jsonl
from .model import GUIDE_VERSION, MODEL_SPEC
from .reports import build_report, build_timeline
from .reference import verify_timeline
from .runner import execute_run, load_session, write_failure


def _print(value: dict[str, Any]) -> None:
    print(json.dumps(value, ensure_ascii=False, sort_keys=True))


def _write_incremental_outputs(
    output_dir: Path,
    session: Any,
    outcome: Any,
    *,
    data_dir: Path,
    mutations_path: Path,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    full_report = build_report(outcome.full, session)
    full_timeline = build_timeline(outcome.full, full_report)
    incremental_timeline = build_timeline(
        outcome.incremental, build_report(outcome.incremental, session)
    )
    baseline_timeline = build_timeline(
        outcome.baseline, build_report(outcome.baseline, session)
    )
    report = outcome.report
    report["adopted_result"] = "incremental" if outcome.matched else None
    report["comparison_rule"] = (
        "entire per-step output object, including attention, alert, state, memory and prompt fields"
    )
    paths = [
        write_json(output_dir / "incremental_report.json", report),
        write_json(output_dir / "full_timeline.json", full_timeline),
        write_json(output_dir / "incremental_timeline.json", incremental_timeline),
        write_json(output_dir / "baseline_timeline.json", baseline_timeline),
        write_jsonl(output_dir / "diagnostics_full.jsonl", outcome.full.steps),
        write_jsonl(
            output_dir / "diagnostics_incremental.jsonl", outcome.incremental.steps
        ),
        write_json(output_dir / "mutated_interactions.json", {
            "schema_version": 1,
            "session": session.public_session,
            "interactions": outcome.modified_interactions,
        }),
    ]
    input_paths = [
        data_dir / "catalog.json",
        data_dir / "positions.json",
        data_dir / "interactions.json",
        mutations_path,
    ]
    manifest = {
        "schema_version": 1,
        "guide_version": GUIDE_VERSION,
        "command": "incremental",
        "model": MODEL_SPEC,
        "inputs": {
            str(path): sha256_file(path)
            for path in sorted(set(input_paths), key=lambda item: str(item))
        },
        "outputs": {
            str(path): sha256_file(path)
            for path in sorted(set(paths), key=lambda item: str(item))
        },
        "match": outcome.matched,
        "first_mismatch_step": report["first_mismatch_step"],
    }
    write_json(output_dir / "manifest.json", manifest)
    return report


def cmd_generate(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    try:
        result = generate_sample(args.out, seed=args.seed)
        return 0, {"ok": True, **result}
    except GuideError as exc:
        return exc.exit_code, exc.as_dict()


def cmd_run(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    return execute_run(args.data, args.out, interactions_path=args.interactions)


def cmd_incremental(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    data_dir = Path(args.data)
    output_dir = Path(args.out)
    mutations_path = Path(args.mutations)
    session = None
    try:
        session = load_session(data_dir)
        mutation_spec = load_json(mutations_path)
        outcome = run_incremental(session, mutation_spec)
        report = _write_incremental_outputs(
            output_dir,
            session,
            outcome,
            data_dir=data_dir,
            mutations_path=mutations_path,
        )
        summary = {
            "ok": outcome.matched,
            "output_dir": str(output_dir),
            "match": outcome.matched,
            "first_mismatch_step": report["first_mismatch_step"],
            "affected_start": outcome.affected_start,
            "prefix_steps_reused": outcome.affected_start,
            "suffix_steps_recomputed": len(outcome.modified_interactions)
            - outcome.affected_start,
            "full_step_count": len(outcome.full.steps),
        }
        if outcome.matched:
            return 0, summary
        error = GuideError(
            "E_INCREMENTAL_MISMATCH",
            f"incremental replay diverged from full replay at step {report['first_mismatch_step']}",
            exit_code=EXIT_INCREMENTAL_MISMATCH,
            step=report["first_mismatch_step"],
            details={"report_path": str(output_dir / "incremental_report.json")},
        )
        error_payload = {
            "schema_version": 1,
            "ok": False,
            "error": error.as_dict(),
            "incremental_report": report,
        }
        write_json(output_dir / "error.json", error_payload)
        return EXIT_INCREMENTAL_MISMATCH, {
            **summary,
            "ok": False,
            "business_code": error.code,
            "exit_code": EXIT_INCREMENTAL_MISMATCH,
        }
    except GuideError as exc:
        if session is not None:
            write_failure(output_dir, exc, session=session)
        else:
            output_dir.mkdir(parents=True, exist_ok=True)
            write_json(output_dir / "error.json", {"ok": False, "error": exc.as_dict()})
        return exc.exit_code, {
            "ok": False,
            "output_dir": str(output_dir),
            **exc.as_dict(),
        }


def cmd_verify(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    data_dir = Path(args.data)
    timeline_path = Path(args.timeline)
    output_path = (
        Path(args.out)
        if args.out
        else timeline_path.parent / "verification_report.json"
    )
    try:
        session = load_session(data_dir)
        timeline = load_json(timeline_path)
        if not isinstance(timeline, dict) or timeline.get("ok") is False:
            raise GuideError(
                "E_INVALID_INPUT",
                "timeline is not a successful run",
                exit_code=EXIT_INVALID_INPUT,
                details={"timeline": str(timeline_path)},
            )
        truth_path = Path(args.truth) if args.truth else data_dir / "truth.json"
        truth = load_json(truth_path) if truth_path.exists() else None
        report = verify_timeline(session, timeline, truth)
        report["timeline"] = str(timeline_path)
        report["truth"] = None if truth is None else str(truth_path)
        write_json(output_path, report)
        summary = {
            "ok": report["overall_match"],
            "output": str(output_path),
            "match": report["match"],
            "truth_match": report["truth_match"],
            "first_mismatch_step": report["first_mismatch_step"],
            "reference_step_count": report["reference_step_count"],
        }
        if report["overall_match"]:
            return 0, summary
        return EXIT_REFERENCE_MISMATCH, {
            **summary,
            "ok": False,
            "business_code": "E_REFERENCE_MISMATCH",
            "exit_code": EXIT_REFERENCE_MISMATCH,
        }
    except GuideError as exc:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        write_json(
            output_path,
            {"schema_version": 1, "ok": False, "error": exc.as_dict()},
        )
        return exc.exit_code, exc.as_dict()


def cmd_demo(args: argparse.Namespace) -> tuple[int, dict[str, Any]]:
    root = Path(args.out)
    data_dir = root / "data"
    run_dir = root / "run"
    incremental_dir = root / "incremental"
    generated = generate_sample(data_dir, seed=args.seed)
    run_exit, run_summary = execute_run(data_dir, run_dir)
    if run_exit != 0:
        summary = {
            "ok": False,
            "stage": "run",
            "data": generated,
            "run": run_summary,
        }
        write_json(root / "demo_summary.json", summary)
        return run_exit, summary
    session = load_session(data_dir)
    truth = load_json(data_dir / "truth.json")
    verification = verify_timeline(
        session, load_json(run_dir / "timeline.json"), truth
    )
    verification["timeline"] = str(run_dir / "timeline.json")
    verification["truth"] = str(data_dir / "truth.json")
    write_json(root / "verification_report.json", verification)
    if not verification["overall_match"]:
        summary = {
            "ok": False,
            "stage": "verify",
            "data": generated,
            "run": run_summary,
            "verification": {
                "match": verification["match"],
                "truth_match": verification["truth_match"],
                "first_mismatch_step": verification["first_mismatch_step"],
            },
            "output_dir": str(root),
        }
        write_json(root / "demo_summary.json", summary)
        return EXIT_REFERENCE_MISMATCH, {
            **summary,
            "business_code": "E_REFERENCE_MISMATCH",
            "exit_code": EXIT_REFERENCE_MISMATCH,
        }
    mutation_spec = load_json(data_dir / "mutations.json")
    outcome = run_incremental(session, mutation_spec)
    incremental_report = _write_incremental_outputs(
        incremental_dir,
        session,
        outcome,
        data_dir=data_dir,
        mutations_path=data_dir / "mutations.json",
    )
    summary = {
        "ok": outcome.matched,
        "data": generated,
        "run": run_summary,
        "verification": {
            "match": verification["match"],
            "truth_match": verification["truth_match"],
            "first_mismatch_step": verification["first_mismatch_step"],
        },
        "incremental": {
            "match": outcome.matched,
            "first_mismatch_step": incremental_report["first_mismatch_step"],
            "affected_start": outcome.affected_start,
            "prefix_steps_reused": outcome.affected_start,
            "suffix_steps_recomputed": len(outcome.modified_interactions)
            - outcome.affected_start,
        },
        "output_dir": str(root),
    }
    write_json(root / "demo_summary.json", summary)
    if outcome.matched:
        return 0, summary
    return EXIT_INCREMENTAL_MISMATCH, {
        **summary,
        "ok": False,
        "business_code": "E_INCREMENTAL_MISMATCH",
        "exit_code": EXIT_INCREMENTAL_MISMATCH,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m star_guide",
        description="确定性星空观测向导决策内核",
    )
    parser.add_argument("--version", action="version", version=GUIDE_VERSION)
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子的样本数据")
    generate.add_argument("--out", required=True, help="样本输出目录")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.set_defaults(func=cmd_generate)

    run = subparsers.add_parser("run", help="全量推演并写出诊断时间线")
    run.add_argument("--data", required=True, help="包含 catalog/positions/interactions 的目录")
    run.add_argument("--out", required=True, help="结果目录")
    run.add_argument("--interactions", default=None, help="可选交互 JSON 覆盖文件")
    run.set_defaults(func=cmd_run)

    incremental = subparsers.add_parser("incremental", help="局部调整后的增量重算")
    incremental.add_argument("--data", required=True)
    incremental.add_argument("--mutations", required=True)
    incremental.add_argument("--out", required=True)
    incremental.set_defaults(func=cmd_incremental)

    verify = subparsers.add_parser("verify", help="使用独立参考回放核对时间线")
    verify.add_argument("--data", required=True)
    verify.add_argument("--timeline", required=True)
    verify.add_argument("--truth", default=None)
    verify.add_argument("--out", default=None)
    verify.set_defaults(func=cmd_verify)

    demo = subparsers.add_parser("demo", help="一键生成、全量推演并验证增量重算")
    demo.add_argument("--out", required=True)
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.set_defaults(func=cmd_demo)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        exit_code, summary = args.func(args)
        _print(summary)
        return int(exit_code)
    except GuideError as exc:
        _print(exc.as_dict())
        return exc.exit_code
    except Exception as exc:  # pragma: no cover - final safety net for CLI users
        traceback.print_exc(file=sys.stderr)
        _print(
            {
                "ok": False,
                "business_code": "E_INTERNAL",
                "exit_code": EXIT_INTERNAL,
                "message": str(exc),
            }
        )
        return EXIT_INTERNAL
