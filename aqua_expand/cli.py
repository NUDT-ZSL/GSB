from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Sequence

from .engine import ExpansionEngine
from .errors import ExpansionError, InputError, VersionConflictError
from .storage import SQLiteRepository


LAYOUT_CANDIDATES = ("layout.json", "volume_layout.json", "stripes.json")
SNAPSHOT_CANDIDATES = ("snapshots.json", "snapshot_ranges.json")
WRITE_CANDIDATES = ("writes.json", "positions.json", "active_writes.json")


def _first_existing(candidates: Sequence[str]) -> str | None:
    for candidate in candidates:
        if Path(candidate).is_file():
            return candidate
    return None


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="volume-expand",
        description=(
            "Deterministic resumable expansion for XOR-parity block volumes "
            "with snapshot-safe copy-on-write."
        ),
    )
    parser.add_argument(
        "inputs",
        nargs="*",
        help="optional positional layout [snapshots] [writes] files",
    )
    parser.add_argument("--layout", help="stripe layout JSON")
    parser.add_argument("--snapshots", help="snapshot reference range JSON")
    parser.add_argument(
        "--writes",
        "--positions",
        dest="writes",
        help="active write/position JSON",
    )
    parser.add_argument(
        "--db",
        default="volume_expansion.db",
        help="SQLite state database (default: volume_expansion.db)",
    )
    parser.add_argument(
        "--out-dir",
        default="reports",
        help="JSON report directory (default: reports)",
    )
    parser.add_argument(
        "--batch-stripes",
        type=int,
        default=2,
        help="maximum affected source stripes per new batch",
    )
    parser.add_argument(
        "--batch-bytes",
        type=int,
        default=1 << 20,
        help="maximum migrated block bytes per new batch",
    )
    parser.add_argument(
        "--max-batches",
        type=int,
        default=None,
        help="execute at most this many new batches, then persist a resume point",
    )
    parser.add_argument(
        "--restart",
        action="store_true",
        help="discard a matching target-version run and replan from batch zero",
    )
    parser.add_argument(
        "--no-repair",
        action="store_true",
        help="report recoverable corruptions without writing repaired target blocks",
    )
    parser.add_argument(
        "--include-content",
        action="store_true",
        help="include raw block bytes in JSON reports (also always stored in SQLite)",
    )
    parser.add_argument(
        "--show-latest-batch",
        metavar="VOLUME_ID",
        help="print the latest completed batch for a volume and exit",
    )
    parser.add_argument(
        "--show-batches",
        metavar="VOLUME_ID",
        help="print persisted batch positions for a volume and exit",
    )
    parser.add_argument(
        "--layout-version",
        type=int,
        help="target layout version for --show-batches",
    )
    return parser


def _resolve_paths(args: argparse.Namespace) -> tuple[str, str | None, str | None]:
    positional = list(args.inputs)
    layout = args.layout
    snapshots = args.snapshots
    writes = args.writes
    if layout is None and positional:
        layout = positional.pop(0)
    if snapshots is None and positional:
        snapshots = positional.pop(0)
    if writes is None and positional:
        writes = positional.pop(0)
    if layout is None:
        layout = _first_existing(LAYOUT_CANDIDATES)
    if snapshots is None:
        snapshots = _first_existing(SNAPSHOT_CANDIDATES)
    if writes is None:
        writes = _first_existing(WRITE_CANDIDATES)
    if layout is None:
        raise InputError(
            "no layout file found; pass --layout or place layout.json "
            "in the current directory"
        )
    return layout, snapshots, writes


def _query(args: argparse.Namespace) -> dict[str, Any]:
    with SQLiteRepository(args.db) as repository:
        if args.show_latest_batch:
            latest = repository.latest_completed_batch(args.show_latest_batch)
            return {
                "volume_id": args.show_latest_batch,
                "latest_completed_batch": latest,
            }
        if args.show_batches:
            if args.layout_version is None:
                run = repository.connection.execute(
                    """
                    SELECT MAX(target_layout_version) AS version FROM runs
                    WHERE volume_id = ?
                    """,
                    (args.show_batches,),
                ).fetchone()
                version = run["version"] if run is not None else None
                if version is None:
                    raise InputError(
                        f"no persisted runs for volume {args.show_batches!r}"
                    )
            else:
                version = args.layout_version
            return {
                "volume_id": args.show_batches,
                "target_layout_version": int(version),
                "batches": repository.get_batches(
                    args.show_batches, int(version)
                ),
            }
    raise InputError("no query operation was requested")


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.show_latest_batch or args.show_batches:
            print(
                json.dumps(
                    _query(args),
                    ensure_ascii=False,
                    sort_keys=True,
                    indent=2,
                )
            )
            return 0
        layout, snapshots, writes = _resolve_paths(args)
        engine = ExpansionEngine.from_files(
            layout,
            snapshots,
            writes,
            max_stripes_per_batch=args.batch_stripes,
            max_bytes_per_batch=args.batch_bytes,
            repair_recoverable=not args.no_repair,
        )
        result = engine.run(
            args.db,
            out_dir=args.out_dir,
            max_batches=args.max_batches,
            restart=args.restart,
            include_content=args.include_content,
        )
        summary = {
            "volume_id": result["volume_id"],
            "source_layout_version": result["source_layout_version"],
            "target_layout_version": result["target_layout_version"],
            "affected_stripe_count": len(result["affected_stripes"]),
            "batch_count": len(result["migration_plan"]["batches"]),
            "run_status": result["batch_progress"]["run_status"],
            "completed_batch_numbers": result["batch_progress"][
                "completed_batch_numbers"
            ],
            "pending_batch_numbers": result["batch_progress"][
                "pending_batch_numbers"
            ],
            "hash_summary": result["hash_report"]["summary"],
            "capacity_ledger": result["capacity_ledger"],
            "accounting_checks": result["accounting_checks"],
            "anomaly_count": len(result["anomalies"]),
            "reports": str(Path(args.out_dir).resolve()),
            "database": str(Path(args.db).resolve()),
        }
        print(
            json.dumps(
                summary,
                ensure_ascii=False,
                sort_keys=True,
                indent=2,
            )
        )
        return 0
    except VersionConflictError as exc:
        print(f"version conflict: {exc}", file=sys.stderr)
        return 3
    except InputError as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return 2
    except ExpansionError as exc:
        print(f"expansion error: {exc}", file=sys.stderr)
        return 1
    except (sqlite3.Error, OSError) as exc:
        print(f"storage error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

