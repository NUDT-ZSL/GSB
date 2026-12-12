from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Sequence

from .generator import PRESETS, generate_dataset
from .common import discover_inputs
from .pipeline import run_pipeline
from .verifier import verify_output


def _command_generate(args: argparse.Namespace) -> int:
    manifest = generate_dataset(args.out, preset=args.preset, seed=args.seed)
    print(json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _command_run(args: argparse.Namespace) -> int:
    input_dir = args.input_dir
    if input_dir is None:
        discovered = discover_inputs(Path.cwd())
        if "changes" in discovered and "queries" in discovered:
            input_dir = Path.cwd()
        else:
            input_dir = Path("data/generation_audit/smoke")
    metrics = run_pipeline(input_dir, args.output_dir, workers=args.workers)
    summary = {
        "output_dir": args.output_dir,
        "elapsed_seconds": metrics["elapsed_seconds"],
        "peak_rss_mib": metrics["peak_rss_mib"],
        "counts": metrics["counts"],
        "fact_counts": metrics["fact_counts"],
        "resource_combinations": metrics["resource_combinations"],
        "all_three_resource_combinations_ok": metrics["all_three_resource_combinations_ok"],
        "metrics_file": metrics["output_files"]["adjudications"].replace("adjudications.jsonl", "run_metrics.json"),
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True))
    if args.verify:
        report = verify_output(args.output_dir, input_dir, reference_sample=args.reference_sample)
        print(
            json.dumps(
                {
                    "verification_ok": report["ok"],
                    "check_count": report["check_count"],
                    "failed_count": report["failed_count"],
                    "report": str(Path(args.output_dir) / "verification_report.json"),
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if report["ok"] else 2
    return 0


def _command_verify(args: argparse.Namespace) -> int:
    report = verify_output(args.output_dir, args.input_dir, reference_sample=args.reference_sample)
    print(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True)[:20_000])
    return 0 if report["ok"] else 2


def _command_lookup(args: argparse.Namespace) -> int:
    db_path = Path(args.output_dir) / "adjudication.sqlite3"
    if db_path.exists():
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT decision_json FROM decision_record WHERE query_id = ? ORDER BY occurrence_id LIMIT 1",
            (args.query_id,),
        ).fetchone()
        conn.close()
        if row is None:
            print(json.dumps({"query_id": args.query_id, "found": False}, ensure_ascii=False, indent=2))
            return 1
        decision = json.loads(row["decision_json"])
        print(json.dumps({"query_id": args.query_id, "found": True, "decision": decision}, ensure_ascii=False, indent=2))
        return 0

    lookup_path = Path(args.output_dir) / "query_lookup.jsonl"
    for line in lookup_path.read_text(encoding="utf-8").splitlines():
        record = json.loads(line)
        if record.get("query_id") == args.query_id:
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0
    print(json.dumps({"query_id": args.query_id, "found": False}, ensure_ascii=False, indent=2))
    return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="oral-generation-audit",
        description="Adjudicate generation-bound schema visibility, query rejection, aggregation facts and change impact.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="Generate a deterministic local workload")
    generate.add_argument("--out", required=True, help="Dataset directory")
    generate.add_argument("--preset", choices=sorted(PRESETS), default="smoke")
    generate.add_argument("--seed", type=int, default=20261212)
    generate.set_defaults(func=_command_generate)

    run = subparsers.add_parser("run", help="Run schema adjudication and query execution")
    run.add_argument("--input-dir", default=None, help="Input directory; auto-discovers the current directory when omitted")
    run.add_argument("--output-dir", default="artifacts/generation_audit/smoke")
    run.add_argument("--verify", action="store_true")
    run.add_argument("--reference-sample", type=int, default=500)
    run.add_argument("--workers", type=int, default=None, help="In-process query worker threads")
    run.set_defaults(func=_command_run)

    verify = subparsers.add_parser("verify", help="Verify an existing output directory")
    verify.add_argument("--output-dir", required=True)
    verify.add_argument("--input-dir", default=None)
    verify.add_argument("--reference-sample", type=int, default=500)
    verify.set_defaults(func=_command_verify)

    lookup = subparsers.add_parser("lookup", help="Look up one query number in an output directory")
    lookup.add_argument("--output-dir", required=True)
    lookup.add_argument("--query-id", required=True)
    lookup.set_defaults(func=_command_lookup)

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (FileNotFoundError, ValueError, OSError, json.JSONDecodeError, sqlite3.Error) as exc:
        print(f"error: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
