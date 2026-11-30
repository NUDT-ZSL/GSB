"""Run-result and ledger persistence."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .engine import RuntimeFilterRunner


_FILTER_LEDGER_FIELDS = [
    ("run_id", "TEXT"),
    ("plan_id", "TEXT"),
    ("opportunity_id", "TEXT"),
    ("join_id", "TEXT"),
    ("build_node", "TEXT"),
    ("probe_node", "TEXT"),
    ("build_column", "TEXT"),
    ("probe_column", "TEXT"),
    ("partition_id", "TEXT"),
    ("partition_path", "TEXT"),
    ("clearing_date", "TEXT"),
    ("merchant_bucket", "TEXT"),
    ("partition_readable", "INTEGER"),
    ("total_rows", "INTEGER"),
    ("rows_cut", "INTEGER"),
    ("rows_cut_if_applied", "INTEGER"),
    ("rows_retained_if_applied", "INTEGER"),
    ("fact_key_samples", "INTEGER"),
    ("null_key_samples", "INTEGER"),
    ("distinct_fact_keys", "INTEGER"),
    ("non_member_rows", "INTEGER"),
    ("non_member_cut_rows", "INTEGER"),
    ("false_positive_rows", "INTEGER"),
    ("false_positive_keys", "INTEGER"),
    ("actual_fpr", "REAL"),
    ("distinct_actual_fpr", "REAL"),
    ("normalization_errors", "INTEGER"),
    ("estimated_hit_ratio", "REAL"),
    ("estimated_hit_rows", "REAL"),
    ("fallback", "INTEGER"),
    ("fallback_code", "TEXT"),
    ("fallback_reason", "TEXT"),
    ("filter_capacity", "INTEGER"),
    ("filter_hash_count", "INTEGER"),
    ("filter_bit_count", "INTEGER"),
    ("filter_memory_bytes", "INTEGER"),
    ("memory_limit_bytes", "INTEGER"),
    ("filter_target_fpr", "REAL"),
    ("filter_predicted_fpr", "REAL"),
    ("max_false_positive_rate", "REAL"),
    ("filter_version", "TEXT"),
    ("filter_blob_path", "TEXT"),
    ("deserialized", "INTEGER"),
    ("applied", "INTEGER"),
]

_OPPORTUNITY_FIELDS = [
    ("run_id", "TEXT"),
    ("plan_id", "TEXT"),
    ("payload_json", "TEXT"),
]

_PARTITION_LEDGER_FIELDS = [
    ("run_id", "TEXT"),
    ("plan_id", "TEXT"),
    ("partition_id", "TEXT"),
    ("partition_path", "TEXT"),
    ("clearing_date", "TEXT"),
    ("merchant_bucket", "TEXT"),
    ("total_rows", "INTEGER"),
    ("rows_retained", "INTEGER"),
    ("rows_cut", "INTEGER"),
    ("active_filter_count", "INTEGER"),
    ("fallback", "INTEGER"),
    ("fallback_reasons_json", "TEXT"),
    ("filter_versions_json", "TEXT"),
]

_ERROR_LEDGER_FIELDS = [
    ("run_id", "TEXT"),
    ("plan_id", "TEXT"),
    ("stage", "TEXT"),
    ("code", "TEXT"),
    ("opportunity_id", "TEXT"),
    ("partition_id", "TEXT"),
    ("key_column", "TEXT"),
    ("message", "TEXT"),
    ("detail_json", "TEXT"),
]

_VERIFICATION_FIELDS = [
    ("run_id", "TEXT"),
    ("plan_id", "TEXT"),
    ("check_type", "TEXT"),
    ("status", "TEXT"),
    ("partition_id", "TEXT"),
    ("key_value", "TEXT"),
    ("detail_json", "TEXT"),
]


def persist_run(runner: RuntimeFilterRunner) -> dict[str, Any]:
    output_dir = runner.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    db_path = output_dir / "clearing_run.sqlite"
    if db_path.exists():
        db_path.unlink()
    finished_at = _utc_now()
    conn = sqlite3.connect(db_path)
    try:
        if runner.accepted and runner.query_output is not None:
            _create_and_insert(conn, "profit_summary", runner.query_output.summary)
            _create_and_insert(conn, "error_detail", runner.query_output.error_detail)
        if runner.baseline_output is not None:
            _create_and_insert(
                conn, "baseline_summary", runner.baseline_output.summary
            )
            _create_and_insert(
                conn, "baseline_error_detail", runner.baseline_output.error_detail
            )
        _create_and_insert(
            conn,
            "opportunities",
            [
                {
                    "run_id": runner.run_id,
                    "plan_id": runner.plan.plan_id,
                    "payload_json": json.dumps(
                        opp.to_audit_dict(),
                        ensure_ascii=False,
                        sort_keys=True,
                        default=str,
                    ),
                }
                for opp in runner.opportunities
            ],
            fields=_OPPORTUNITY_FIELDS,
        )
        _create_and_insert(
            conn,
            "filter_ledger",
            runner.filter_ledger,
            fields=_FILTER_LEDGER_FIELDS,
        )
        _create_and_insert(
            conn,
            "partition_ledger",
            runner.partition_ledger,
            fields=_PARTITION_LEDGER_FIELDS,
        )
        _create_and_insert(
            conn,
            "error_ledger",
            runner.errors,
            fields=_ERROR_LEDGER_FIELDS,
        )
        _create_and_insert(
            conn,
            "verification_ledger",
            runner.verification_ledger,
            fields=_VERIFICATION_FIELDS,
        )
        meta = {
            "run_id": runner.run_id,
            "plan_id": runner.plan.plan_id,
            "started_at": runner.started_at,
            "finished_at": finished_at,
            "accepted": 1 if runner.accepted else 0,
            "result_rejected": 0 if runner.accepted else 1,
            "status": _status(runner),
            "config_json": json.dumps(
                {
                    "capacity": runner.config.capacity,
                    "target_false_positive_rate": runner.config.target_false_positive_rate,
                    "memory_limit_bytes": runner.config.memory_limit_bytes,
                    "max_false_positive_rate": runner.config.max_false_positive_rate,
                    "hash_seed": runner.config.hash_seed,
                    "fallback_estimated_hit_ratio": runner.config.fallback_estimated_hit_ratio,
                },
                ensure_ascii=False,
                sort_keys=True,
            ),
        }
        _create_and_insert(conn, "run_meta", [meta])
        conn.commit()
    finally:
        conn.close()

    summary_counts = _summary_counts(runner)
    report = {
        "run_id": runner.run_id,
        "plan_id": runner.plan.plan_id,
        "started_at": runner.started_at,
        "finished_at": finished_at,
        "status": _status(runner),
        "accepted": runner.accepted,
        "result_rejected": not runner.accepted,
        "db_path": str(db_path),
        "opportunities": [opp.to_audit_dict() for opp in runner.opportunities],
        "partition_summary": {
            "partitions": len(runner.partition_ledger),
            "readable_partitions": sum(
                1
                for row in runner.partition_ledger
                if row.get("total_rows") is not None
            ),
            "pruned_partitions": sum(
                1
                for row in runner.partition_ledger
                if row.get("active_filter_count", 0) > 0
            ),
            "fallback_partitions": sum(
                1
                for row in runner.partition_ledger
                if row.get("fallback")
            ),
            "total_rows": sum(
                row.get("total_rows") or 0 for row in runner.partition_ledger
            ),
            "rows_cut": sum(
                row.get("rows_cut") or 0 for row in runner.partition_ledger
            ),
            "rows_retained": sum(
                row.get("rows_retained") or 0 for row in runner.partition_ledger
            ),
        },
        "result_summary": summary_counts,
        "filter_config": {
            "capacity": runner.config.capacity,
            "target_false_positive_rate": runner.config.target_false_positive_rate,
            "memory_limit_bytes": runner.config.memory_limit_bytes,
            "max_false_positive_rate": runner.config.max_false_positive_rate,
            "hash_seed": runner.config.hash_seed,
            "fallback_estimated_hit_ratio": runner.config.fallback_estimated_hit_ratio,
        },
        "errors": runner.errors,
        "filter_ledger": runner.filter_ledger,
        "partition_ledger": runner.partition_ledger,
        "verification_ledger": runner.verification_ledger,
    }

    opportunities_path = output_dir / "opportunities.json"
    _write_json(
        opportunities_path,
        {
            "run_id": runner.run_id,
            "plan_id": runner.plan.plan_id,
            "opportunities": report["opportunities"],
        },
    )
    report_path = output_dir / "run_report.json"
    _write_json(report_path, report)
    if runner.accepted and runner.query_output is not None:
        _write_json(
            output_dir / "query_result.json",
            {
                "run_id": runner.run_id,
                "plan_id": runner.plan.plan_id,
                "summary": runner.query_output.summary,
                "error_detail": runner.query_output.error_detail,
            },
        )
    else:
        rejected_path = output_dir / "query_result_rejected.json"
        _write_json(
            rejected_path,
            {
                "run_id": runner.run_id,
                "plan_id": runner.plan.plan_id,
                "reason": "RESULT_MISMATCH",
                "message": "过滤结果与无过滤基准不一致，已拒绝输出查询结果",
                "verification_ledger": runner.verification_ledger,
            },
        )
    report["artifacts"] = {
        "database": str(db_path),
        "opportunities": str(opportunities_path),
        "report": str(report_path),
        "query_result": str(output_dir / "query_result.json")
        if runner.accepted
        else None,
    }
    _write_json(report_path, report)
    return report


def _summary_counts(runner: RuntimeFilterRunner) -> dict[str, int]:
    summary = runner.query_output.summary if runner.query_output else []
    detail = runner.query_output.error_detail if runner.query_output else []
    return {
        "profit_summary_rows": len(summary),
        "error_detail_rows": len(detail),
        "baseline_profit_summary_rows": len(runner.baseline_output.summary)
        if runner.baseline_output
        else 0,
        "baseline_error_detail_rows": len(runner.baseline_output.error_detail)
        if runner.baseline_output
        else 0,
        "verification_checks": len(runner.verification_ledger),
        "verification_mismatches": sum(
            1
            for row in runner.verification_ledger
            if row.get("status") == "MISMATCH"
        ),
        "error_ledger_rows": len(runner.errors),
        "filter_ledger_rows": len(runner.filter_ledger),
        "partition_ledger_rows": len(runner.partition_ledger),
    }


def _status(runner: RuntimeFilterRunner) -> str:
    if not runner.accepted:
        return "REJECTED"
    if runner.errors:
        return "PASS_WITH_WARNINGS"
    return "PASS"


def _create_and_insert(
    conn: sqlite3.Connection,
    table: str,
    rows: list[dict[str, Any]],
    *,
    fields: list[tuple[str, str]] | None = None,
) -> None:
    if fields is None:
        if rows:
            fields = [(key, _sqlite_type(rows[0][key])) for key in rows[0]]
        else:
            fields = [("payload_json", "TEXT")]
    columns_sql = ", ".join(
        f"{_q(name)} {declared or 'TEXT'}" for name, declared in fields
    )
    conn.execute(f"CREATE TABLE {_q(table)} ({columns_sql})")
    names = [name for name, _declared in fields]
    if not rows:
        return
    placeholders = ", ".join("?" for _ in names)
    values = [tuple(row.get(name) for name in names) for row in rows]
    conn.executemany(
        f"INSERT INTO {_q(table)} ({', '.join(_q(n) for n in names)}) "
        f"VALUES ({placeholders})",
        values,
    )


def _sqlite_type(value: Any) -> str:
    if isinstance(value, bool):
        return "INTEGER"
    if isinstance(value, int):
        return "INTEGER"
    if isinstance(value, float):
        return "REAL"
    return "TEXT"


def _write_json(path: Path, value: Any) -> None:
    with path.open("w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True, default=str)
        handle.write("\n")


def _q(identifier: str) -> str:
    return '"' + str(identifier).replace('"', '""') + '"'


def _utc_now() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")
