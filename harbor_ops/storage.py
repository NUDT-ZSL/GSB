from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .engine import _aggregate, _diff_values


SCHEMA_STATEMENTS = (
    """
    CREATE TABLE IF NOT EXISTS run_metadata (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS terminal_assignments (
        terminal_id TEXT PRIMARY KEY,
        area_id TEXT,
        terminal_type TEXT,
        valid INTEGER NOT NULL,
        excluded_from_latency INTEGER NOT NULL,
        payload_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS terminal_errors (
        error_no INTEGER NOT NULL,
        terminal_id TEXT NOT NULL,
        code TEXT NOT NULL,
        field_path TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        PRIMARY KEY (error_no)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS requests (
        request_id TEXT PRIMARY KEY,
        terminal_id TEXT,
        area_id TEXT,
        terminal_type TEXT,
        submitted_ms INTEGER NOT NULL,
        deadline_ms REAL NOT NULL,
        result_status TEXT NOT NULL,
        attribution TEXT NOT NULL,
        error_code TEXT NOT NULL,
        sla_met INTEGER NOT NULL,
        exceeds_limit INTEGER NOT NULL,
        result_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS request_matches (
        request_id TEXT PRIMARY KEY,
        source_subnet_id TEXT,
        source_prefix_length INTEGER,
        destination_subnet_id TEXT,
        destination_prefix_length INTEGER,
        next_hop TEXT,
        match_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS segments (
        request_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        link_id TEXT NOT NULL,
        segment_id TEXT,
        state_at_request TEXT NOT NULL,
        available INTEGER NOT NULL,
        queue_ms REAL,
        transmission_ms REAL,
        propagation_ms REAL,
        segment_total_ms REAL,
        detail_json TEXT NOT NULL,
        PRIMARY KEY (request_id, ordinal)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS attributions (
        request_id TEXT PRIMARY KEY,
        attribution TEXT NOT NULL,
        error_code TEXT NOT NULL,
        message TEXT NOT NULL,
        evidence_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS aggregates (
        scope TEXT NOT NULL,
        key_json TEXT NOT NULL,
        request_count INTEGER NOT NULL,
        pass_count INTEGER NOT NULL,
        pass_rate REAL NOT NULL,
        attribution_json TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        PRIMARY KEY (scope, key_json)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS consistency (
        singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
        consistent INTEGER NOT NULL,
        report_json TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_requests_terminal ON requests(terminal_id, submitted_ms)",
    "CREATE INDEX IF NOT EXISTS idx_requests_area ON requests(area_id, submitted_ms)",
    "CREATE INDEX IF NOT EXISTS idx_requests_time ON requests(submitted_ms)",
    "CREATE INDEX IF NOT EXISTS idx_segments_link ON segments(link_id)",
)


TABLES_IN_DELETE_ORDER = (
    "segments",
    "attributions",
    "request_matches",
    "requests",
    "terminal_errors",
    "terminal_assignments",
    "aggregates",
    "consistency",
    "run_metadata",
)


def _json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _fetch_results(
    connection: sqlite3.Connection,
    *,
    terminal_id: str | None = None,
    area_id: str | None = None,
    from_ms: int | None = None,
    to_ms: int | None = None,
    request_id: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if terminal_id is not None:
        clauses.append("terminal_id = ?")
        params.append(terminal_id)
    if area_id is not None:
        clauses.append("area_id = ?")
        params.append(area_id)
    if from_ms is not None:
        clauses.append("submitted_ms >= ?")
        params.append(from_ms)
    if to_ms is not None:
        clauses.append("submitted_ms < ?")
        params.append(to_ms)
    if request_id is not None:
        clauses.append("request_id = ?")
        params.append(request_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    rows = connection.execute(
        "SELECT result_json FROM requests"
        + where
        + " ORDER BY submitted_ms, request_id",
        params,
    ).fetchall()
    return [json.loads(row[0]) for row in rows]


def query_database(
    path: str | Path,
    *,
    terminal_id: str | None = None,
    area_id: str | None = None,
    from_ms: int | None = None,
    to_ms: int | None = None,
    request_id: str | None = None,
) -> dict[str, Any]:
    db_path = Path(path).resolve()
    if not db_path.exists():
        raise FileNotFoundError(f"database not found: {db_path}")
    uri = f"file:{quote(db_path.as_posix(), safe='/')}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only = ON")
        results = _fetch_results(
            connection,
            terminal_id=terminal_id,
            area_id=area_id,
            from_ms=from_ms,
            to_ms=to_ms,
            request_id=request_id,
        )
        terminal_assignments: list[dict[str, Any]] = []
        if terminal_id is not None:
            rows = connection.execute(
                "SELECT payload_json FROM terminal_assignments "
                "WHERE terminal_id = ? ORDER BY terminal_id",
                (terminal_id,),
            ).fetchall()
            terminal_assignments = [json.loads(row[0]) for row in rows]
        metadata_rows = connection.execute(
            "SELECT key, value_json FROM run_metadata ORDER BY key"
        ).fetchall()
        metadata = {
            row["key"]: json.loads(row["value_json"]) for row in metadata_rows
        }
    finally:
        connection.close()
    result_map = {result["request_id"]: result for result in results}
    return {
        "source": "sqlite3-read-only",
        "database": str(db_path),
        "filters": {
            "terminal_id": terminal_id,
            "area_id": area_id,
            "from_ms": from_ms,
            "to_ms": to_ms,
            "time_window": "[from_ms, to_ms)" if from_ms is not None or to_ms is not None else None,
            "request_id": request_id,
        },
        "run_metadata": metadata,
        "terminal_assignments": terminal_assignments,
        "request_count": len(results),
        "results": results,
        "aggregates": _aggregate(result_map),
    }


def write_database(path: str | Path, report: dict[str, Any]) -> dict[str, Any]:
    db_path = Path(path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        for statement in SCHEMA_STATEMENTS:
            connection.execute(statement)
        for table in TABLES_IN_DELETE_ORDER:
            connection.execute(f"DELETE FROM {table}")

        metadata = {
            "project_id": report["project"].get("project_id"),
            "project_seed": report["project"].get("seed"),
            "project_fingerprint": report["project"].get("fingerprint"),
            "schema_version": report.get("schema_version"),
            "policy_version": report.get("policy_version"),
            "write_transaction": "single BEGIN IMMEDIATE / COMMIT",
            "write_transaction_count": 1,
            "result_source": "in-memory full replay",
        }
        connection.executemany(
            "INSERT INTO run_metadata(key, value_json) VALUES (?, ?)",
            [(key, _json(value)) for key, value in sorted(metadata.items())],
        )

        assignments = report["terminal_assignments"]
        connection.executemany(
            """
            INSERT INTO terminal_assignments(
                terminal_id, area_id, terminal_type, valid,
                excluded_from_latency, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    item["terminal_id"],
                    item.get("area_id"),
                    item.get("terminal_type"),
                    int(item["valid"]),
                    int(item["excluded_from_latency"]),
                    _json(item),
                )
                for item in assignments
            ],
        )
        connection.executemany(
            """
            INSERT INTO terminal_errors(
                error_no, terminal_id, code, field_path, payload_json
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    index,
                    item["terminal_id"],
                    item["code"],
                    item["field_path"],
                    _json(item),
                )
                for index, item in enumerate(report["terminal_errors"], start=1)
            ],
        )

        request_rows = []
        match_rows = []
        attribution_rows = []
        segment_rows = []
        for result in report["requests"]:
            cause = result["primary_cause"]
            request_rows.append(
                (
                    result["request_id"],
                    result.get("terminal_id"),
                    result.get("area_id"),
                    result.get("terminal_type"),
                    result["submitted_ms"],
                    result["deadline_ms"],
                    result["result_status"],
                    result["attribution"],
                    cause["error_code"],
                    int(result["sla_met"]),
                    int(result["exceeds_limit"]),
                    _json(result),
                )
            )
            match = result["match"]
            match_rows.append(
                (
                    result["request_id"],
                    match["source"].get("matched_subnet_id"),
                    match["source"].get("matched_prefix_length"),
                    match["destination"].get("matched_subnet_id"),
                    match["destination"].get("matched_prefix_length"),
                    match.get("selected_next_hop"),
                    _json(match),
                )
            )
            attribution_rows.append(
                (
                    result["request_id"],
                    result["attribution"],
                    cause["error_code"],
                    cause["message"],
                    _json(cause.get("evidence", {})),
                )
            )
            for segment in result.get("segments", []):
                segment_rows.append(
                    (
                        result["request_id"],
                        segment["ordinal"],
                        segment["link_id"],
                        segment.get("segment_id"),
                        segment.get("state_at_request", "unknown"),
                        int(bool(segment.get("available"))),
                        segment.get("queue_ms"),
                        segment.get("transmission_ms"),
                        segment.get("propagation_ms"),
                        segment.get("segment_total_ms"),
                        _json(segment),
                    )
                )
        connection.executemany(
            """
            INSERT INTO requests(
                request_id, terminal_id, area_id, terminal_type,
                submitted_ms, deadline_ms, result_status, attribution,
                error_code, sla_met, exceeds_limit, result_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            request_rows,
        )
        connection.executemany(
            """
            INSERT INTO request_matches(
                request_id, source_subnet_id, source_prefix_length,
                destination_subnet_id, destination_prefix_length,
                next_hop, match_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            match_rows,
        )
        connection.executemany(
            """
            INSERT INTO attributions(
                request_id, attribution, error_code, message, evidence_json
            ) VALUES (?, ?, ?, ?, ?)
            """,
            attribution_rows,
        )
        connection.executemany(
            """
            INSERT INTO segments(
                request_id, ordinal, link_id, segment_id, state_at_request,
                available, queue_ms, transmission_ms, propagation_ms,
                segment_total_ms, detail_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            segment_rows,
        )

        aggregate_rows = []
        for cell in report["aggregates"]["by_area_terminal_type"]:
            key = f"{cell['area_id']}/{cell['terminal_type']}"
            aggregate_rows.append(
                (
                    "area_terminal_type",
                    _json(
                        {
                            "area_id": cell["area_id"],
                            "terminal_type": cell["terminal_type"],
                        }
                    ),
                    cell["request_count"],
                    cell["pass_count"],
                    cell["pass_rate"],
                    _json(cell["attribution_counts"]),
                    _json(cell),
                )
            )
        for cell in report["aggregates"]["by_area"]:
            aggregate_rows.append(
                (
                    "area",
                    _json({"area_id": cell["area_id"]}),
                    cell["request_count"],
                    cell["pass_count"],
                    cell["pass_rate"],
                    _json(cell["attribution_counts"]),
                    _json(cell),
                )
            )
        totals = report["aggregates"]["totals"]
        aggregate_rows.append(
            (
                "total",
                _json({"scope": "all"}),
                totals["request_count"],
                totals["pass_count"],
                totals["pass_rate"],
                _json(totals["attribution_counts"]),
                _json(totals),
            )
        )
        connection.executemany(
            """
            INSERT INTO aggregates(
                scope, key_json, request_count, pass_count,
                pass_rate, attribution_json, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            aggregate_rows,
        )
        connection.execute(
            """
            INSERT INTO consistency(singleton_id, consistent, report_json)
            VALUES (1, ?, ?)
            """,
            (
                int(report["incremental_consistency"]["consistent"]),
                _json(
                    {
                        "incremental_consistency": report[
                            "incremental_consistency"
                        ],
                        "reconciliation": report["reconciliation"],
                    }
                ),
            ),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
    return {
        "path": str(db_path.resolve()),
        "transaction": "single BEGIN IMMEDIATE / COMMIT",
        "transaction_count": 1,
    }


def verify_database(
    path: str | Path, report: dict[str, Any]
) -> dict[str, Any]:
    db_path = Path(path).resolve()
    uri = f"file:{quote(db_path.as_posix(), safe='/')}?mode=ro"
    connection = sqlite3.connect(uri, uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only = ON")
        stored_results = _fetch_results(connection)
        memory_results = report["requests"]
        memory_map = {
            result["request_id"]: result for result in memory_results
        }
        stored_map = {
            result["request_id"]: result for result in stored_results
        }
        differences: list[dict[str, Any]] = []
        for request_id in sorted(set(memory_map) | set(stored_map)):
            if request_id not in memory_map:
                differences.append(
                    {"request_id": request_id, "fields": ["extra database row"]}
                )
            elif request_id not in stored_map:
                differences.append(
                    {"request_id": request_id, "fields": ["missing database row"]}
                )
            else:
                fields = _diff_values(
                    memory_map[request_id], stored_map[request_id]
                )
                if fields:
                    differences.append(
                        {"request_id": request_id, "fields": fields}
                    )
        segment_rows = connection.execute(
            "SELECT request_id, ordinal, detail_json FROM segments "
            "ORDER BY request_id, ordinal"
        ).fetchall()
        memory_segments = []
        for result in memory_results:
            for segment in result.get("segments", []):
                memory_segments.append(
                    (
                        result["request_id"],
                        segment["ordinal"],
                        segment,
                    )
                )
        memory_segments.sort(key=lambda item: (item[0], item[1]))
        segment_differences = []
        if len(segment_rows) != len(memory_segments):
            segment_differences.append(
                f"segment row count {len(segment_rows)} != {len(memory_segments)}"
            )
        else:
            for row, memory_segment in zip(segment_rows, memory_segments):
                stored_segment = json.loads(row["detail_json"])
                if (
                    row["request_id"] != memory_segment[0]
                    or row["ordinal"] != memory_segment[1]
                    or stored_segment != memory_segment[2]
                ):
                    segment_differences.append(
                        f"{memory_segment[0]} segment {memory_segment[1]} differs"
                    )
        stored_aggregate_rows = connection.execute(
            "SELECT scope, key_json, payload_json FROM aggregates "
            "ORDER BY scope, key_json"
        ).fetchall()
        stored_aggregates = {}
        for row in stored_aggregate_rows:
            item = json.loads(row["payload_json"])
            if row["scope"] == "area_terminal_type":
                key = (row["scope"], item["area_id"], item["terminal_type"])
            elif row["scope"] == "area":
                key = (row["scope"], item["area_id"], None)
            else:
                key = (row["scope"], None, None)
            stored_aggregates[key] = item
        memory_aggregates = {}
        for item in report["aggregates"]["by_area_terminal_type"]:
            memory_aggregates[
                ("area_terminal_type", item["area_id"], item["terminal_type"])
            ] = item
        for item in report["aggregates"]["by_area"]:
            memory_aggregates[("area", item["area_id"], None)] = item
        memory_aggregates[("total", None, None)] = report["aggregates"]["totals"]
        aggregate_consistent = stored_aggregates == memory_aggregates
        assignment_rows = connection.execute(
            "SELECT payload_json FROM terminal_assignments ORDER BY terminal_id"
        ).fetchall()
        stored_assignments = {
            item["terminal_id"]: item
            for item in (
                json.loads(row["payload_json"]) for row in assignment_rows
            )
        }
        memory_assignments = {
            item["terminal_id"]: item
            for item in report["terminal_assignments"]
        }
        assignment_consistent = stored_assignments == memory_assignments
        match_rows = connection.execute(
            "SELECT request_id, match_json FROM request_matches "
            "ORDER BY request_id"
        ).fetchall()
        stored_matches = {
            row["request_id"]: json.loads(row["match_json"])
            for row in match_rows
        }
        memory_matches = {
            result["request_id"]: result["match"]
            for result in memory_results
        }
        match_consistent = stored_matches == memory_matches
        attribution_rows = connection.execute(
            "SELECT request_id, attribution, error_code, message, "
            "evidence_json FROM attributions ORDER BY request_id"
        ).fetchall()
        stored_attributions = {
            row["request_id"]: {
                "attribution": row["attribution"],
                "error_code": row["error_code"],
                "message": row["message"],
                "evidence": json.loads(row["evidence_json"]),
            }
            for row in attribution_rows
        }
        memory_attributions = {
            result["request_id"]: {
                "attribution": result["attribution"],
                "error_code": result["primary_cause"]["error_code"],
                "message": result["primary_cause"]["message"],
                "evidence": result["primary_cause"].get("evidence", {}),
            }
            for result in memory_results
        }
        attribution_consistent = stored_attributions == memory_attributions
        terminal_error_rows = connection.execute(
            "SELECT payload_json FROM terminal_errors ORDER BY error_no"
        ).fetchall()
        stored_terminal_errors = [
            json.loads(row["payload_json"]) for row in terminal_error_rows
        ]
        terminal_error_consistent = (
            stored_terminal_errors == report["terminal_errors"]
        )
    finally:
        connection.close()
    return {
        "read_only_uri": uri,
        "request_count": len(stored_results),
        "request_rows_consistent": not differences,
        "request_differences": differences,
        "segment_row_count": len(segment_rows),
        "segment_rows_consistent": not segment_differences,
        "segment_differences": segment_differences,
        "aggregate_consistent": aggregate_consistent,
        "match_consistent": match_consistent,
        "attribution_consistent": attribution_consistent,
        "terminal_assignment_consistent": assignment_consistent,
        "terminal_error_consistent": terminal_error_consistent,
        "ok": (
            not differences
            and not segment_differences
            and aggregate_consistent
            and match_consistent
            and attribution_consistent
            and assignment_consistent
            and terminal_error_consistent
        ),
    }
