"""Command-line interface for generation, analysis, audit, and service."""

import argparse
import json
import sys

from .engine import run_analysis
from .generator import (
    SampleValidationError,
    dumps,
    generate_baseline,
    generate_dataset,
    load_dataset,
    pretty,
    validate_dataset,
)
from .reference_risk import verify_report
from .server import serve
from .store import audit_query, persist_report


def _add_sample_arguments(parser):
    parser.add_argument("--seed", type=int, default=20261204, help="fixed random seed")
    parser.add_argument("--device-count", type=int, default=6, help="number of ride devices")
    parser.add_argument("--chain-depth", type=int, default=5, help="number of link nodes")
    parser.add_argument("--event-horizon", type=int, default=120, help="last logical tick")
    parser.add_argument("--detection-interval", type=int, default=20, help="detection slot interval")
    parser.add_argument("--stale-multiplier", type=float, default=2.0, help="state-report gap threshold multiplier")
    parser.add_argument("--duplicate-window", type=int, default=3, help="duplicate state window")
    parser.add_argument("--change-time", type=int, default=60, help="logical change injection time")
    parser.add_argument("--replay-jitter", type=int, default=3, help="rollback detection replay drift")


def _sample_kwargs(args):
    return {
        "seed": args.seed,
        "device_count": args.device_count,
        "chain_depth": args.chain_depth,
        "event_horizon": args.event_horizon,
        "detection_interval": args.detection_interval,
        "stale_multiplier": args.stale_multiplier,
        "duplicate_window": args.duplicate_window,
        "change_time": args.change_time,
        "replay_jitter": args.replay_jitter,
    }


def _write_json(path, value):
    if not path or path == "-":
        print(pretty(value), flush=True)
        return True
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(pretty(value))
        handle.write("\n")
    return False


def _print_error(summary):
    print(
        pretty(
            {
                "ok": False,
                "error": summary,
            }
        ),
        flush=True,
    )


def cmd_generate(args):
    kwargs = _sample_kwargs(args)
    changed = generate_dataset(apply_change=True, **kwargs)
    if args.with_baseline:
        baseline = generate_baseline(**kwargs)
        payload = {
            "ok": True,
            "changed": changed,
            "baseline": baseline,
            "independence": "baseline regenerated with apply_change=False",
        }
    else:
        payload = {
            "ok": True,
            "dataset": changed,
        }
    _write_json(args.output, payload)
    if args.output != "-":
        print(
            dumps(
                {
                    "status": "OK",
                    "command": "generate",
                    "run_kind": changed["meta"]["run_kind"],
                    "state_event_count": len(changed["state_events"]),
                    "detection_event_count": len(changed["detection_events"]),
                    "output": args.output,
                }
            ),
            file=sys.stderr,
            flush=True,
        )
    return 0


def cmd_analyze(args):
    report = run_analysis(** _sample_kwargs(args))
    counts = persist_report(args.db, report)
    report["audit"] = {
        "db_path": args.db,
        "table_counts": counts,
        "lookup_examples": {
            "by_plan_id": args.db,
            "by_check_id": report["affected"]["checks"][0]["check_id"],
        },
    }
    printed = _write_json(args.output, report)
    if not printed:
        print(pretty(report), flush=True)
    if args.output != "-":
        print(
            dumps(
                {
                    "status": "OK",
                    "command": "analyze",
                    "plan_id": report["sample"]["plan_id"],
                    "approval": report["risk"]["approval"]["decision"],
                    "diff_status": report["diff_check"]["verification_status"],
                    "db": args.db,
                    "output": args.output,
                    "table_counts": counts,
                }
            ),
            file=sys.stderr,
            flush=True,
        )
    return 0


def cmd_validate(args):
    try:
        dataset = load_dataset(args.input)
        summary = validate_dataset(dataset)
        _write_json(
            args.output,
            {
                "ok": summary["ok"],
                "validation": summary,
            },
        )
        return 0
    except SampleValidationError as error:
        _print_error(error.summary)
        return 3


def cmd_audit(args):
    result = audit_query(args.db, plan_id=args.plan_id, check_id=args.check_id)
    _write_json(args.output, result)
    return 0 if result.get("ok") else 3


def cmd_serve(args):
    serve(args.db, port=args.port, host=args.host)
    return 0


def cmd_selftest(args):
    kwargs = _sample_kwargs(args)
    report_one = run_analysis(**kwargs)
    report_two = run_analysis(**kwargs)
    deterministic = dumps(report_one) == dumps(report_two)
    baseline_one = generate_baseline(**kwargs)
    baseline_two = generate_baseline(**kwargs)
    baseline_deterministic = dumps(baseline_one) == dumps(baseline_two)
    reference = verify_report(report_one)
    default_scenario = args.device_count == 6 and args.chain_depth == 5
    if default_scenario:
        affected_ok = (
            report_one["affected"]["direct_device_ids"] == ["D2", "D4"]
            and report_one["affected"]["indirect_device_ids"] == ["D3", "D5", "D6"]
        )
    else:
        affected_ok = all(
            item["impact_type"] in ("DIRECT", "INDIRECT") and item["path"]
            for item in report_one["affected"]["checks"]
        )
    conflict_expected = len(report_one["sample"]["change_plan"]["link_nodes"]) >= 2
    rollback_ok = (
        report_one["rollback"]["feasible"]
        and (not conflict_expected or len(report_one["rollback"]["conflicts"]) >= 1)
        and report_one["diff_check"]["intolerable_count"] == 0
    )
    counts = persist_report(args.db, report_one)
    check_id = report_one["diff_check"]["first_difference_check_id"]
    if check_id is None and report_one["affected"]["checks"]:
        check_id = report_one["affected"]["checks"][0]["check_id"]
    lookup = audit_query(args.db, plan_id=report_one["sample"]["plan_id"], check_id=check_id)
    audit_ok = lookup.get("ok") and lookup.get("record_count") == 1
    summary = {
        "ok": bool(
            deterministic
            and baseline_deterministic
            and reference["ok"]
            and affected_ok
            and rollback_ok
            and audit_ok
        ),
        "checks": {
            "deterministic_analysis": deterministic,
            "independent_baseline_deterministic": baseline_deterministic,
            "affected_devices": affected_ok,
            "rollback_and_diff": rollback_ok,
            "reference_risk_match": reference["ok"],
            "sqlite_audit_lookup": audit_ok,
        },
        "plan_id": report_one["sample"]["plan_id"],
        "affected": {
            "direct_devices": report_one["affected"]["direct_device_ids"],
            "indirect_devices": report_one["affected"]["indirect_device_ids"],
            "checks": [
                {
                    "check_id": item["check_id"],
                    "impact_type": item["impact_type"],
                    "path": item["path"],
                }
                for item in report_one["affected"]["checks"]
            ],
        },
        "risk": [
            {
                "check_id": item["check_id"],
                "risk_grade": item["risk_grade"],
                "risk_score": item["risk_score"],
            }
            for item in report_one["risk"]["items"]
        ],
        "approval": report_one["risk"]["approval"],
        "rollback": {
            "original_sequence": report_one["rollback"]["original_sequence"],
            "adjusted_sequence": report_one["rollback"]["adjusted_sequence"],
            "conflicts": report_one["rollback"]["conflicts"],
            "step_expected_states": [
                {
                    "step_id": item["step_id"],
                    "status": item["expected_state"]["status"],
                    "remaining_anomaly_checks": item["expected_state"]["remaining_anomaly_checks"],
                }
                for item in report_one["rollback"]["steps"]
            ],
        },
        "diff": {
            "verification_status": report_one["diff_check"]["verification_status"],
            "difference_count": report_one["diff_check"]["difference_count"],
            "tolerable_count": report_one["diff_check"]["tolerable_count"],
            "intolerable_count": report_one["diff_check"]["intolerable_count"],
            "first_difference": report_one["diff_check"]["first_difference"],
        },
        "reference": reference,
        "audit": {
            "db": args.db,
            "table_counts": counts,
            "lookup_check_id": check_id,
            "lookup_record_count": lookup.get("record_count"),
        },
    }
    _write_json(args.output, summary)
    return 0 if summary["ok"] else 3


def build_parser():
    parser = argparse.ArgumentParser(
        description="Ride-device telemetry link change-risk diagnostics."
    )
    subparsers = parser.add_subparsers(dest="command")

    generate = subparsers.add_parser("generate", help="generate deterministic sample JSON")
    _add_sample_arguments(generate)
    generate.add_argument("--with-baseline", action="store_true", help="include independently regenerated baseline")
    generate.add_argument("--output", default="-", help="output JSON path, or - for stdout")
    generate.set_defaults(func=cmd_generate)

    analyze = subparsers.add_parser("analyze", help="run full analysis and persist SQLite audit tables")
    _add_sample_arguments(analyze)
    analyze.add_argument("--db", default="artifacts/audit.db", help="SQLite audit database")
    analyze.add_argument("--output", default="artifacts/analysis.json", help="analysis report JSON path, or -")
    analyze.set_defaults(func=cmd_analyze)

    validate = subparsers.add_parser("validate", help="validate a sample JSON file")
    validate.add_argument("--input", required=True, help="sample JSON file")
    validate.add_argument("--output", default="-", help="summary output path, or -")
    validate.set_defaults(func=cmd_validate)

    audit = subparsers.add_parser("audit", help="query persisted audit records")
    audit.add_argument("--db", default="artifacts/audit.db", help="SQLite audit database")
    audit.add_argument("--plan-id", default=None, help="filter by change plan id")
    audit.add_argument("--check-id", default=None, help="filter by check item id")
    audit.add_argument("--output", default="-", help="query output path, or -")
    audit.set_defaults(func=cmd_audit)

    serve_parser = subparsers.add_parser("serve", help="start loopback JSON-line diagnostic service")
    serve_parser.add_argument("--db", default="artifacts/audit.db", help="SQLite audit database")
    serve_parser.add_argument("--host", default="127.0.0.1", help="must be 127.0.0.1")
    serve_parser.add_argument("--port", type=int, default=8765, help="loopback TCP port")
    serve_parser.set_defaults(func=cmd_serve)

    selftest = subparsers.add_parser("selftest", help="determinism, affected-set, risk-reference, rollback, and audit checks")
    _add_sample_arguments(selftest)
    selftest.add_argument("--db", default="artifacts/selftest.db", help="selftest SQLite database")
    selftest.add_argument("--output", default="-", help="selftest output path, or -")
    selftest.set_defaults(func=cmd_selftest)
    return parser


def main(argv=None):
    if argv is None:
        argv = sys.argv[1:]
    if not argv:
        argv = ["analyze"]
    elif argv[0].startswith("-") and argv[0] not in ("-h", "--help"):
        argv = ["analyze"] + list(argv)
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 2
    try:
        return args.func(args)
    except SampleValidationError as error:
        _print_error(error.summary)
        return 3
    except ValueError as error:
        _print_error(
            {
                "error_code": "E_ARGUMENT_INVALID",
                "issue_count": 1,
                "issues": [
                    {
                        "code": "E_ARGUMENT_INVALID",
                        "category": "arguments",
                        "message": str(error),
                    }
                ],
            }
        )
        return 3
    except OSError as error:
        _print_error(
            {
                "error_code": "E_IO",
                "issue_count": 1,
                "issues": [
                    {
                        "code": "E_IO",
                        "category": "io",
                        "message": str(error),
                    }
                ],
            }
        )
        return 3

