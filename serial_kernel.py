#!/usr/bin/env python3
"""CLI entry point for the approval serializability verification kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from mvv_kernel.audit import AuditStore, canonical_json
from mvv_kernel.comparison import compare_manual_cases, compare_with_reference
from mvv_kernel.generator import generate_sample, load_seed_parameters
from mvv_kernel.kernel import evaluate_sample, evaluate_schedule
from mvv_kernel.parser import parse_operations


def _print_json(value: Any, output: str | None = None) -> None:
    text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)
    if output:
        Path(output).parent.mkdir(parents=True, exist_ok=True)
        Path(output).write_text(text + "\n", encoding="utf-8")
    print(text)


def _cycle_summary(result: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        {
            "cycle_id": cycle["cycle_id"],
            "transaction_sequence": cycle["transaction_sequence"],
            "dependency_types": cycle["dependency_types"],
            "objects": cycle["objects"],
            "evidence": [
                {
                    "from_tx": edge["from_tx"],
                    "to_tx": edge["to_tx"],
                    "type": edge["dependency_type"],
                    "object_key": edge["object_key"],
                    "from_op_index": edge["from_op_index"],
                    "to_op_index": edge["to_op_index"],
                    "direct": edge["direct"],
                }
                for edge in cycle["edges"]
            ],
        }
        for cycle in result["detected_cycles"]
    ]


def _summary(result: dict[str, Any], persistence: dict[str, Any] | None = None) -> dict[str, Any]:
    adjudication = result["adjudication"]
    summary = {
        "schedule_id": result["schedule_id"],
        "seed": result.get("seed"),
        "scenario": result.get("scenario"),
        "application_ids": result["application_ids"],
        "cycle_count": result.get("cycle_count", len(result["detected_cycles"])),
        "dependency_summary": result["dependency_summary"],
        "matrix_statistics": result["matrix_statistics"]["statistics"],
        "cycles": _cycle_summary(result),
        "rounds": [
            {
                "round_no": round_data["round_no"],
                "cycle_paths": round_data["cycle_paths"],
                "rollback_transactions": [
                    {
                        "tx_id": record["tx_id"],
                        "timestamp": record["timestamp"],
                        "role": record["role"],
                        "role_level": record["role_level"],
                        "trigger_cycle_ids": record["trigger_cycle_ids"],
                    }
                    for record in round_data["rollback_transactions"]
                ],
            }
            for round_data in adjudication["rounds"]
        ],
        "rolled_back_transactions": [
            record["tx_id"] for record in adjudication["rolled_back_transactions"]
        ],
        "final_active_tx_ids": adjudication["final_active_tx_ids"],
        "final_cycle_count": adjudication["final_cycle_count"],
        "final_serializable": adjudication["final_serializable"],
        "conclusion": adjudication["conclusion"],
        "reference_comparison": {
            "all_match": result["reference_comparison"]["all_match"],
            "main_weak_components": result["reference_comparison"]["main_weak_components"],
            "reference_weak_components": result["reference_comparison"]["reference_weak_components"],
            "differences": result["reference_comparison"]["differences"],
        },
    }
    if persistence is not None:
        summary["persistence"] = persistence
    return summary


def _verify_once(
    seed: int,
    scenario: str | None,
    db_path: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    result = evaluate_sample(seed, scenario)
    report = canonical_json({key: value for key, value in result.items() if key not in {
        "truth_check",
        "manual_reference_comparison",
        "all_checks_passed",
        "sample",
    }})
    with AuditStore(db_path) as store:
        first = store.save_report(report)
        second = store.save_report(report)
        counts = store.table_counts()
    persistence = {
        "first_save": first,
        "rerun_save": second,
        "rerun_identical": (
            first["status"] in {"inserted", "unchanged"}
            and second["status"] == "unchanged"
            and not first["field_differences"]
            and not second["field_differences"]
        ),
        "table_counts": counts,
    }
    return result, persistence


def command_sample(args: argparse.Namespace) -> int:
    sample = generate_sample(args.seed, args.scenario)
    _print_json(
        {
            "seed": args.seed,
            "scenario": sample.schedule.scenario,
            "schedule_id": sample.schedule.schedule_id,
            "truth": dict(sample.truth),
            "transactions": [
                tx.to_normalized_dict()
                for tx in sorted(
                    sample.schedule.transactions,
                    key=lambda tx: (tx.timestamp, tx.tx_id),
                )
            ],
            "operation_order": [
                operation.to_dict() for operation in sample.schedule.operation_order
            ],
        },
        args.json_out,
    )
    return 0


def command_run(args: argparse.Namespace) -> int:
    result = evaluate_sample(args.seed, args.scenario)
    report = canonical_json({key: value for key, value in result.items() if key not in {
        "truth_check",
        "manual_reference_comparison",
        "all_checks_passed",
        "sample",
    }})
    with AuditStore(args.db) as store:
        persistence = store.save_report(report)
    payload = _summary(result, persistence)
    if args.full:
        payload["truth_check"] = result["truth_check"]
        payload["report"] = report
    else:
        payload["truth_check"] = {
            key: result["truth_check"][key]
            for key in (
                "cycle_match",
                "rollback_match",
                "rounds_match",
                "final_serializable_match",
                "all_match",
            )
        }
    _print_json(payload, args.json_out)
    return 0 if persistence["status"] != "mismatch" else 2


def command_verify(args: argparse.Namespace) -> int:
    result, persistence = _verify_once(args.seed, args.scenario, args.db)
    truth = result["truth_check"]
    manual = result["manual_reference_comparison"]
    passed = (
        truth["all_match"]
        and truth["final_serializable_match"]
        and result["reference_comparison"]["all_match"]
        and manual["all_match"]
        and persistence["rerun_identical"]
    )
    payload = {
        **_summary(result, persistence),
        "truth_check": truth,
        "manual_reference_comparison": manual,
        "all_checks_passed": passed,
    }
    if args.full:
        payload["report"] = result
    _print_json(payload, args.json_out)
    return 0 if passed else 1


def command_demo(args: argparse.Namespace) -> int:
    params = load_seed_parameters()
    seed_map = params["seed_samples"]
    cases: list[dict[str, Any]] = []
    for seed_text, scenario in sorted(seed_map.items(), key=lambda item: int(item[0])):
        result, persistence = _verify_once(int(seed_text), scenario, args.db)
        truth = result["truth_check"]
        passed = (
            truth["all_match"]
            and truth["final_serializable_match"]
            and result["reference_comparison"]["all_match"]
            and result["manual_reference_comparison"]["all_match"]
            and persistence["rerun_identical"]
        )
        cases.append(
            {
                "seed": int(seed_text),
                "scenario": scenario,
                "schedule_id": result["schedule_id"],
                "cycle_count": result["cycle_count"],
                "cycles": _cycle_summary(result),
                "rolled_back_transactions": [
                    record["tx_id"]
                    for record in result["adjudication"]["rolled_back_transactions"]
                ],
                "all_checks_passed": passed,
                "persistence": persistence,
            }
        )
    payload = {
        "cases": cases,
        "manual_reference_comparison": compare_manual_cases(),
        "all_checks_passed": all(case["all_checks_passed"] for case in cases),
    }
    _print_json(payload, args.json_out)
    return 0 if payload["all_checks_passed"] else 1


def command_query(args: argparse.Namespace) -> int:
    with AuditStore(args.db) as store:
        matches = store.query_by_application(args.application)
    _print_json({"application_id": args.application, "matches": matches}, args.json_out)
    return 0 if matches else 1


def command_parse(args: argparse.Namespace) -> int:
    text = Path(args.input).read_text(encoding="utf-8")
    schedule = parse_operations(text)
    result = {
        **evaluate_schedule(schedule),
        "reference_comparison": compare_with_reference(schedule),
    }
    with AuditStore(args.db) as store:
        persistence = store.save_report(result)
    payload = _summary({**result, "seed": None, "scenario": "imported"}, persistence)
    if args.full:
        payload["report"] = result
    _print_json(payload, args.json_out)
    return 0 if persistence["status"] != "mismatch" else 2


def build_parser() -> argparse.ArgumentParser:
    params = load_seed_parameters()
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    def common(subparser: argparse.ArgumentParser, *, db: bool = True) -> None:
        subparser.add_argument("--seed", type=int, default=params["default_seed"])
        subparser.add_argument("--scenario", choices=params["supported_scenarios"])
        subparser.add_argument("--json-out")
        if db:
            subparser.add_argument("--db", default="audit.db")

    sample_parser = subparsers.add_parser("sample", help="print one deterministic sample")
    common(sample_parser, db=False)
    sample_parser.set_defaults(func=command_sample)

    run_parser = subparsers.add_parser("run", help="evaluate and persist one sample")
    common(run_parser)
    run_parser.add_argument("--full", action="store_true")
    run_parser.set_defaults(func=command_run)

    verify_parser = subparsers.add_parser("verify", help="run truth, reference, and rerun checks")
    common(verify_parser)
    verify_parser.add_argument("--full", action="store_true")
    verify_parser.set_defaults(func=command_verify)

    demo_parser = subparsers.add_parser("demo", help="verify every fixed-seed sample")
    demo_parser.add_argument("--db", default="audit.db")
    demo_parser.add_argument("--json-out")
    demo_parser.set_defaults(func=command_demo)

    query_parser = subparsers.add_parser("query", help="look up evidence by application id")
    query_parser.add_argument("--application", required=True)
    query_parser.add_argument("--db", default="audit.db")
    query_parser.add_argument("--json-out")
    query_parser.set_defaults(func=command_query)

    parse_parser = subparsers.add_parser("parse", help="parse an external schedule and persist it")
    parse_parser.add_argument("--input", required=True)
    parse_parser.add_argument("--db", default="audit.db")
    parse_parser.add_argument("--json-out")
    parse_parser.add_argument("--full", action="store_true")
    parse_parser.set_defaults(func=command_parse)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
