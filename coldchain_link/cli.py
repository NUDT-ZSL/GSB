from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Sequence

from .common import dumps_json, read_json, write_json
from .generator import DEFAULT_SEED, generate_samples
from .pipeline import execute_pipeline
from .storage import latest_run_id, query_events, query_table
from .verification import verify_sample


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SAMPLES = ROOT / "samples"
DEFAULT_OUTPUT = ROOT / "artifacts" / "run"
DEFAULT_DB = ROOT / "artifacts" / "db" / "coldchain_link.db"


def _add_common_input(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--input", "-i", type=Path, default=DEFAULT_SAMPLES, help="样本目录")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="coldchain-link",
        description="冷链船岸货况事件令牌整形、丢弃/超时与窗口核验内核",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate = subparsers.add_parser("generate", help="生成固定种子样本与真值")
    generate.add_argument("--output", "-o", type=Path, default=DEFAULT_SAMPLES)
    generate.add_argument("--seed", type=int, default=DEFAULT_SEED)

    run = subparsers.add_parser("run", help="运行整形流水线并写出账目/SQLite")
    _add_common_input(run)
    run.add_argument("--output", "-o", type=Path, default=DEFAULT_OUTPUT)
    run.add_argument("--db", type=Path, default=DEFAULT_DB)
    run.add_argument("--run-id", default=None)
    run.add_argument("--no-db", action="store_true")
    run.add_argument("--quiet", action="store_true")

    verify = subparsers.add_parser("verify", help="运行内嵌真值与 SQLite 一致性验收")
    _add_common_input(verify)
    verify.add_argument("--output", "-o", type=Path, default=ROOT / "artifacts" / "acceptance")
    verify.add_argument("--db", type=Path, default=ROOT / "artifacts" / "db" / "acceptance.db")
    verify.add_argument("--no-replay", action="store_true")

    query = subparsers.add_parser("query", help="按舱位/窗口/事件回查 SQLite")
    query.add_argument("--db", type=Path, default=DEFAULT_DB)
    query.add_argument("--run-id", default=None)
    query.add_argument("--cabin", default=None)
    query.add_argument("--window", default=None)
    query.add_argument("--window-from", default=None)
    query.add_argument("--window-to", default=None)
    query.add_argument("--event-id", default=None)
    query.add_argument("--sequence-no", type=int, default=None)
    query.add_argument("--status", default=None, choices=["SENT", "DROPPED", "TIMEOUT"])
    query.add_argument("--table", choices=["events", "drops", "timeouts", "ledger", "windows"], default="events")
    query.add_argument("--limit", type=int, default=200)

    return parser


def _print_json(value: object) -> None:
    sys.stdout.write(dumps_json(value))


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.command == "generate":
        paths = generate_samples(args.output, seed=args.seed)
        print(f"generated seed={args.seed} samples in {args.output}")
        for name, path in paths.items():
            print(f"  {name}: {path}")
        return 0

    if args.command == "run":
        pipeline = execute_pipeline(
            args.input,
            args.output,
            db_path=None if args.no_db else args.db,
            run_id=args.run_id,
        )
        result = pipeline["result"]
        if not args.quiet:
            summary_path = args.output / "summary.txt"
            print(summary_path.read_text(encoding="utf-8"))
            print(f"[OK] reports: {args.output}")
            if not args.no_db:
                print(f"[OK] sqlite: {args.db} (run_id={pipeline['run_id']})")
            if not result["conservation_ok"]:
                print("[FAIL] event conservation check failed", file=sys.stderr)
                return 1
        return 0

    if args.command == "verify":
        report = verify_sample(
            args.input,
            args.output,
            args.db,
            regenerate_replay=not args.no_replay,
        )
        print(
            f"[{report['status']}] checks={report['passed_count']}/{report['check_count']} "
            f"mismatches={len(report['mismatches'])}"
        )
        for check in report["checks"]:
            if not check["passed"]:
                print(f"[FAIL] {check['name']} :: {json.dumps(check['detail'], ensure_ascii=False)[:1000]}")
        print(f"acceptance report: {args.output / 'acceptance_report.json'}")
        return 0 if report["status"] == "PASS" else 1

    if args.command == "query":
        if not args.db.exists():
            print(f"database not found: {args.db}; run `python3 main.py run` first", file=sys.stderr)
            return 2
        if args.table == "events":
            rows = query_events(
                args.db,
                run_id=args.run_id,
                cabin_id=args.cabin,
                window_id=args.window,
                window_from=args.window_from,
                window_to=args.window_to,
                event_id=args.event_id,
                sequence_no=args.sequence_no,
                final_status=args.status,
            )
        else:
            table_map = {
                "drops": "drop_records",
                "timeouts": "timeout_records",
                "ledger": "token_ledger",
                "windows": "window_accounts",
            }
            rows = query_table(
                args.db,
                table_map[args.table],
                run_id=args.run_id,
                cabin_id=args.cabin,
                window_id=args.window,
            )
        rows = rows[: args.limit]
        _print_json(
            {
                "db": str(args.db),
                "run_id": args.run_id or latest_run_id(args.db),
                "count": len(rows),
                "rows": rows,
            }
        )
        return 0

    parser.error(f"unknown command: {args.command}")
    return 2
