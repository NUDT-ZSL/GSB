"""Command-line interface for generation, replay, resume and diagnostics."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .checkpoint import CheckpointStore
from .generation import generate_all
from .reporting import load_diagnostic
from .runner import execute_scenario
from .scenarios import scenario_names


def _default_scenario_dir(name: str) -> str:
    return f"data/scenarios/{name}"


def _default_output(name: str) -> str:
    return f"artifacts/runs/{name}"


def _cmd_generate(args: argparse.Namespace) -> int:
    names = tuple(args.scenario) if args.scenario else scenario_names()
    results = generate_all(args.out, force=args.force, names=names)
    print(
        json.dumps(
            {"generated": results, "output_root": str(Path(args.out))},
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )
    return 0


def _resolve_paths(args: argparse.Namespace) -> tuple[str, str]:
    scenario_dir = args.scenario or _default_scenario_dir(args.name)
    output_name = Path(scenario_dir).name if args.scenario else args.name
    output_dir = args.output or _default_output(output_name)
    return scenario_dir, output_dir


def _print_execution_summary(outcome: Any, output_dir: str | None = None) -> None:
    if outcome.result is None:
        print(
            json.dumps(
                {
                    "status": "checkpointed",
                    "stopped_at_tick": outcome.stopped_at_tick,
                    "checkpoint_generation": outcome.checkpoint_generation,
                },
                ensure_ascii=False,
                sort_keys=True,
            )
        )
        return
    report = outcome.oracle_report
    assert report is not None
    summary = outcome.result.topic_summary
    drop_total = sum(entry["count"] for entry in outcome.result.ledger["drops"])
    print(
        json.dumps(
            {
                "status": "complete" if report["ok"] else "oracle_mismatch",
                "scenario": outcome.result.scenario,
                "accepted_events": summary["accepted_event_count"],
                "rejected_events": summary["rejected_event_count"],
                "adjustments": len(outcome.result.ledger["adjustments"]),
                "dropped_events": drop_total,
                "max_waterline": report["capacity_guard"]["max_main_waterline"],
                "oracle_ok": report["ok"],
                "first_mismatch": report["first_mismatch"],
                "checkpoint_generation": outcome.checkpoint_generation,
                "artifacts": output_dir,
                "artifact_files": (
                    len(outcome.manifest["files"]) if outcome.manifest else 0
                ),
            },
            ensure_ascii=False,
            indent=2,
            sort_keys=True,
        )
    )


def _fresh_checkpoint(path: str | None) -> None:
    if not path:
        return
    checkpoint = Path(path)
    for candidate in (checkpoint, checkpoint.with_suffix(checkpoint.suffix + ".lock")):
        candidate.unlink(missing_ok=True)


def _cmd_run(args: argparse.Namespace) -> int:
    scenario_dir, output_dir = _resolve_paths(args)
    if args.fresh_checkpoint:
        _fresh_checkpoint(args.checkpoint)
    outcome = execute_scenario(
        scenario_dir,
        output_dir=output_dir,
        checkpoint_path=args.checkpoint,
        checkpoint_every=args.checkpoint_every,
        stop_at_tick=args.stop_at,
    )
    _print_execution_summary(outcome, output_dir)
    if outcome.oracle_report is not None and not outcome.oracle_report["ok"]:
        return 2
    return 0


def _cmd_resume(args: argparse.Namespace) -> int:
    scenario_dir, output_dir = _resolve_paths(args)
    if not args.checkpoint:
        raise SystemExit("resume requires --checkpoint")
    outcome = execute_scenario(
        scenario_dir,
        output_dir=output_dir,
        checkpoint_path=args.checkpoint,
        checkpoint_every=args.checkpoint_every,
        resume=True,
    )
    _print_execution_summary(outcome, output_dir)
    if outcome.oracle_report is not None and not outcome.oracle_report["ok"]:
        return 2
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    scenario_dir, _ = _resolve_paths(args)
    outcome = execute_scenario(scenario_dir)
    report = outcome.oracle_report
    assert report is not None
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True))
    return 0 if report["ok"] else 2


def _cmd_checkpoint_info(args: argparse.Namespace) -> int:
    info = CheckpointStore(args.checkpoint).inspect()
    print(json.dumps(info, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _print_adjustment_table(diagnostic: dict[str, Any]) -> None:
    adjustments = diagnostic["adjustment_timeline"]
    if not adjustments:
        print("  (no adjustments)")
        return
    print("  tick  action       conc(batch)  rate       waterline")
    for entry in adjustments:
        print(
            f"  {entry['tick']:>4}  {entry['action']:<11} "
            f"{entry['old_concurrency']}({entry['old_batch']})"
            f"->{entry['new_concurrency']}({entry['new_batch']})  "
            f"{entry['old_processing_rate']:>4}->{entry['new_processing_rate']:<4} "
            f"{entry['waterline_before']:>6}->{entry['waterline_after']:<6}"
        )


def _print_curve(diagnostic: dict[str, Any], every: int) -> None:
    curve = diagnostic["curve"]
    print("  tick  backlog  lag  conc  batch  arrival  consumed  dropped")
    for entry in curve:
        if every > 1 and entry["tick"] % every != 0:
            if entry is not curve[-1]:
                continue
        print(
            f"  {entry['tick']:>4}  {entry['backlog']:>7}  {entry['lag_ticks']:>3}  "
            f"{entry['concurrency']:>4}  {entry['batch']:>5}  "
            f"{entry['arrivals']:>7}  {entry['consumed']:>8}  {entry['dropped']:>7}"
        )


def _cmd_diagnose(args: argparse.Namespace) -> int:
    diagnostic = load_diagnostic(args.run, args.topic)
    if args.json:
        print(json.dumps(diagnostic, ensure_ascii=False, indent=2, sort_keys=True))
        return 0
    signals = diagnostic["operator_signals"]
    summary = diagnostic["summary"]
    print(f"Topic: {diagnostic['topic']}")
    print(f"Scenario: {diagnostic['scenario']}")
    print(
        f"Events: {summary['event_count']}  Payload: "
        f"{summary['payload_bytes_total']} bytes  Capacity: {summary['capacity']}"
    )
    print(
        f"Peak backlog: {signals['peak_backlog']}  Peak lag: "
        f"{signals['peak_lag_ticks']} ticks  Drops: {signals['drop_events']}"
    )
    print(f"Decision hint: {signals['decision_hint']}")
    print()
    print("Backlog curve / consumer timeline")
    _print_curve(diagnostic, max(1, args.every))
    print()
    print("Adjustment timeline")
    _print_adjustment_table(diagnostic)
    print()
    print("Degradation drop list")
    drops = diagnostic["drop_list"]
    if not drops:
        print("  (no drops)")
    else:
        for entry in drops:
            print(
                f"  tick={entry['tick']} level={entry['level']} "
                f"count={entry['count']} trigger_waterline="
                f"{entry['trigger_waterline']} -> {entry['waterline_after']}"
            )
    print()
    reconciliation = diagnostic["highest_level_reconciliation"]
    print(
        "Highest level: "
        f"{reconciliation['highest_level']}  injected={reconciliation['original_injected']}  "
        f"dropped={reconciliation['dropped']}  "
        f"not_dropped={reconciliation['not_dropped']}"
    )
    return 0


def _add_common_run_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--name", choices=scenario_names(), default="inspection_burst")
    parser.add_argument("--scenario", help="scenario directory; overrides --name")
    parser.add_argument("--output", help="run artifact directory")
    parser.add_argument("--checkpoint", help="checkpoint JSON path")
    parser.add_argument(
        "--checkpoint-every",
        type=int,
        default=10,
        help="logical ticks between atomic checkpoint generations (0=only at end)",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="solar-aggregator",
        description="Deterministic solar aggregation backlog/degradation kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="generate local samples")
    generate_parser.add_argument("--out", default="data/scenarios")
    generate_parser.add_argument(
        "--scenario",
        action="append",
        choices=scenario_names(),
        help="scenario to generate; repeatable; default=all",
    )
    generate_parser.add_argument("--force", action="store_true")
    generate_parser.set_defaults(func=_cmd_generate)

    run_parser = subparsers.add_parser("run", help="run and independently verify")
    _add_common_run_args(run_parser)
    run_parser.add_argument(
        "--stop-at",
        type=int,
        help="stop after this logical tick and persist checkpoint",
    )
    run_parser.add_argument(
        "--fresh-checkpoint",
        action="store_true",
        help="explicitly remove an existing checkpoint before a new run",
    )
    run_parser.set_defaults(func=_cmd_run)

    resume_parser = subparsers.add_parser(
        "resume", help="resume from a checkpoint and write final artifacts"
    )
    _add_common_run_args(resume_parser)
    resume_parser.set_defaults(func=_cmd_resume)

    verify_parser = subparsers.add_parser(
        "verify", help="run the independent demand pusher without writing artifacts"
    )
    verify_parser.add_argument(
        "--name", choices=scenario_names(), default="inspection_burst"
    )
    verify_parser.add_argument("--scenario")
    verify_parser.set_defaults(func=_cmd_verify)

    checkpoint_parser = subparsers.add_parser(
        "checkpoint-info", help="inspect checkpoint metadata"
    )
    checkpoint_parser.add_argument("--checkpoint", required=True)
    checkpoint_parser.set_defaults(func=_cmd_checkpoint_info)

    diagnose_parser = subparsers.add_parser(
        "diagnose", help="show per-topic backlog/control/drop view"
    )
    diagnose_parser.add_argument("--run", required=True, help="run artifact directory")
    diagnose_parser.add_argument("--topic", required=True)
    diagnose_parser.add_argument(
        "--every", type=int, default=1, help="print every Nth curve row"
    )
    diagnose_parser.add_argument("--json", action="store_true")
    diagnose_parser.set_defaults(func=_cmd_diagnose)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        error = {
            "status": "error",
            "error": type(exc).__name__,
            "message": str(exc),
        }
        code = getattr(exc, "code", None)
        if code:
            error["code"] = code
        print(json.dumps(error, ensure_ascii=False, sort_keys=True), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

