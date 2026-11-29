"""Command-line interface for the ledger engine."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .analysis import analyze_ledger
from .changes import IncrementalLedger
from .generator import DEFAULT_SEED, generate_sample
from .io import (
    load_changes_file,
    load_input_dir,
    write_analysis_files,
    write_changes_file,
    write_input_dir,
    write_json,
)
from .model import ValidationError, parse_ledger


def generate_sample_files(seed: int, input_dir: str | Path) -> dict[str, Any]:
    sample = generate_sample(seed)
    root = Path(input_dir)
    write_input_dir(root, sample)
    write_changes_file(root / "changes.json", sample["changes"])
    write_json(root / "sample_manifest.json", sample["sample_manifest"])
    return sample


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _write_verification(output_dir: str | Path, verification: dict[str, Any]) -> None:
    write_json(Path(output_dir) / "change_verification.json", verification)


def cmd_generate(args: argparse.Namespace) -> int:
    sample = generate_sample_files(args.seed, args.input_dir)
    _print_json(
        {
            "input_dir": str(Path(args.input_dir).resolve()),
            "seed": args.seed,
            "counts": sample["sample_manifest"]["counts"],
            "edge_cases": sample["sample_manifest"]["expected_edge_cases"],
        }
    )
    return 0


def cmd_analyze(args: argparse.Namespace) -> int:
    raw = load_input_dir(args.input_dir)
    changes: list[dict[str, Any]] = []
    if args.changes_file:
        changes = [dict(change) for change in load_changes_file(args.changes_file)]

    if changes:
        session = IncrementalLedger(raw)
        application_log = [result.as_dict() for result in session.apply_many(changes)]
        analysis = session.analysis
        write_json(Path(args.output_dir) / "change_application_log.json", application_log)
        if args.verify_full:
            verification = session.verify_against_full_rebuild()
            replay = session.verify_replay_does_not_stack()
            verification["replay"] = replay
            _write_verification(args.output_dir, verification)
    else:
        analysis = analyze_ledger(parse_ledger(raw))

    write_analysis_files(args.output_dir, analysis)
    _print_json(
        {
            "output_dir": str(Path(args.output_dir).resolve()),
            "valid_report_count": analysis["run_summary"]["valid_report_count"],
            "unmatched_report_count": analysis["run_summary"]["unmatched_report_count"],
            "overdue_count": analysis["run_summary"]["overdue_count"],
            "pending_facility_count": analysis["run_summary"]["pending_facility_count"],
            "conservation_balanced": analysis["run_summary"]["conservation_balanced"],
        }
    )
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    input_dir = Path(args.input_dir)
    output_root = Path(args.output_dir)
    sample = generate_sample_files(args.seed, input_dir)
    raw = load_input_dir(input_dir)
    changes = [dict(change) for change in sample["changes"]]

    base_analysis = analyze_ledger(parse_ledger(raw))
    base_output = output_root / "base"
    write_analysis_files(base_output, base_analysis)

    session = IncrementalLedger(raw)
    application_log = [result.as_dict() for result in session.apply_many(changes)]
    changed_output = output_root / "changed"
    write_analysis_files(changed_output, session.analysis)
    write_json(output_root / "change_application_log.json", application_log)

    replay = session.verify_replay_does_not_stack()
    verification = session.verify_against_full_rebuild()
    verification["replay"] = replay
    _write_verification(output_root, verification)

    demo_manifest = {
        "seed": args.seed,
        "input_dir": str(input_dir.resolve()),
        "base_output_dir": str(base_output.resolve()),
        "changed_output_dir": str(changed_output.resolve()),
        "base_summary": base_analysis["run_summary"],
        "changed_summary": session.analysis["run_summary"],
        "applied_change_count": session.accepted_change_count,
        "replayed_change_count": replay["replayed_change_count"],
        "idempotent_replay": replay["idempotent"],
        "incremental_matches_full_rebuild": verification["identical"],
        "incremental_sha256": verification["incremental_sha256"],
        "full_rebuild_sha256": verification["full_rebuild_sha256"],
        "edge_cases": sample["sample_manifest"]["expected_edge_cases"],
    }
    write_json(output_root / "demo_manifest.json", demo_manifest)
    _print_json(demo_manifest)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="本地市政设施巡检台账内核（仅使用 Python 标准库）"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成固定种子输入样本")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument("--input-dir", default="sample_inputs")
    generate_parser.set_defaults(handler=cmd_generate)

    analyze_parser = subparsers.add_parser("analyze", help="分析台账并写入结果文件")
    analyze_parser.add_argument("--input-dir", default="sample_inputs")
    analyze_parser.add_argument("--output-dir", default="output")
    analyze_parser.add_argument("--changes-file")
    analyze_parser.add_argument(
        "--verify-full",
        action="store_true",
        help="变更后与基线全量重建做逐节一致性校验",
    )
    analyze_parser.set_defaults(handler=cmd_analyze)

    demo_parser = subparsers.add_parser(
        "demo", help="生成样本、跑基线、应用变更并验证幂等与全量一致性"
    )
    demo_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo_parser.add_argument("--input-dir", default="sample_inputs")
    demo_parser.add_argument("--output-dir", default="output")
    demo_parser.set_defaults(handler=cmd_demo)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.handler(args)
    except (ValidationError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
