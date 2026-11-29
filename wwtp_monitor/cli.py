"""Command-line demo and inspection entry points."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence

from .cache import TimePartitionedCache
from .clock import LogicalClock
from .generator import generate_queries, generate_stream
from .models import Measurement, filter_measurement_stream
from .primary import PrimaryStore
from .service import MonitoringCacheService


DEFAULT_START_MS = 1_700_000_000_000
DEFAULT_WRITE_ADVANCE_MS = 100


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")
    temporary.replace(path)


def _signature(record: Measurement, write_seq: int | None = None) -> dict[str, Any]:
    result = {
        "composite_key": record.key.text,
        "value": record.value,
        "status_code": record.status_code,
    }
    if write_seq is not None:
        result["write_seq"] = write_seq
    return result


def recompute_stats_from_log(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    """Independently aggregate the persisted query log.

    This function deliberately does not call SQLite aggregation.  It mirrors
    what an auditor can reproduce from the row-level query log alone.
    """

    groups = {
        "cache": {"requests": 0, "returned_records": 0, "total_duration_ns": 0},
        "primary": {"requests": 0, "returned_records": 0, "total_duration_ns": 0},
    }
    for row in rows:
        path = str(row["path"])
        if path not in groups:
            continue
        groups[path]["requests"] += 1
        groups[path]["returned_records"] += int(row["returned_count"])
        groups[path]["total_duration_ns"] += int(row["duration_ns"])
    for group in groups.values():
        group["avg_response_ms"] = (
            group["total_duration_ns"] / group["requests"] / 1_000_000
            if group["requests"]
            else 0.0
        )
    total_requests = sum(group["requests"] for group in groups.values())
    total_ns = sum(group["total_duration_ns"] for group in groups.values())
    total_records = sum(group["returned_records"] for group in groups.values())
    return {
        "by_path": groups,
        "total": {
            "requests": total_requests,
            "returned_records": total_records,
            "total_duration_ns": total_ns,
            "avg_response_ms": (
                total_ns / total_requests / 1_000_000 if total_requests else 0.0
            ),
        },
    }


def _verify_report_recompute(
    cache_entries: Sequence[dict[str, Any]],
    primary_rows: Sequence[dict[str, Any]],
    report: dict[str, Any],
) -> dict[str, Any]:
    cache_map = {row["composite_key"]: row for row in cache_entries}
    primary_map = {row["composite_key"]: row for row in primary_rows}
    identical = 0
    mismatch = 0
    cache_only = 0
    primary_only = 0
    for key in set(cache_map) | set(primary_map):
        cache_row = cache_map.get(key)
        primary_row = primary_map.get(key)
        if cache_row is not None and primary_row is not None:
            if (
                float(cache_row["value"]) == float(primary_row["value"])
                and int(cache_row["status_code"]) == int(primary_row["status_code"])
            ):
                identical += 1
            else:
                mismatch += 1
        elif cache_row is not None:
            cache_only += 1
        else:
            primary_only += 1
    counts = {
        "identical_count": identical,
        "value_mismatch": mismatch,
        "cache_only": cache_only,
        "primary_only": primary_only,
    }
    expected = {
        "identical_count": int(report["identical_count"]),
        "value_mismatch": int(report["difference_counts"]["value_mismatch"]),
        "cache_only": int(report["difference_counts"]["cache_only"]),
        "primary_only": int(report["difference_counts"]["primary_only"]),
    }
    return {"recomputed": counts, "report": expected, "matches": counts == expected}


def run_demo(args: argparse.Namespace) -> dict[str, Any]:
    workspace = Path(args.workspace).resolve()
    if workspace.exists() and not args.keep:
        shutil.rmtree(workspace)
    workspace.mkdir(parents=True, exist_ok=True)

    if args.records < 3:
        raise ValueError("--records must be at least 3")
    if args.capacity <= 0:
        raise ValueError("--capacity must be positive")
    if args.capacity >= args.records:
        raise ValueError("--capacity must be smaller than --records to exercise eviction")
    if args.ttl_ms <= 0 or args.partition_ms <= 0:
        raise ValueError("TTL and partition size must be positive")

    clock = LogicalClock(args.start_ms)
    cache = TimePartitionedCache(
        workspace / "cache.db",
        partition_ms=args.partition_ms,
        ttl_ms=args.ttl_ms,
        capacity=args.capacity,
        clock=clock,
    )
    primary = PrimaryStore(
        workspace / "primary.db",
        clock=clock,
        available=True,
    )
    service = MonitoringCacheService(cache, primary, clock=clock)

    stream = generate_stream(
        seed=args.seed,
        count=args.records,
        start_ts_ms=args.start_ms,
        interval_ms=1_000,
        plant_ids=("PLANT-01", "PLANT-02"),
        duplicate_probability=0.04,
    )

    warmup_count = args.capacity
    accumulated_evictions: list[dict[str, Any]] = []
    for record in stream[:warmup_count]:
        result = service.ingest(record)
        accumulated_evictions.extend(result.evicted)
        clock.advance(DEFAULT_WRITE_ADVANCE_MS)

    warmup_records = stream[:warmup_count]
    query_specs = generate_queries(
        warmup_records,
        seed=args.seed + 1,
        count=args.query_count,
        interval_ms=1_000,
    )
    consistency_rows: list[dict[str, Any]] = []
    cache_queries = 0
    primary_queries = 0
    for query_index, spec in enumerate(query_specs):
        outcome = service.query(
            spec, request_id=f"cache-consistency-{query_index + 1}"
        )
        expected = filter_measurement_stream(warmup_records, spec)
        actual_signatures = [
            _signature(record, seq)
            for record, seq in zip(outcome.records, outcome.write_sequences)
        ]
        expected_signatures = [_signature(record) for record in expected]
        actual_core = [
            (row["composite_key"], row["value"], row["status_code"])
            for row in actual_signatures
        ]
        expected_core = [
            (row["composite_key"], row["value"], row["status_code"])
            for row in expected_signatures
        ]
        consistent = actual_core == expected_core
        if outcome.path == "cache":
            cache_queries += 1
        elif outcome.path == "primary":
            primary_queries += 1
        consistency_rows.append(
            {
                "request_id": outcome.request_id,
                "query": spec.as_dict(),
                "path": outcome.path,
                "expected_count": len(expected),
                "actual_count": len(outcome.records),
                "match": consistent,
                "actual": actual_signatures,
                "expected": expected_signatures,
            }
        )

    forced_primary = service.query_primary(
        query_specs[0], request_id="forced-primary-1"
    )
    primary_expected = filter_measurement_stream(warmup_records, query_specs[0])
    primary_match = [
        (record.key.text, record.value, record.status_code)
        for record in forced_primary.records
    ] == [
        (record.key.text, record.value, record.status_code)
        for record in primary_expected
    ]
    primary_queries += 1 if forced_primary.path == "primary" else 0

    primary.set_available(False)
    for record in stream[warmup_count:]:
        result = service.ingest(record)
        accumulated_evictions.extend(result.evicted)
        clock.advance(DEFAULT_WRITE_ADVANCE_MS)

    # Expire the earliest portion of the surviving cache using logical time.
    active_before_expiry = cache.queryable_entries()
    if active_before_expiry:
        target_index = min(
            len(active_before_expiry) - 1,
            max(1, len(active_before_expiry) // 6),
        )
        target_expiry = active_before_expiry[target_index].expires_at_ms
        if target_expiry > clock.now_ms:
            clock.set(target_expiry)
    expired_entries = service.expire_entries()
    service.enforce_capacity()

    pending_before_replay = cache.unconfirmed_entries()
    replay_attempted_seq = [entry.write_seq for entry in pending_before_replay]
    fail_write_seqs: list[int] = []
    if len(pending_before_replay) >= 5:
        fail_write_seqs = [
            pending_before_replay[len(pending_before_replay) // 3].write_seq,
            pending_before_replay[(2 * len(pending_before_replay)) // 3].write_seq,
        ]

    primary.set_available(True)
    first_replay = service.replay_pending(
        fail_write_seqs=fail_write_seqs,
        failure_reason="injected transient primary-write error",
    )
    retry_replay = service.replay_pending()

    cache_snapshot = [entry.as_dict() for entry in cache.all_entries()]
    primary_snapshot = primary.all_records()
    reconcile = service.reconcile()
    reconcile_payload = reconcile.as_dict()
    recompute_verification = _verify_report_recompute(
        cache_snapshot, primary_snapshot, reconcile_payload
    )

    stats = service.query_stats()
    query_log_rows = cache.list_query_log()
    recomputed = recompute_stats_from_log(query_log_rows)
    stats_match = stats["by_path"] == recomputed["by_path"]

    final_unconfirmed = cache.unconfirmed_entries()
    first_success_seq = [item["write_seq"] for item in first_replay.succeeded]
    replay_order_ok = first_success_seq == sorted(first_success_seq)
    replay_coverage_ok = set(replay_attempted_seq) == {
        int(item["write_seq"]) for item in first_replay.succeeded
    } | {int(item["write_seq"]) for item in first_replay.failed}
    retry_covers_failures = {
        int(item["write_seq"]) for item in first_replay.failed
    } == {int(item["write_seq"]) for item in retry_replay.succeeded}
    no_duplicate_replay = len(
        {item["composite_key"] for item in cache_snapshot}
    ) == len(cache_snapshot)
    eviction_manifest = cache.list_evictions()
    eviction_matches_ingest = (
        [int(item["eviction_order"]) for item in accumulated_evictions]
        == [int(item["eviction_order"]) for item in eviction_manifest]
    )
    checks = {
        "cache_query_matches_raw_stream": all(
            row["match"] for row in consistency_rows
        ),
        "primary_fallback_matches_raw_stream": primary_match,
        "eviction_manifest_matches_incremental_events": eviction_matches_ingest,
        "replay_order_is_write_sequence": replay_order_ok,
        "replay_covers_all_pre_replay_pending": replay_coverage_ok,
        "retry_covers_first_pass_failures": retry_covers_failures,
        "no_duplicate_cache_composite_keys": no_duplicate_replay,
        "all_pending_confirmed_after_retry": not final_unconfirmed,
        "reconciliation_report_recomputable": recompute_verification["matches"],
        "query_stats_match_log_recompute": stats_match,
    }

    query_consistency_payload = {
        "cache_queries": cache_queries,
        "forced_primary_query": forced_primary.as_dict(),
        "forced_primary_matches_raw_stream": primary_match,
        "all_match": all(row["match"] for row in consistency_rows),
        "queries": consistency_rows,
    }
    evictions_payload = {
        "total": len(eviction_manifest),
        "evictions": eviction_manifest,
        "pending_expiry_queue": cache.pending_evictions(),
    }
    replay_payload = {
        "pre_replay_pending_write_sequences": replay_attempted_seq,
        "injected_failure_write_sequences": fail_write_seqs,
        "first_attempt": first_replay.as_dict(),
        "retry_attempt": retry_replay.as_dict(),
        "final_unconfirmed_count": len(final_unconfirmed),
        "persisted_attempt_events": cache.list_replay_events(),
    }
    reconciliation_payload = {
        "report": reconcile_payload,
        "recomputed_from_cache_and_primary_snapshot": recompute_verification,
    }
    query_stats_payload = {
        "stats": stats,
        "recomputed_from_query_log_rows": recomputed,
        "matches": stats_match,
        "query_log": query_log_rows,
    }

    _write_json(workspace / "query_consistency.json", query_consistency_payload)
    _write_json(workspace / "evictions.json", evictions_payload)
    _write_json(workspace / "replay.json", replay_payload)
    _write_json(workspace / "reconciliation.json", reconciliation_payload)
    _write_json(workspace / "query_stats.json", query_stats_payload)
    _write_json(workspace / "cache_entries.json", cache_snapshot)
    _write_json(workspace / "primary_records.json", primary_snapshot)
    _write_json(workspace / "writes.json", cache.list_writes())
    _write_json(workspace / "partitions.json", cache.list_partitions())
    _write_json(workspace / "query_log.json", query_log_rows)

    summary = {
        "workspace": str(workspace),
        "config": {
            "seed": args.seed,
            "records": args.records,
            "capacity": args.capacity,
            "ttl_ms": args.ttl_ms,
            "partition_ms": args.partition_ms,
            "warmup_records": warmup_count,
            "logical_start_ms": args.start_ms,
            "logical_end_ms": clock.now_ms,
        },
        "counts": {
            "stream_records": len(stream),
            "writes": len(cache.list_writes()),
            "last_write_seq": cache.last_write_seq,
            "next_write_seq": cache.next_write_seq,
            "evictions": len(eviction_manifest),
            "expired_in_queue": len(expired_entries),
            "cache_entries_after": len(cache_snapshot),
            "primary_records_after": len(primary_snapshot),
            "pre_replay_pending": len(pending_before_replay),
            "first_replay_succeeded": len(first_replay.succeeded),
            "first_replay_failed": len(first_replay.failed),
            "retry_succeeded": len(retry_replay.succeeded),
            "reconcile_identical": reconcile.identical_count,
            "reconcile_value_mismatch": len(reconcile.value_mismatch),
            "reconcile_cache_only": len(reconcile.cache_only),
            "reconcile_primary_only": len(reconcile.primary_only),
            "query_cache_requests": stats["by_path"]["cache"]["requests"],
            "query_primary_requests": stats["by_path"]["primary"]["requests"],
        },
        "checks": checks,
        "checks_passed": all(checks.values()),
        "artifacts": {
            "query_consistency": "query_consistency.json",
            "evictions": "evictions.json",
            "replay": "replay.json",
            "reconciliation": "reconciliation.json",
            "query_stats": "query_stats.json",
            "cache_entries": "cache_entries.json",
            "primary_records": "primary_records.json",
            "writes": "writes.json",
            "partitions": "partitions.json",
            "query_log": "query_log.json",
        },
    }
    _write_json(workspace / "run_summary.json", summary)
    service.close()
    return summary


def inspect_workspace(args: argparse.Namespace) -> dict[str, Any]:
    workspace = Path(args.workspace).resolve()
    cache_db = workspace / "cache.db"
    primary_db = workspace / "primary.db"
    if not cache_db.exists() or not primary_db.exists():
        raise FileNotFoundError(f"demo databases not found in {workspace}")
    metadata_clock = LogicalClock()
    cache = TimePartitionedCache(cache_db, clock=metadata_clock)
    primary = PrimaryStore(primary_db, clock=metadata_clock, available=False)
    stats = cache.query_stats()
    rows = cache.list_query_log()
    result = {
        "workspace": str(workspace),
        "metadata": cache.metadata(),
        "next_write_seq": cache.next_write_seq,
        "last_write_seq": cache.last_write_seq,
        "counts": {
            "cache_entries": len(cache.all_entries()),
            "queryable_entries": len(cache.queryable_entries()),
            "unconfirmed_entries": len(cache.unconfirmed_entries()),
            "evictions": len(cache.list_evictions()),
            "primary_records": primary.count(),
        },
        "query_stats": stats,
        "recomputed_stats_from_log": recompute_stats_from_log(rows),
        "stats_match": stats["by_path"]
        == recompute_stats_from_log(rows)["by_path"],
    }
    cache.close()
    primary.close()
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m wwtp_monitor",
        description="Wastewater instrument cache demo and audit helper.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    demo = subparsers.add_parser("demo", help="run a deterministic end-to-end scenario")
    demo.add_argument(
        "--workspace",
        default="artifacts/demo",
        help="output directory (cleared unless --keep is used)",
    )
    demo.add_argument(
        "--keep",
        action="store_true",
        help="reuse existing databases instead of clearing the workspace",
    )
    demo.add_argument("--seed", type=int, default=42)
    demo.add_argument("--records", type=int, default=180)
    demo.add_argument("--capacity", type=int, default=48)
    demo.add_argument("--ttl-ms", type=int, default=30_000)
    demo.add_argument("--partition-ms", type=int, default=60_000)
    demo.add_argument("--query-count", type=int, default=8)
    demo.add_argument("--start-ms", type=int, default=DEFAULT_START_MS)
    demo.set_defaults(handler=run_demo)

    inspect = subparsers.add_parser(
        "inspect", help="re-open persistent state and recompute query statistics"
    )
    inspect.add_argument("--workspace", default="artifacts/demo")
    inspect.set_defaults(handler=inspect_workspace)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        result = args.handler(args)
    except (ValueError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.command == "demo" and not result.get("checks_passed", False):
        return 1
    return 0

