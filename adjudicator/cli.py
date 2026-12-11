from __future__ import annotations

import argparse
import hashlib
import json
import sqlite3
import sys
import time
from pathlib import Path
from typing import Any, Sequence

from .engine import AdjudicationEngine, EngineOptions, _peak_rss_mib
from .io import load_inputs
from .model import ConfigError, InputError, LoadedInputs
from .storage import SQLiteSink, fetch_rows, latest_run_id


JSON_COLUMNS = {
    "aliases_json",
    "summary_json",
    "invariants_json",
    "target_ratios_json",
    "expected_target_ratios_json",
    "actual_ratios_json",
    "deviation_pp_json",
    "flag_reasons_json",
    "window_actual_ratios_json",
    "required_versions_json",
    "kept_versions_json",
    "dropped_target_versions_json",
    "failures_json",
    "source_versions_json",
    "condition_json",
    "window_version_set_json",
    "resident_versions_json",
    "loading_versions_json",
    "ready_versions_json",
    "resident_before_json",
    "resident_after_json",
    "dropped_versions_json",
    "memory_decision_reason_counts_json",
    "failure_reason_counts_json",
    "details_json",
}


def _derive_run_id(inputs: LoadedInputs) -> str:
    digest = hashlib.sha256()
    for version in inputs.versions:
        digest.update(
            repr(
                (
                    version.version_id,
                    version.memory_mib,
                    version.init_ticks,
                    version.aliases,
                )
            ).encode("utf-8")
        )
    for phase in inputs.config.phases:
        digest.update(
            repr(
                (
                    phase.phase_id,
                    phase.start_tick,
                    phase.end_tick,
                    sorted(phase.targets.items()),
                    sorted(
                        (class_id, sorted(target.items()))
                        for class_id, target in phase.class_targets.items()
                    ),
                    phase.effective_window_start,
                    phase.effective_window_end,
                )
            ).encode("utf-8")
        )
    for rollback in inputs.config.rollbacks:
        digest.update(
            repr(
                (
                    rollback.rollback_id,
                    rollback.target_version,
                    rollback.source_versions,
                    rollback.effective_tick,
                    rollback.check_tick,
                    rollback.condition,
                )
            ).encode("utf-8")
        )
    for request in inputs.requests:
        digest.update(
            repr(
                (
                    request.request_id,
                    request.tick,
                    request.class_id,
                    request.duration,
                    request.priority,
                    request.requested_version,
                    request.validation_error,
                )
            ).encode("utf-8")
        )
    return "run_" + digest.hexdigest()[:20]


def _decode_row(row: dict[str, Any]) -> dict[str, Any]:
    result = dict(row)
    for key in list(result):
        if key in JSON_COLUMNS and result[key] is not None:
            try:
                value = json.loads(result[key])
            except (TypeError, json.JSONDecodeError):
                pass
            else:
                result[key.removesuffix("_json")] = value
                del result[key]
    return result


def _print_json(value: Any) -> None:
    json.dump(value, sys.stdout, ensure_ascii=False, indent=2, sort_keys=True)
    sys.stdout.write("\n")


def _resolve_run_id(db_path: str | Path, requested: str | None) -> str:
    run_id = requested or latest_run_id(db_path)
    if run_id is None:
        raise SystemExit(f"no completed run found in {db_path}")
    return run_id


def command_run(args: argparse.Namespace) -> int:
    started = time.monotonic()
    paths = list(getattr(args, "paths", ()) or ())
    if not any(
        (
            args.requests,
            args.versions,
            args.config,
            args.bundle,
            args.input_dir,
            paths,
        )
    ):
        args.input_dir = "."
    if args.bundle:
        if args.requests or args.versions or args.config:
            raise SystemExit("--bundle cannot be combined with --requests/--versions/--config")
        args.requests = args.bundle
    elif paths:
        if args.requests or args.versions or args.config:
            raise SystemExit("positional input paths cannot be combined with explicit input flags")
        if len(paths) == 1:
            args.requests = paths[0]
        elif len(paths) in {3, 4}:
            args.requests, args.versions, args.config = paths[:3]
            if len(paths) == 4:
                args.memory = paths[3]
        else:
            raise SystemExit("provide either one bundle file or requests versions config [memory]")
    loaded = load_inputs(
        requests_path=args.requests,
        versions_path=args.versions,
        config_path=args.config,
        memory_path=args.memory,
        input_dir=args.input_dir,
    )
    run_id = args.run_id or _derive_run_id(loaded)
    db_path = Path(args.db)
    if args.fresh and db_path.exists():
        db_path.unlink()
    sink = SQLiteSink(db_path, run_id, replace_run=True)
    engine = AdjudicationEngine(
        loaded,
        EngineOptions(
            append=args.append,
            high_rate_multiplier=args.high_rate_multiplier,
        ),
    )
    engine._started_monotonic = started  # end-to-end includes local input parsing
    try:
        result = engine.run(sink, run_id)
    finally:
        sink.close()

    # Correct the run timing to the true end-to-end span including load and
    # summary serialization that happened after the engine loop.
    end_to_end = time.monotonic() - started
    peak = _peak_rss_mib()
    if end_to_end > result.summary["duration_seconds"]:
        result.summary["duration_seconds"] = end_to_end
    result.summary["peak_rss_mib"] = max(result.summary["peak_rss_mib"], peak)
    if end_to_end < 600.0:
        limit = 768.0
        runtime_limit = 600.0
        bucket = "under_10_minutes"
    elif end_to_end <= 1080.0:
        limit = 640.0
        runtime_limit = 1080.0
        bucket = "10_to_18_minutes"
    else:
        limit = 640.0
        runtime_limit = 1080.0
        bucket = "over_18_minutes"
    result.summary["resource_bucket"] = bucket
    result.summary["resource_limit"] = {
        "runtime_seconds": runtime_limit,
        "peak_rss_mib": limit,
    }
    result.summary["resource_bound_ok"] = (
        end_to_end <= runtime_limit and result.summary["peak_rss_mib"] <= limit
    )
    result.invariants["resource_bound_ok"] = result.summary["resource_bound_ok"]
    result.invariants["all_hard_invariants_ok"] = all(
        value
        for key, value in result.invariants.items()
        if key != "all_hard_invariants_ok"
    )
    # Persist the final end-to-end resource figures.
    connection = sqlite3.connect(str(db_path))
    try:
        connection.execute(
            """
            UPDATE runs
               SET duration_seconds = ?, peak_rss_mib = ?, summary_json = ?,
                   invariants_json = ?
             WHERE run_id = ?
            """,
            (
                result.summary["duration_seconds"],
                result.summary["peak_rss_mib"],
                json.dumps(result.summary, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
                json.dumps(result.invariants, ensure_ascii=False, separators=(",", ":"), sort_keys=True),
                run_id,
            ),
        )
        connection.commit()
    finally:
        connection.close()
    summary_path = Path(args.summary)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(result.summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    if not args.quiet:
        output = {
            "run_id": run_id,
            "db": str(db_path),
            "summary": str(summary_path),
            "invariants": result.invariants,
            "key_counts": {
                "requests": result.summary["request_count"],
                "success": result.summary["success_count"],
                "failure": result.summary["failure_count"],
                "window_deflection": result.summary["window_deflection_count"],
                "memory_over_limit_ticks": result.summary["memory_over_limit_ticks"],
                "memory_pressure_ticks": result.summary["memory_pressure_ticks"],
                "rollback_residual": result.summary["rollback_residual_count"],
                "flagged_phases": result.summary["flagged_phases"],
            },
            "duration_seconds": result.summary["duration_seconds"],
            "peak_rss_mib": result.summary["peak_rss_mib"],
        }
        _print_json(output)
    return 0 if result.invariants["all_hard_invariants_ok"] else 2


def command_request(args: argparse.Namespace) -> int:
    run_id = _resolve_run_id(args.db, args.run_id)
    rows = fetch_rows(
        args.db,
        "SELECT * FROM requests WHERE run_id = ? AND request_id = ? ORDER BY source_index",
        (run_id, args.request_id),
    )
    if not rows:
        _print_json({"run_id": run_id, "request_id": args.request_id, "found": False, "rows": []})
        return 1
    _print_json(
        {
            "run_id": run_id,
            "request_id": args.request_id,
            "found": True,
            "rows": [_decode_row(row) for row in rows],
        }
    )
    return 0


def command_phases(args: argparse.Namespace) -> int:
    run_id = _resolve_run_id(args.db, args.run_id)
    params: list[Any] = [run_id]
    where = "run_id = ?"
    if args.phase_id:
        where += " AND phase_id = ?"
        params.append(args.phase_id)
    rows = fetch_rows(
        args.db,
        f"SELECT * FROM phase_history WHERE {where} ORDER BY phase_index",
        params,
    )
    _print_json({"run_id": run_id, "phases": [_decode_row(row) for row in rows]})
    return 0 if rows else 1


def command_rollbacks(args: argparse.Namespace) -> int:
    run_id = _resolve_run_id(args.db, args.run_id)
    params: list[Any] = [run_id]
    where = "run_id = ?"
    if args.rollback_id:
        where += " AND rollback_id = ?"
        params.append(args.rollback_id)
    rows = fetch_rows(
        args.db,
        f"SELECT * FROM rollback_history WHERE {where} ORDER BY effective_tick, rollback_id",
        params,
    )
    _print_json({"run_id": run_id, "rollbacks": [_decode_row(row) for row in rows]})
    return 0 if rows else 1


def command_ledger(args: argparse.Namespace) -> int:
    run_id = _resolve_run_id(args.db, args.run_id)
    segment = fetch_rows(
        args.db,
        """
        SELECT * FROM residency_segments
         WHERE run_id = ? AND valid_from <= ? AND ? < valid_to
         ORDER BY valid_from DESC LIMIT 1
        """,
        (run_id, args.tick, args.tick),
    )
    nearest = fetch_rows(
        args.db,
        "SELECT * FROM residency_ledger WHERE run_id = ? AND tick <= ? ORDER BY tick DESC LIMIT 1",
        (run_id, args.tick),
    )
    decision = fetch_rows(
        args.db,
        "SELECT * FROM memory_decisions WHERE run_id = ? AND tick <= ? ORDER BY tick DESC LIMIT 1",
        (run_id, args.tick),
    )
    _print_json(
        {
            "run_id": run_id,
            "tick": args.tick,
            "segment": [_decode_row(row) for row in segment],
            "nearest_ledger_event": [_decode_row(row) for row in nearest],
            "nearest_memory_decision": [_decode_row(row) for row in decision],
        }
    )
    return 0 if segment or nearest else 1


def command_failures(args: argparse.Namespace) -> int:
    run_id = _resolve_run_id(args.db, args.run_id)
    params: list[Any] = [run_id]
    where = "run_id = ? AND outcome = 'failed'"
    if args.reason:
        where += " AND failure_reason = ?"
        params.append(args.reason)
    rows = fetch_rows(
        args.db,
        f"SELECT * FROM requests WHERE {where} ORDER BY source_index LIMIT ?",
        params + [args.limit],
    )
    _print_json({"run_id": run_id, "failures": [_decode_row(row) for row in rows]})
    return 0


def command_summary(args: argparse.Namespace) -> int:
    run_id = _resolve_run_id(args.db, args.run_id)
    rows = fetch_rows(
        args.db,
        "SELECT * FROM runs WHERE run_id = ?",
        (run_id,),
    )
    _print_json(_decode_row(rows[0]) if rows else {"run_id": run_id, "found": False})
    return 0 if rows else 1


def command_runs(args: argparse.Namespace) -> int:
    rows = fetch_rows(
        args.db,
        """
        SELECT run_id, started_at, finished_at, duration_seconds, peak_rss_mib,
               request_count, success_count, failure_count, phase_count, rollback_count
          FROM runs
         ORDER BY started_at, rowid
         LIMIT ?
        """,
        (args.limit,),
    )
    _print_json({"runs": rows})
    return 0 if rows else 1


def command_validate(args: argparse.Namespace) -> int:
    run_id = _resolve_run_id(args.db, args.run_id)
    runs = fetch_rows(args.db, "SELECT * FROM runs WHERE run_id = ?", (run_id,))
    if not runs:
        _print_json({"run_id": run_id, "valid": False, "error": "run not found"})
        return 1
    summary = json.loads(runs[0]["summary_json"]) if runs[0]["summary_json"] else {}
    invariants = json.loads(runs[0]["invariants_json"]) if runs[0]["invariants_json"] else {}
    checks: dict[str, Any] = {}

    def scalar(query: str, params: Sequence[Any] = ()) -> Any:
        connection = sqlite3.connect(str(args.db))
        try:
            return connection.execute(query, params).fetchone()[0]
        finally:
            connection.close()

    checks["version_mismatch_count"] = scalar(
        """
        SELECT COUNT(*) FROM requests
         WHERE run_id = ? AND outcome = 'success'
           AND (
               record_version IS NULL
               OR record_version IS NOT score_version
               OR record_version IS NOT model_version_used
           )
        """,
        (run_id,),
    )
    checks["window_deflection_count"] = scalar(
        "SELECT COUNT(*) FROM phase_history WHERE run_id = ? AND window_deflection_count <> 0",
        (run_id,),
    )
    checks["memory_over_limit_ticks"] = scalar(
        "SELECT COUNT(*) FROM residency_ledger WHERE run_id = ? AND over_limit <> 0",
        (run_id,),
    )
    checks["memory_pressure_without_decision"] = scalar(
        """
        SELECT COUNT(*) FROM residency_ledger l
         WHERE l.run_id = ? AND l.pressure <> 0
           AND NOT EXISTS (
               SELECT 1 FROM memory_decisions d
                WHERE d.run_id = l.run_id AND d.tick = l.tick
           )
        """,
        (run_id,),
    )
    checks["rollback_residual_count"] = scalar(
        "SELECT COALESCE(SUM(residual_to_source_count), 0) FROM rollback_history WHERE run_id = ?",
        (run_id,),
    )
    checks["rollback_assignment_mismatch_count"] = scalar(
        "SELECT COALESCE(SUM(post_assignment_mismatch_count), 0) FROM rollback_history WHERE run_id = ?",
        (run_id,),
    )
    checks["failure_without_reason"] = scalar(
        """
        SELECT COUNT(*) FROM requests
         WHERE run_id = ? AND outcome = 'failed'
           AND (failure_reason IS NULL OR TRIM(failure_reason) = '')
        """,
        (run_id,),
    )
    checks["unreferenced_version_count"] = scalar(
        """
        SELECT COUNT(*) FROM requests r
         WHERE r.run_id = ? AND r.outcome = 'success'
           AND NOT EXISTS (
               SELECT 1 FROM versions v
                WHERE v.run_id = r.run_id AND v.version_id = r.record_version
           )
        """,
        (run_id,),
    )
    checks["false_advance_count"] = scalar(
        """
        SELECT COUNT(*) FROM phase_history p
         WHERE p.run_id = ? AND p.entry_claimed <> 0
           AND EXISTS (
               SELECT 1 FROM phase_history q
                WHERE q.run_id = p.run_id AND q.phase_index = p.phase_index - 1
                  AND q.flagged <> 0
           )
        """,
        (run_id,),
    )
    checks["unflagged_deviation_over_2pp"] = scalar(
        """
        SELECT COUNT(*) FROM phase_history
         WHERE run_id = ? AND flagged = 0 AND max_deviation_pp > 2.0 + 1e-9
        """,
        (run_id,),
    )
    checks["flagged_phase_claims_stability"] = scalar(
        """
        SELECT COUNT(*) FROM phase_history
         WHERE run_id = ? AND flagged <> 0
           AND (stable_after_stage <> 0 OR progression_claimed <> 0)
        """,
        (run_id,),
    )
    checks["runtime_seconds"] = runs[0]["duration_seconds"]
    checks["peak_rss_mib"] = runs[0]["peak_rss_mib"]
    resource_ok = bool(summary.get("resource_bound_ok", False))
    checks["resource_bound_ok"] = resource_ok
    hard_keys = (
        "version_mismatch_count",
        "window_deflection_count",
        "memory_over_limit_ticks",
        "memory_pressure_without_decision",
        "rollback_residual_count",
        "rollback_assignment_mismatch_count",
        "failure_without_reason",
        "unreferenced_version_count",
        "false_advance_count",
        "unflagged_deviation_over_2pp",
        "flagged_phase_claims_stability",
    )
    valid = all(checks[key] == 0 for key in hard_keys) and resource_ok
    output = {
        "run_id": run_id,
        "valid": valid,
        "checks": checks,
        "persisted_invariants": invariants,
        "summary": summary,
    }
    _print_json(output)
    return 0 if valid else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="adjudicator",
        description="Deterministic local model-rollout adjudication kernel",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    run_parser = subparsers.add_parser("run", help="run a batch and write SQLite audit records")
    run_parser.add_argument("--requests", help="request stream: JSON, JSONL, or CSV")
    run_parser.add_argument("--versions", help="version manifest: JSON, JSONL, or CSV")
    run_parser.add_argument("--config", help="rollout config: JSON")
    run_parser.add_argument("--bundle", help="single JSON containing requests, versions, and config")
    run_parser.add_argument("--memory", help="optional separate memory-limit declaration")
    run_parser.add_argument("--input-dir", help="auto-discover local input files")
    run_parser.add_argument("--db", default="adjudication.sqlite3", help="SQLite output path")
    run_parser.add_argument("--summary", default="adjudication_summary.json", help="summary JSON path")
    run_parser.add_argument("--run-id", help="explicit run id; defaults to a stable input hash")
    run_parser.add_argument("--append", action="store_true", help="keep other runs in the same DB")
    run_parser.add_argument("--fresh", action="store_true", help="delete the DB before opening it")
    run_parser.add_argument("--high-rate-multiplier", type=float, default=3.0)
    run_parser.add_argument("--quiet", action="store_true")
    run_parser.add_argument(
        "paths",
        nargs="*",
        help="convenience form: bundle.json OR requests versions config [memory]",
    )
    run_parser.set_defaults(func=command_run)

    request_parser = subparsers.add_parser("request", help="query one request by id")
    request_parser.add_argument("request_id")
    request_parser.add_argument("--db", default="adjudication.sqlite3")
    request_parser.add_argument("--run-id")
    request_parser.set_defaults(func=command_request)

    phase_parser = subparsers.add_parser("phases", help="show phase proportion and progression records")
    phase_parser.add_argument("--phase-id")
    phase_parser.add_argument("--db", default="adjudication.sqlite3")
    phase_parser.add_argument("--run-id")
    phase_parser.set_defaults(func=command_phases)

    rollback_parser = subparsers.add_parser("rollbacks", help="show rollback records")
    rollback_parser.add_argument("--rollback-id")
    rollback_parser.add_argument("--db", default="adjudication.sqlite3")
    rollback_parser.add_argument("--run-id")
    rollback_parser.set_defaults(func=command_rollbacks)

    ledger_parser = subparsers.add_parser("ledger", help="show residency at a logical tick")
    ledger_parser.add_argument("tick", type=float)
    ledger_parser.add_argument("--db", default="adjudication.sqlite3")
    ledger_parser.add_argument("--run-id")
    ledger_parser.set_defaults(func=command_ledger)

    failures_parser = subparsers.add_parser("failures", help="list failed receipts and reasons")
    failures_parser.add_argument("--reason")
    failures_parser.add_argument("--limit", type=int, default=200)
    failures_parser.add_argument("--db", default="adjudication.sqlite3")
    failures_parser.add_argument("--run-id")
    failures_parser.set_defaults(func=command_failures)

    summary_parser = subparsers.add_parser("summary", help="show persisted run summary")
    summary_parser.add_argument("--db", default="adjudication.sqlite3")
    summary_parser.add_argument("--run-id")
    summary_parser.set_defaults(func=command_summary)

    runs_parser = subparsers.add_parser("runs", help="list persisted lesson runs")
    runs_parser.add_argument("--limit", type=int, default=100)
    runs_parser.add_argument("--db", default="adjudication.sqlite3")
    runs_parser.set_defaults(func=command_runs)

    validate_parser = subparsers.add_parser("validate", help="recompute hard audit invariants")
    validate_parser.add_argument("--db", default="adjudication.sqlite3")
    validate_parser.add_argument("--run-id")
    validate_parser.set_defaults(func=command_validate)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        argv = ["run", "--input-dir", "."]
    if argv and argv[0] not in {
        "run",
        "request",
        "phases",
        "rollbacks",
        "ledger",
        "failures",
        "summary",
        "runs",
        "validate",
        "-h",
        "--help",
    }:
        argv.insert(0, "run")
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (InputError, ConfigError) as exc:
        print(f"input/config error: {exc}", file=sys.stderr)
        return 3
    except sqlite3.Error as exc:
        print(f"sqlite error: {exc}", file=sys.stderr)
        return 4

