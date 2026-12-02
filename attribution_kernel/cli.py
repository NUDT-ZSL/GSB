"""Command-line entry point for the offline attribution kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .common import load_jsonl, write_json
from .diagnostics import format_edge_text, format_request_text, load_canonical_result, query_edge, query_request
from .generator import (
    DEFAULT_REQUEST_COUNT,
    DEFAULT_SEED,
    DEFAULT_TEACHER_COUNT,
    generate_dataset,
)
from .pipeline import load_dataset, perform_recovery, run_pipeline, write_version_conflict
from .report import write_report
from .snapshot import SnapshotVersionConflictError
from .topology import load_topology


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _cmd_generate(args: argparse.Namespace) -> int:
    paths = generate_dataset(
        args.output_dir,
        seed=args.seed,
        request_count=args.requests,
        teacher_count=args.teachers,
    )
    print(f"Generated deterministic dataset (seed={args.seed}) in {Path(args.output_dir).resolve()}")
    for key in ("policy", "topology", "requests", "events", "health", "interruptions", "manifest"):
        print(f"  - {key}: {paths[key]}")
    return 0


def _cmd_validate_topology(args: argparse.Namespace) -> int:
    topology = load_topology(args.topology)
    report = {
        "topology_path": str(Path(args.topology).resolve()),
        "topology_version": topology.topology_version,
        "file_sha256": topology.file_sha256,
        "valid_node_count": len(topology.nodes),
        "valid_edge_count": len(topology.edges),
        "required_roles_present": topology.required_roles_present,
        "rejection_count": len(topology.rejections),
        "rejections": [item.to_dict() for item in topology.rejections],
    }
    if args.format == "json":
        _print_json(report)
    else:
        print(f"Topology: {args.topology}")
        print(
            f"valid nodes={report['valid_node_count']}, edges={report['valid_edge_count']}, "
            f"rejections={report['rejection_count']}"
        )
        print(f"required roles: {report['required_roles_present']}")
        for rejection in report["rejections"]:
            print(
                f"  REJECT {rejection['record_type']} {rejection['record_id']} "
                f"[{rejection['reason_code']}] {rejection['message']}"
            )
    if not all(topology.required_roles_present.values()):
        print("ERROR: topology is missing one or more required roles", file=sys.stderr)
        return 1
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    context = run_pipeline(args.data_dir, args.output_dir)
    report_path = write_report(args.output_dir, context)
    result = context["result"]
    recovery = context["recovery"]
    print(f"Analysis complete: {Path(args.output_dir).resolve() / 'analysis_result.json'}")
    print(f"Report: {report_path}")
    print(
        f"Requests={result['summary']['request_count']} "
        f"status={result['summary']['status_counts']} "
        f"attribution={result['summary']['attribution_counts']}"
    )
    print(
        f"Recovery comparison matched={recovery['comparison']['matched']} "
        f"differences={recovery['comparison']['difference_count']}"
    )
    return 0 if recovery["comparison"]["matched"] else 3


def _cmd_recover(args: argparse.Namespace) -> int:
    data = load_dataset(args.data_dir)
    try:
        recovery = perform_recovery(
            data,
            args.output_dir,
            args.snapshot,
            append_history_records=True,
        )
    except SnapshotVersionConflictError as exc:
        conflict_path = write_version_conflict(args.output_dir, exc)
        print(f"VERSION CONFLICT: {exc}", file=sys.stderr)
        print(f"Conflict report: {conflict_path}", file=sys.stderr)
        return 2
    result = load_canonical_result(args.output_dir)
    context = {"result": result, "recovery": recovery, "data": data}
    report_path = write_report(args.output_dir, context)
    print(f"Local rebuild complete: {Path(args.output_dir).resolve() / 'recovery_result.json'}")
    print(f"Report refreshed: {report_path}")
    print(
        f"Comparison matched={recovery['comparison']['matched']}, "
        f"differences={recovery['comparison']['difference_count']}"
    )
    return 0 if recovery["comparison"]["matched"] else 3


def _cmd_query(args: argparse.Namespace) -> int:
    if bool(args.request_id) == bool(args.edge_id):
        print("query requires exactly one of --request-id or --edge-id", file=sys.stderr)
        return 2
    result = load_canonical_result(args.output_dir)
    if args.request_id:
        try:
            view = query_request(result, args.request_id)
        except KeyError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if args.format == "json":
            _print_json(view)
        else:
            print(format_request_text(view))
        return 0
    view = query_edge(result, args.edge_id)
    if args.format == "json":
        _print_json(view)
    else:
        print(format_edge_text(view))
    return 0


def _cmd_history(args: argparse.Namespace) -> int:
    history_path = Path(args.output_dir) / "attribution_history.jsonl"
    rows = load_jsonl(history_path)
    if args.request_id:
        rows = [row for row in rows if row.get("request_id") == args.request_id]
    if args.limit is not None and args.limit >= 0:
        rows = rows[-args.limit :] if args.limit else []
    if args.format == "json":
        _print_json(rows)
        return 0
    if not rows:
        print("No attribution history records found.")
        return 0
    for row in rows:
        print(
            f"{row.get('recorded_at_utc')} [{row.get('mode')}] {row.get('request_id')} "
            f"status={row.get('attribution_status')} primary={row.get('primary_edge_id')} "
            f"direction={row.get('primary_direction')} score={row.get('score')}"
        )
    return 0


def _cmd_acceptance(args: argparse.Namespace) -> int:
    from .acceptance import run_acceptance

    report = run_acceptance(args.output_dir, verbose=not args.quiet)
    if report.get("ok"):
        print(f"Acceptance checks passed: {report.get('report_path')}")
        return 0
    print("Acceptance checks failed:", file=sys.stderr)
    for failure in report.get("failures", []):
        print(f"  FAIL {failure}", file=sys.stderr)
    if report.get("report_path"):
        print(f"Report: {report['report_path']}", file=sys.stderr)
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="attribution-kernel",
        description="Offline deterministic attribution kernel for reading upload chains",
    )
    parser.add_argument("--version", action="version", version=f"attribution-kernel {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="generate deterministic sample data")
    generate.add_argument("--output-dir", default="data")
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate.add_argument("--requests", type=int, default=DEFAULT_REQUEST_COUNT)
    generate.add_argument("--teachers", type=int, default=DEFAULT_TEACHER_COUNT)
    generate.set_defaults(func=_cmd_generate)

    validate = subparsers.add_parser("validate-topology", help="validate topology file and rejections")
    validate.add_argument("--topology", required=True)
    validate.add_argument("--format", choices=["text", "json"], default="text")
    validate.set_defaults(func=_cmd_validate_topology)

    run = subparsers.add_parser("run", help="run full analysis, snapshot, recovery audit, and report")
    run.add_argument("--data-dir", default="data")
    run.add_argument("--output-dir", default="output")
    run.set_defaults(func=_cmd_run)

    recover = subparsers.add_parser("recover", help="rebuild interrupted requests from snapshot")
    recover.add_argument("--data-dir", default="data")
    recover.add_argument("--output-dir", default="output")
    recover.add_argument("--snapshot", default=None)
    recover.set_defaults(func=_cmd_recover)

    query = subparsers.add_parser("query", help="query canonical diagnostics by request or edge")
    query.add_argument("--output-dir", default="output")
    query.add_argument("--request-id", default=None)
    query.add_argument("--edge-id", default=None)
    query.add_argument("--format", choices=["text", "json"], default="text")
    query.set_defaults(func=_cmd_query)

    history = subparsers.add_parser("history", help="inspect append-only attribution history")
    history.add_argument("--output-dir", default="output")
    history.add_argument("--request-id", default=None)
    history.add_argument("--limit", type=int, default=None)
    history.add_argument("--format", choices=["text", "json"], default="text")
    history.set_defaults(func=_cmd_history)

    acceptance = subparsers.add_parser("acceptance", help="run built-in truth and rebuild acceptance checks")
    acceptance.add_argument("--output-dir", default="output/acceptance")
    acceptance.add_argument("--quiet", action="store_true")
    acceptance.set_defaults(func=_cmd_acceptance)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError, KeyError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
