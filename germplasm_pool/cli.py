"""Command-line interface."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .analysis import analyze_scenario
from .comparison import compare_decisions
from .config import load_scenario
from .generator import write_generated_scenario
from .incremental import run_incremental
from .reference import run_reference
from .storage import (
    explain_batch,
    explain_request,
    list_runs,
    load_run,
    persist_report,
)

DEFAULT_CONFIG = "configs/sample_scenario.json"


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _run_summary(report: dict[str, Any]) -> dict[str, Any]:
    admission = report["admission"]
    comparison = report["reference"]["comparison"]
    incremental = report.get("incremental")
    return {
        "seed": report["scenario"]["seed"],
        "pool_physical_capacity_bytes": report["scenario"]["pool"][
            "physical_capacity_bytes"
        ],
        "declared_total_bytes": report["overcommit"][
            "pool_declared_usage_bytes"
        ],
        "overcommit_ratio": report["overcommit"]["overcommit_ratio"],
        "requests": len(admission["decisions"]),
        "admitted": sum(
            1
            for decision in admission["decisions"]
            if decision["status"] == "ADMIT"
        ),
        "rejected": len(admission["rejections"]),
        "final_margin_bytes": admission["final_margin_bytes"],
        "exhaustion": admission["exhaustion"],
        "expansion_extra_bytes": admission["expansion"]["extra_bytes"],
        "expansion_all_rejected_admitted": admission["expansion"][
            "verification"
        ]["all_rejected_admitted"],
        "reference_consistent": comparison["consistent"],
        "reference_first_mismatch": comparison["first_mismatch"],
        "incremental": (
            {
                "affected_batch_seq": incremental["affected_batch_seq"],
                "reused_count": incremental["reused_count"],
                "recomputed_count": incremental["recomputed_count"],
                "consistent": incremental["consistent"],
                "mismatch_request_seqs": incremental[
                    "mismatch_request_seqs"
                ],
            }
            if incremental is not None
            else None
        ),
    }


def _load(path: str | None):
    return load_scenario(path or DEFAULT_CONFIG)


def command_run(args: argparse.Namespace) -> int:
    scenario = _load(args.config)
    report = analyze_scenario(
        scenario, include_incremental=not args.no_incremental
    )
    output = _run_summary(report) if args.summary else report
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        with Path(args.out).open("w", encoding="utf-8") as handle:
            json.dump(output, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    _print_json(output)
    if args.strict and not report["reference"]["comparison"]["consistent"]:
        return 2
    return 0


def command_generate(args: argparse.Namespace) -> int:
    scenario = write_generated_scenario(args.out, args.seed)
    simulation = analyze_scenario(scenario, include_incremental=False)
    exact = next(
        (
            decision
            for decision in simulation["admission"]["decisions"]
            if decision["margin_after"] == 0
            and decision["status"] == "ADMIT"
        ),
        None,
    )
    _print_json(
        {
            "path": str(Path(args.out)),
            "seed": args.seed,
            "volumes": len(scenario.volumes),
            "retention_events": len(scenario.retention_events),
            "write_requests": len(scenario.write_requests),
            "incremental_snapshot": scenario.incremental_snapshot is not None,
            "exact_boundary_request_seq": (
                exact["request_seq"] if exact is not None else None
            ),
            "rejections": len(simulation["admission"]["rejections"]),
            "reference_consistent": simulation["reference"]["comparison"][
                "consistent"
            ],
        }
    )
    return 0


def command_reference(args: argparse.Namespace) -> int:
    scenario = _load(args.config)
    main = analyze_scenario(scenario, include_incremental=False)
    reference = run_reference(scenario)
    comparison = compare_decisions(
        main["admission"]["decisions"], reference
    )
    _print_json(
        {
            "reference_controller": (
                "independent from-scratch recomputation per request"
            ),
            "decisions": reference,
            "comparison": comparison,
        }
    )
    if args.strict and not comparison["consistent"]:
        return 2
    return 0


def command_incremental(args: argparse.Namespace) -> int:
    scenario = _load(args.config)
    result = run_incremental(scenario)
    _print_json(result)
    if args.strict and not result["consistent"]:
        return 2
    return 0


def command_persist(args: argparse.Namespace) -> int:
    scenario = _load(args.config)
    report = analyze_scenario(scenario)
    run_id = persist_report(args.db, report, run_id=args.run_id)
    _print_json(
        {
            "db": str(Path(args.db)),
            "run_id": run_id,
            "summary": _run_summary(report),
        }
    )
    return 0


def command_recall(args: argparse.Namespace) -> int:
    if args.batch is not None:
        _print_json(explain_batch(args.db, args.run_id, args.batch))
    elif args.request_seq is not None:
        _print_json(
            explain_request(args.db, args.run_id, args.request_seq)
        )
    else:
        _print_json(load_run(args.db, args.run_id))
    return 0


def command_list_runs(args: argparse.Namespace) -> int:
    _print_json(list_runs(args.db))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m germplasm_pool",
        description=(
            "Thin-pool retention/admission accounting for germplasm storage"
        ),
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser(
        "run", help="full analysis: accounting, admission, reference compare"
    )
    run_parser.add_argument("--config", default=DEFAULT_CONFIG)
    run_parser.add_argument("--out", help="write JSON output to this file")
    run_parser.add_argument(
        "--summary", action="store_true", help="print concise summary only"
    )
    run_parser.add_argument(
        "--no-incremental", action="store_true", help="skip incremental audit"
    )
    run_parser.add_argument("--strict", action="store_true")
    run_parser.set_defaults(func=command_run)

    generate_parser = subparsers.add_parser(
        "generate", help="write a reproducible fixed-seed scenario"
    )
    generate_parser.add_argument("--seed", type=int, default=20261208)
    generate_parser.add_argument(
        "--out", default="configs/generated_scenario.json"
    )
    generate_parser.set_defaults(func=command_generate)

    reference_parser = subparsers.add_parser(
        "reference", help="run the independent reference controller"
    )
    reference_parser.add_argument("--config", default=DEFAULT_CONFIG)
    reference_parser.add_argument("--strict", action="store_true")
    reference_parser.set_defaults(func=command_reference)

    incremental_parser = subparsers.add_parser(
        "incremental", help="audit the new-snapshot partial recomputation"
    )
    incremental_parser.add_argument("--config", default=DEFAULT_CONFIG)
    incremental_parser.add_argument("--strict", action="store_true")
    incremental_parser.set_defaults(func=command_incremental)

    persist_parser = subparsers.add_parser(
        "persist", help="run analysis and persist ledgers to SQLite"
    )
    persist_parser.add_argument("--config", default=DEFAULT_CONFIG)
    persist_parser.add_argument("--db", default="data/ledger.sqlite3")
    persist_parser.add_argument("--run-id")
    persist_parser.set_defaults(func=command_persist)

    recall_parser = subparsers.add_parser(
        "recall", help="read back a persisted run"
    )
    recall_parser.add_argument("--db", default="data/ledger.sqlite3")
    recall_parser.add_argument("--run-id", required=True)
    selection = recall_parser.add_mutually_exclusive_group()
    selection.add_argument(
        "--batch", help="batch label (B1) or batch sequence number"
    )
    selection.add_argument("--request-seq", type=int)
    recall_parser.set_defaults(func=command_recall)

    list_parser = subparsers.add_parser(
        "list-runs", help="list persisted run identifiers"
    )
    list_parser.add_argument("--db", default="data/ledger.sqlite3")
    list_parser.set_defaults(func=command_list_runs)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (KeyError, ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
