"""Command-line entry point for the oral archive adjudication kernel."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .discovery import resolve_paths
from .engine import query_terminal_view, run_pipeline
from .generator import PRESETS, generate_dataset
from .verifier import verify_run


def _command_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(
        args.out,
        sessions=args.sessions,
        events=args.events,
        seed=args.seed,
        preset=args.preset,
    )
    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _command_run(args: argparse.Namespace) -> int:
    paths = resolve_paths(
        args.input_dir,
        args.sessions,
        args.shards,
        args.requests,
        args.config,
        args.existing,
    )
    result = run_pipeline(paths, args.output_dir)
    metrics = result["metrics"]
    summary = {
        "output_dir": args.output_dir,
        "sessions": metrics["sessions"],
        "shard_events": metrics["shard_events"],
        "elapsed_seconds": metrics["elapsed_seconds"],
        "peak_rss_mib": metrics["peak_rss_mib"],
        "counts": result["manifest"]["counts"],
        "files": {
            "decision_ledger": str(Path(args.output_dir) / "decision_ledger.jsonl"),
            "composition_shards": str(Path(args.output_dir) / "composition_shards.jsonl"),
            "reclaimed_shards": str(Path(args.output_dir) / "reclaimed_shards.jsonl"),
            "dispositions": str(Path(args.output_dir) / "dispositions.jsonl"),
            "accounting": str(Path(args.output_dir) / "accounting_by_shard.jsonl"),
            "attribution": str(Path(args.output_dir) / "attribution_summary.json"),
            "terminal_views": str(Path(args.output_dir) / "terminal_views.json"),
        },
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    if args.verify:
        report = verify_run(args.output_dir)
        print(json.dumps({
            "verification_ok": report["ok"],
            "check_count": report["check_count"],
            "failed_count": report["failed_count"],
            "report": str(Path(args.output_dir) / "verification_report.json"),
        }, ensure_ascii=False, indent=2))
        return 0 if report["ok"] else 2
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    report = verify_run(args.output_dir)
    print(json.dumps({
        "verification_ok": report["ok"],
        "check_count": report["check_count"],
        "failed_count": report["failed_count"],
        "failed_checks": report["failed_checks"],
        "report": str(Path(args.output_dir) / "verification_report.json"),
    }, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 2


def _command_query(args: argparse.Namespace) -> int:
    result = query_terminal_view(
        args.output_dir,
        args.terminal,
        args.start,
        args.end,
        time_field=args.time_field,
    )
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True)
    if args.output:
        output_path = Path(args.output)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oral-archive",
        description="Adjudicate fragmented oral-history uploads, reclaim expired sessions and produce audit ledgers.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate a deterministic local workload")
    generate.add_argument("--out", required=True, help="Dataset output directory")
    generate.add_argument("--preset", choices=sorted(PRESETS), default=None)
    generate.add_argument("--sessions", type=int, default=None)
    generate.add_argument("--events", type=int, default=None)
    generate.add_argument("--seed", type=int, default=None)
    generate.set_defaults(func=_command_generate)

    run = subparsers.add_parser("run", help="Read inputs and write all adjudication outputs")
    run.add_argument("--input-dir", help="Directory containing role-discoverable input files")
    run.add_argument("--sessions", help="Session catalog JSON/JSONL/CSV path")
    run.add_argument("--shards", help="Shard write event JSON/JSONL/CSV path")
    run.add_argument("--requests", help="Merge/abort request sequence path")
    run.add_argument("--config", help="Expiry configuration JSON path")
    run.add_argument("--existing", help="Existing finished object summary path")
    run.add_argument("--output-dir", required=True, help="Directory for ledgers and reports")
    run.add_argument("--verify", action="store_true", help="Run independent verification after processing")
    run.set_defaults(func=_command_run)

    verify = subparsers.add_parser("verify", help="Verify an existing output directory")
    verify.add_argument("--output-dir", required=True)
    verify.set_defaults(func=_command_verify)

    query = subparsers.add_parser("query", help="Query one terminal and logical-time interval")
    query.add_argument("--output-dir", required=True)
    query.add_argument("--terminal", required=True)
    query.add_argument("--start", help="Inclusive start time (ISO-8601 or epoch seconds/ms/ticks)")
    query.add_argument("--end", help="Inclusive end time (ISO-8601 or epoch seconds/ms/ticks)")
    query.add_argument("--time-field", choices=("created_at", "last_arrival", "decision_time"), default="created_at")
    query.add_argument("--output", help="Optional JSON file for the view result")
    query.set_defaults(func=_command_query)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
