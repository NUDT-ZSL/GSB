from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .diagnostics import build_diagnostics, render_diagnostics
from .generator import generate_scenario
from .recovery import RecoveryError, recover_scenario


DEFAULT_SCENARIO = "artifacts/lab-scenario"


def _print_recovery_summary(report: dict[str, Any]) -> None:
    print(
        f"recovery: run={report['run_id']} "
        f"target={report['target']['logical_time']} "
        f"wal_end_segment={report['replay']['wal_end_segment_id']}"
    )
    overflow = report["replay"]["overflow_record"]
    print(
        f"replay endpoint: logical_time={report['replay']['last_applied_logical_time']} "
        f"({report['replay']['last_applied_logical_time_iso']}) "
        f"segment={report['replay']['last_applied_segment_id']}"
    )
    if overflow is not None:
        print(
            f"first overflow excluded: logical_time={overflow['logical_time']} "
            f"segment={overflow['segment_id']} type={overflow['record_type']}"
        )
    print(f"snapshot: {report['snapshot']['path']}")
    for table in report["tables"]:
        print(
            f"  {table['table']}: rows={table['actual_row_count']} "
            f"expected={table['expected_row_count']} "
            f"delta={table['row_count_delta']} -> {table['conclusion']}"
        )
    print(f"misdelete-window events: {len(report['deleted_events'])}")
    print(f"invalid WAL segments: {len(report['invalid_segments'])}")
    print(
        "validation: "
        + ("PASS" if report["validation"]["can_continue_analysis"] else "FAIL")
    )


def _command_generate(args: argparse.Namespace) -> int:
    manifest_path = Path(args.scenario) / "manifest.json"
    reused = False
    if manifest_path.exists() and not args.force:
        with manifest_path.open("r", encoding="utf-8") as handle:
            manifest = json.load(handle)
        if int(manifest.get("seed", -1)) != args.seed:
            print(
                "error: scenario exists with a different seed; use --force "
                "to regenerate it",
                file=sys.stderr,
            )
            return 2
        reused = True
    else:
        manifest = generate_scenario(
            args.scenario,
            seed=args.seed,
            force=args.force,
        )
    print(f"scenario: {Path(args.scenario).resolve()}")
    print(f"seed: {manifest['seed']}")
    print(f"generation: {'reused existing deterministic fixture' if reused else 'created'}")
    print(f"base backup sha256: {manifest['source_backup']['sha256']}")
    print(
        f"WAL segments: {manifest['wal']['segment_count']} "
        f"(usable {manifest['wal']['usable_segment_count']}, "
        f"unusable {len(manifest['wal']['unusable_segments'])})"
    )
    print(f"target: {manifest['target']['logical_time']}")
    print(f"expected events in incident window: {manifest['expected']['deleted_event_count']}")
    return 0


def _command_recover(args: argparse.Namespace) -> int:
    report = recover_scenario(
        args.scenario,
        target=args.target,
        allow_timeline_gaps=args.allow_timeline_gaps,
    )
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        _print_recovery_summary(report)
    return 0 if report["validation"]["can_continue_analysis"] else 1


def _command_diagnose(args: argparse.Namespace) -> int:
    diagnostics = build_diagnostics(args.scenario, run_id=args.run_id)
    if args.json:
        print(json.dumps(diagnostics, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        print(render_diagnostics(diagnostics))
    return 0 if diagnostics["validation"]["can_continue_analysis"] else 1


def _command_demo(args: argparse.Namespace) -> int:
    print("== generate ==")
    generate_rc = _command_generate(
        argparse.Namespace(
            scenario=args.scenario,
            seed=args.seed,
            force=True,
        )
    )
    if generate_rc:
        return generate_rc
    print()
    print("== recover ==")
    report = recover_scenario(args.scenario, target="auto")
    _print_recovery_summary(report)
    print()
    print("== diagnose ==")
    diagnostics = build_diagnostics(args.scenario)
    print(render_diagnostics(diagnostics))
    return 0 if report["validation"]["can_continue_analysis"] else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lab-recovery",
        description=(
            "Deterministic auditory-lab WAL generator, recovery kernel, "
            "and validation diagnostics"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="create deterministic fixture")
    generate.add_argument("--scenario", default=DEFAULT_SCENARIO)
    generate.add_argument("--seed", type=int, default=20261203)
    generate.add_argument("--force", action="store_true")
    generate.set_defaults(handler=_command_generate)

    recover = subparsers.add_parser("recover", help="replay WAL into a new snapshot")
    recover.add_argument("--scenario", default=DEFAULT_SCENARIO)
    recover.add_argument(
        "--target",
        default="auto",
        help="logical millisecond tick, ISO-8601 time, or auto",
    )
    recover.add_argument("--json", action="store_true")
    recover.add_argument(
        "--allow-timeline-gaps",
        action="store_true",
        help="diagnostic override; apply WAL despite a segment gap",
    )
    recover.set_defaults(handler=_command_recover)

    diagnose = subparsers.add_parser("diagnose", help="render validation diagnostics")
    diagnose.add_argument("--scenario", default=DEFAULT_SCENARIO)
    diagnose.add_argument("--run-id")
    diagnose.add_argument("--json", action="store_true")
    diagnose.set_defaults(handler=_command_diagnose)

    demo = subparsers.add_parser(
        "demo",
        aliases=["all", "run"],
        help="generate, recover, and diagnose in one command",
    )
    demo.add_argument("--scenario", default=DEFAULT_SCENARIO)
    demo.add_argument("--seed", type=int, default=20261203)
    demo.set_defaults(handler=_command_demo)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except (RecoveryError, FileExistsError, FileNotFoundError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
