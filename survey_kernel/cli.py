from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from .engine import Kernel
from .errors import KernelError
from .generator import event_public_view, load_batch_events
from .planner import load_plan
from .storage import Storage
from .util import RunAccumulator, canonical_json


DEFAULT_PLAN = "plans/survey_plan.json"
DEFAULT_BATCHES = "samples/batches"
DEFAULT_DB = "artifacts/survey_cache.sqlite3"
DEFAULT_REPORT = "artifacts/latest_report.json"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="survey-kernel",
        description=(
            "Materialize deterministic survey bucket aggregates in SQLite, "
            "invalidate only partitions touched by a batch, and verify cache hits."
        ),
    )
    parser.add_argument("--plan", default=DEFAULT_PLAN, help="physical plan JSON file")
    parser.add_argument(
        "--batches",
        default=DEFAULT_BATCHES,
        help="batch event JSON file or a directory containing JSON batch files",
    )
    parser.add_argument("--db", default=DEFAULT_DB, help="local SQLite cache database")
    parser.add_argument("--seed", type=int, default=42, help="deterministic generator seed")
    parser.add_argument(
        "--cache-capacity",
        type=int,
        default=8,
        help="maximum active materialized entries kept in SQLite",
    )
    parser.add_argument(
        "--initial-batches",
        type=int,
        default=1,
        help="number of events loaded before the first materialization on a fresh DB",
    )
    parser.add_argument(
        "--through-sequence",
        type=int,
        default=None,
        help="apply batch events with sequence <= this value; default: all",
    )
    parser.add_argument("--report", default=DEFAULT_REPORT, help="JSON report output path")
    parser.add_argument(
        "--reset",
        action="store_true",
        help="remove the SQLite database before starting (useful for a clean demo)",
    )
    parser.add_argument(
        "--print-report",
        action="store_true",
        help="also print the full JSON report to stdout",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        report = run(args)
    except KernelError as exc:
        print(canonical_json(exc.as_dict()), file=sys.stderr)
        return 2
    except Exception as exc:  # pragma: no cover - defensive CLI boundary
        payload = {"code": "E_INTERNAL", "message": f"{type(exc).__name__}: {exc}"}
        print(canonical_json(payload), file=sys.stderr)
        return 1

    report_path = Path(args.report)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    with report_path.open("w", encoding="utf-8") as handle:
        json.dump(report, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")

    summary = {
        "status": "ok",
        "report_path": str(report_path),
        "database": str(Path(args.db)),
        "rounds": len(report["rounds"]),
        "cache_hits": report["aggregate_summary"]["cache_hits"],
        "fallbacks": report["aggregate_summary"]["fallbacks"],
        "invalidated_entries": report["aggregate_summary"]["invalidated_entries"],
        "consistency_passed": report["consistency"]["passed"],
    }
    if args.print_report:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(canonical_json(summary))
    return 0


def run(args: argparse.Namespace) -> dict[str, Any]:
    if args.cache_capacity < 0:
        raise KernelError("E_CONFIG", "--cache-capacity must be non-negative")
    if args.initial_batches < 0:
        raise KernelError("E_CONFIG", "--initial-batches must be non-negative")

    plan = load_plan(args.plan)
    events = load_batch_events(args.batches)
    target_sequence = (
        args.through_sequence
        if args.through_sequence is not None
        else max(event.sequence for event in events)
    )
    if target_sequence < 0:
        raise KernelError("E_CONFIG", "--through-sequence must be non-negative")
    event_sequences = {event.sequence for event in events}
    if target_sequence not in event_sequences and target_sequence != 0:
        raise KernelError(
            "E_BATCH_SEQUENCE",
            f"batch sequence {target_sequence} is not present in the event stream",
            "$.batches",
            {"available_sequences": sorted(event_sequences)},
        )
    selected_events = [event for event in events if event.sequence <= target_sequence]

    db_path = Path(args.db)
    if args.reset:
        for suffix in ("", "-wal", "-shm"):
            candidate = Path(str(db_path) + suffix)
            if candidate.exists():
                candidate.unlink()
    was_fresh = not db_path.exists()
    storage = Storage(db_path)
    accumulator = RunAccumulator()
    mismatches: list[dict[str, Any]] = []
    rounds: list[dict[str, Any]] = []
    batch_invalidations: list[dict[str, Any]] = []
    initial_events_applied: list[str] = []

    try:
        kernel = Kernel(
            storage,
            plan,
            seed=args.seed,
            cache_capacity=args.cache_capacity,
        )
        applied_before = set(storage.applied_batch_ids())
        max_before = storage.max_applied_sequence()
        if max_before > target_sequence:
            raise KernelError(
                "E_STATE_CONFLICT",
                "database is already ahead of the requested through-sequence",
                None,
                {
                    "max_applied_sequence": max_before,
                    "requested_through_sequence": target_sequence,
                },
            )

        if was_fresh:
            bootstrap_count = min(args.initial_batches, len(selected_events))
            for event in selected_events[:bootstrap_count]:
                result = kernel.apply_batch(event, round_index=-1, accumulator=accumulator)
                if result is not None:
                    initial_events_applied.append(event.batch_id)
            rounds.append(
                kernel.execute_round(
                    round_index=0,
                    batch_id=initial_events_applied[-1] if initial_events_applied else None,
                    accumulator=accumulator,
                    mismatches=mismatches,
                )
            )
            next_round_index = 1
        else:
            next_round_index = 0

        pending = [
            event for event in selected_events if event.sequence > storage.max_applied_sequence()
        ]
        for event in pending:
            batch_result = kernel.apply_batch(
                event, round_index=next_round_index, accumulator=accumulator
            )
            if batch_result is None:
                continue
            batch_invalidations.append(batch_result)
            rounds.append(
                kernel.execute_round(
                    round_index=next_round_index,
                    batch_id=event.batch_id,
                    accumulator=accumulator,
                    mismatches=mismatches,
                )
            )
            next_round_index += 1

        if not pending:
            rounds.append(
                kernel.execute_round(
                    round_index=next_round_index,
                    batch_id=None,
                    accumulator=accumulator,
                    mismatches=mismatches,
                )
            )

        cache_index = kernel.cache_index()
        state = kernel.state_summary()
        invalidations_by_community = _group_invalidations_by_community(
            accumulator.invalidated_entries
        )
        consistency = {
            "comparisons": sum(
                item["summary"]["cache_hit_comparisons"] for item in rounds
            ),
            "mismatches": mismatches,
            "first_mismatch": mismatches[0] if mismatches else None,
            "passed": not mismatches,
            "baseline": "fresh re-execution against current table versions",
        }
        aggregate_summary = {
            "cache_hits": sum(item["summary"]["hit"] for item in rounds),
            "fallbacks": sum(item["summary"]["fallback"] for item in rounds),
            "misses": sum(item["summary"]["miss"] for item in rounds),
            "queries": sum(item["summary"]["queries"] for item in rounds),
            "invalidated_entries": sum(
                len(item["invalidated_entries"]) for item in batch_invalidations
            ),
            "unaffected_entries": sum(
                len(item["unaffected_cache_keys"]) for item in batch_invalidations
            ),
        }
        return {
            "schema_version": 1,
            "config": {
                "plan": str(args.plan),
                "batches": str(args.batches),
                "database": str(db_path),
                "seed": args.seed,
                "cache_capacity": args.cache_capacity,
                "initial_batches": args.initial_batches,
                "through_sequence": target_sequence,
                "fresh_database": was_fresh,
            },
            "plan": plan.as_dict(),
            "batch_stream": [event_public_view(event) for event in selected_events],
            "initial_events_applied": initial_events_applied,
            "applied_before_run": sorted(applied_before),
            "rounds": rounds,
            "batch_invalidations": batch_invalidations,
            "invalidations_by_community": invalidations_by_community,
            "community_summary": {
                str(community): stats
                for community, stats in sorted(accumulator.community_stats.items())
            },
            "aggregate_summary": aggregate_summary,
            "consistency": consistency,
            "cache_evictions": kernel.evictions,
            "cache_index": cache_index,
            "state": state,
        }
    finally:
        storage.close()


def _group_invalidations_by_community(
    entries: Sequence[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    seen_pairs: set[tuple[str, int]] = set()
    for entry in entries:
        dependency_communities = sorted(
            {int(item["community"]) for item in entry.get("dependencies", [])}
        )
        for community in dependency_communities:
            pair = (str(entry["cache_key"]), community)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            filtered_dependencies = [
                item
                for item in entry.get("dependencies", [])
                if int(item["community"]) == community
            ]
            grouped.setdefault(str(community), []).append(
                {
                    "cache_key": entry["cache_key"],
                    "node_path": entry["node_path"],
                    "batch_id": entry["batch_id"],
                    "reason": entry["reason"],
                    "version_before": filtered_dependencies[0]["version_before"],
                    "version_after": filtered_dependencies[0]["version_after"],
                    "dependencies": filtered_dependencies,
                }
            )
    for community in grouped:
        grouped[community].sort(
            key=lambda item: (
                item["batch_id"],
                item["node_path"],
                item["cache_key"],
            )
        )
    return grouped


def executable_main() -> None:
    raise SystemExit(main())
