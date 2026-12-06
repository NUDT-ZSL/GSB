"""Command-line interface for generation and repeatable arbitration."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .engine import compare_with_truth, run_arbitration
from .generator import DEFAULT_SEED, generate_fixture
from .inputs import load_json


def _print_summary(report: dict[str, Any]) -> None:
    summary = {
        "result_fingerprint": report.get("result_fingerprint"),
        "run_summary": report.get("run_summary"),
        "current_primaries": {
            shard_id: (
                shard_result.get("current_primary") or {}
            ).get("primary_id")
            for shard_id, shard_result in report.get("primary_arbitration", {})
            .get("shards", {})
            .items()
        },
        "truth_check": (
            {
                "passed": report["truth_check"]["passed"],
                "failure_count": report["truth_check"]["failure_count"],
            }
            if "truth_check" in report
            else None
        ),
    }
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2))


def _cmd_generate(args: argparse.Namespace) -> int:
    paths = generate_fixture(args.output_dir, args.seed)
    print(json.dumps({name: str(path) for name, path in paths.items()}, indent=2))
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    report = run_arbitration(
        args.manifest,
        args.replica_logs,
        args.events,
        args.reads,
        args.output_dir,
        args.state_file,
        args.truth,
    )
    _print_summary(report)
    if args.truth and not report["truth_check"]["passed"]:
        return 2
    return 0


def _cmd_demo(args: argparse.Namespace) -> int:
    root = Path(args.output_dir)
    input_dir = root / "input"
    result_dir = root / "result"
    paths = generate_fixture(input_dir, args.seed)
    report = run_arbitration(
        paths["manifest"],
        paths["replica_logs"],
        paths["events"],
        paths["reads"],
        result_dir,
        result_dir / "state.json",
        paths["truth"],
    )
    _print_summary(report)
    print(f"\nDemo inputs:  {input_dir}")
    print(f"Demo results: {result_dir}")
    print(f"Truth check:  {'PASS' if report['truth_check']['passed'] else 'FAIL'}")
    return 0 if report["truth_check"]["passed"] else 2


def _cmd_verify(args: argparse.Namespace) -> int:
    report = load_json(args.result)
    truth = load_json(args.truth)
    check = compare_with_truth(report, truth)
    print(json.dumps(check, ensure_ascii=False, sort_keys=True, indent=2))
    return 0 if check["passed"] else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shoreline-arbiter",
        description="Deterministic replica arbitration for shoreline survey objects.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser(
        "generate", help="Generate the deterministic sample inputs and parsed truth."
    )
    generate.add_argument("--output-dir", required=True)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.set_defaults(handler=_cmd_generate)

    run = subparsers.add_parser(
        "run", aliases=["arbitrate"], help="Run the arbitration kernel."
    )
    run.add_argument("--manifest", required=True)
    run.add_argument("--replica-logs", required=True)
    run.add_argument("--events", required=True)
    run.add_argument("--reads", required=True)
    run.add_argument("--output-dir", required=True)
    run.add_argument(
        "--state-file",
        default=None,
        help="Defaults to <output-dir>/state.json.",
    )
    run.add_argument(
        "--truth",
        default=None,
        help="Optional parsed truth file; a mismatch exits with status 2.",
    )
    run.set_defaults(handler=_cmd_run)

    demo = subparsers.add_parser(
        "demo", help="Generate the fixture, run arbitration and verify embedded truth."
    )
    demo.add_argument("--output-dir", default="demo-output")
    demo.add_argument("--seed", type=int, default=DEFAULT_SEED)
    demo.set_defaults(handler=_cmd_demo)

    verify = subparsers.add_parser(
        "verify", help="Compare an existing arbitration_result.json with parsed truth."
    )
    verify.add_argument("--result", required=True)
    verify.add_argument("--truth", required=True)
    verify.set_defaults(handler=_cmd_verify)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())

