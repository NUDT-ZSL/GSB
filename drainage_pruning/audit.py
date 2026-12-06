"""SQLite audit ledger for query decisions, scans, metrics, and comparisons."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS query_runs (
        query_id TEXT PRIMARY KEY,
        created_at TEXT NOT NULL,
        query_sql TEXT NOT NULL,
        window_start TEXT NOT NULL,
        window_end TEXT NOT NULL,
        station_list_empty INTEGER NOT NULL,
        stations_json TEXT NOT NULL,
        diagnostics_code TEXT NOT NULL,
        diagnostics_json TEXT NOT NULL,
        stats_json TEXT NOT NULL,
        consistency_json TEXT NOT NULL,
        benchmark_json TEXT NOT NULL,
        report_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS predicate_decisions (
        query_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        raw_text TEXT NOT NULL,
        kind TEXT NOT NULL,
        pushable INTEGER NOT NULL,
        block_reason TEXT,
        reason_code TEXT,
        blocking_detail TEXT,
        rewritten_expression TEXT,
        parameters_json TEXT NOT NULL,
        source TEXT NOT NULL,
        PRIMARY KEY (query_id, ordinal)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS partition_decisions (
        query_id TEXT NOT NULL,
        partition_id TEXT NOT NULL,
        station_id TEXT NOT NULL,
        partition_date TEXT NOT NULL,
        path TEXT NOT NULL,
        scanned INTEGER NOT NULL,
        exists_flag INTEGER NOT NULL,
        missing INTEGER NOT NULL,
        prune_reason TEXT,
        prune_basis_json TEXT NOT NULL,
        boundary_endpoints_json TEXT NOT NULL,
        input_rows INTEGER NOT NULL,
        filter_hit_rows INTEGER NOT NULL,
        output_rows INTEGER NOT NULL,
        all_rows_filtered INTEGER NOT NULL,
        PRIMARY KEY (query_id, partition_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS operator_metrics (
        query_id TEXT NOT NULL,
        partition_id TEXT NOT NULL,
        operator_id TEXT NOT NULL,
        operator_kind TEXT NOT NULL,
        predicate_ordinal INTEGER,
        input_rows INTEGER NOT NULL,
        filter_hit_rows INTEGER NOT NULL,
        output_rows INTEGER NOT NULL,
        details_json TEXT NOT NULL,
        PRIMARY KEY (query_id, partition_id, operator_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS boundary_hits (
        query_id TEXT NOT NULL,
        partition_id TEXT NOT NULL,
        endpoint TEXT NOT NULL,
        boundary_timestamp TEXT NOT NULL,
        PRIMARY KEY (query_id, partition_id, endpoint)
    )
    """,
)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _connect(path: str | Path) -> sqlite3.Connection:
    path_obj = Path(path)
    path_obj.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path_obj)
    connection.row_factory = sqlite3.Row
    return connection


def ensure_schema(path: str | Path) -> None:
    connection = _connect(path)
    try:
        for statement in SCHEMA_STATEMENTS:
            connection.execute(statement)
        connection.commit()
    finally:
        connection.close()


def save_query_report(path: str | Path, report: dict[str, Any]) -> None:
    ensure_schema(path)
    connection = _connect(path)
    query_id = report["query_id"]
    try:
        with connection:
            for table in (
                "operator_metrics",
                "boundary_hits",
                "partition_decisions",
                "predicate_decisions",
                "query_runs",
            ):
                connection.execute(f"DELETE FROM {table} WHERE query_id = ?", (query_id,))

            connection.execute(
                """
                INSERT INTO query_runs (
                    query_id, created_at, query_sql, window_start, window_end,
                    station_list_empty, stations_json, diagnostics_code,
                    diagnostics_json, stats_json, consistency_json,
                    benchmark_json, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    query_id,
                    report["created_at"],
                    report["query_sql"],
                    report["runtime"]["window_start"],
                    report["runtime"]["window_end"],
                    1 if report["runtime"]["station_list_empty"] else 0,
                    _json(report["runtime"]["station_ids"]),
                    report["diagnostics"]["code"],
                    _json(report["diagnostics"]),
                    _json(report["stats"]),
                    _json(report["consistency"]),
                    _json(report["benchmark"]),
                    _json(report),
                ),
            )

            for decision in report["predicates"]:
                connection.execute(
                    """
                    INSERT INTO predicate_decisions (
                        query_id, ordinal, raw_text, kind, pushable, block_reason,
                        reason_code, blocking_detail, rewritten_expression,
                        parameters_json, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        query_id,
                        decision["ordinal"],
                        decision["raw_text"],
                        decision["kind"],
                        1 if decision["pushable"] else 0,
                        decision["block_reason"],
                        decision["reason_code"],
                        decision["blocking_detail"],
                        decision["rewritten_expression"],
                        _json(decision["parameters"]),
                        decision["source"],
                    ),
                )

            for partition in report["partitions"]["all"]:
                connection.execute(
                    """
                    INSERT INTO partition_decisions (
                        query_id, partition_id, station_id, partition_date, path,
                        scanned, exists_flag, missing, prune_reason, prune_basis_json,
                        boundary_endpoints_json, input_rows, filter_hit_rows,
                        output_rows, all_rows_filtered
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        query_id,
                        partition["partition_id"],
                        partition["station_id"],
                        partition["partition_date"],
                        partition["path"],
                        1 if partition["scanned"] else 0,
                        1 if partition["exists"] else 0,
                        1 if partition["missing"] else 0,
                        partition["prune_reason"],
                        _json(partition["prune_basis"]),
                        _json(partition["boundary_endpoints"]),
                        partition["input_rows"],
                        partition["filter_hit_rows"],
                        partition["output_rows"],
                        1 if partition["all_rows_filtered"] else 0,
                    ),
                )

            for operator in report["operators"]:
                connection.execute(
                    """
                    INSERT INTO operator_metrics (
                        query_id, partition_id, operator_id, operator_kind,
                        predicate_ordinal, input_rows, filter_hit_rows,
                        output_rows, details_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        query_id,
                        operator["partition_id"],
                        operator["operator_id"],
                        operator["operator_kind"],
                        operator["predicate_ordinal"],
                        operator["input_rows"],
                        operator["filter_hit_rows"],
                        operator["output_rows"],
                        _json(operator["details"]),
                    ),
                )

            for hit in report["boundary_hits"]:
                connection.execute(
                    """
                    INSERT INTO boundary_hits (
                        query_id, partition_id, endpoint, boundary_timestamp
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (
                        query_id,
                        hit["partition_id"],
                        hit["endpoint"],
                        hit["boundary_timestamp"],
                    ),
                )
    finally:
        connection.close()


def load_query_report(path: str | Path, query_id: str) -> dict[str, Any]:
    ensure_schema(path)
    connection = _connect(path)
    try:
        run = connection.execute(
            "SELECT * FROM query_runs WHERE query_id = ?", (query_id,)
        ).fetchone()
        if run is None:
            raise KeyError(f"未找到查询标识: {query_id}")

        predicates = [
            {
                "ordinal": row["ordinal"],
                "raw_text": row["raw_text"],
                "kind": row["kind"],
                "pushable": bool(row["pushable"]),
                "block_reason": row["block_reason"],
                "reason_code": row["reason_code"],
                "blocking_detail": row["blocking_detail"],
                "rewritten_expression": row["rewritten_expression"],
                "parameters": json.loads(row["parameters_json"]),
                "source": row["source"],
            }
            for row in connection.execute(
                "SELECT * FROM predicate_decisions WHERE query_id = ? ORDER BY ordinal",
                (query_id,),
            )
        ]
        partitions = [
            {
                "partition_id": row["partition_id"],
                "station_id": row["station_id"],
                "partition_date": row["partition_date"],
                "path": row["path"],
                "scanned": bool(row["scanned"]),
                "exists": bool(row["exists_flag"]),
                "missing": bool(row["missing"]),
                "prune_reason": row["prune_reason"],
                "prune_basis": json.loads(row["prune_basis_json"]),
                "boundary_endpoints": json.loads(row["boundary_endpoints_json"]),
                "input_rows": row["input_rows"],
                "filter_hit_rows": row["filter_hit_rows"],
                "output_rows": row["output_rows"],
                "all_rows_filtered": bool(row["all_rows_filtered"]),
            }
            for row in connection.execute(
                "SELECT * FROM partition_decisions WHERE query_id = ? "
                "ORDER BY scanned DESC, partition_id",
                (query_id,),
            )
        ]
        operators = [
            {
                "partition_id": row["partition_id"],
                "operator_id": row["operator_id"],
                "operator_kind": row["operator_kind"],
                "predicate_ordinal": row["predicate_ordinal"],
                "input_rows": row["input_rows"],
                "filter_hit_rows": row["filter_hit_rows"],
                "output_rows": row["output_rows"],
                "details": json.loads(row["details_json"]),
            }
            for row in connection.execute(
                "SELECT * FROM operator_metrics WHERE query_id = ? "
                "ORDER BY partition_id, operator_id",
                (query_id,),
            )
        ]
        boundaries = [
            dict(row)
            for row in connection.execute(
                "SELECT partition_id, endpoint, boundary_timestamp "
                "FROM boundary_hits WHERE query_id = ? ORDER BY partition_id, endpoint",
                (query_id,),
            )
        ]
        report = json.loads(run["report_json"])
        report["replay"] = {
            "predicates": predicates,
            "partitions": partitions,
            "operators": operators,
            "boundary_hits": boundaries,
        }
        return report
    finally:
        connection.close()


def list_query_runs(path: str | Path, limit: int = 20) -> list[dict[str, Any]]:
    ensure_schema(path)
    connection = _connect(path)
    try:
        results: list[dict[str, Any]] = []
        for row in connection.execute(
            "SELECT query_id, created_at, diagnostics_code, stats_json, "
            "consistency_json FROM query_runs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ):
            results.append(
                {
                    "query_id": row["query_id"],
                    "created_at": row["created_at"],
                    "diagnostics_code": row["diagnostics_code"],
                    "stats": json.loads(row["stats_json"]),
                    "consistency": json.loads(row["consistency_json"]),
                }
            )
        return results
    finally:
        connection.close()

