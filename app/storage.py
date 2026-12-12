from __future__ import annotations

import json
import sqlite3
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable


SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    started_at REAL,
    finished_at REAL,
    current_time_s REAL,
    total_requests INTEGER NOT NULL DEFAULT 0,
    processed_requests INTEGER NOT NULL DEFAULT 0,
    concluded_requests INTEGER NOT NULL DEFAULT 0,
    failed_requests INTEGER NOT NULL DEFAULT 0,
    result_dir TEXT NOT NULL DEFAULT '',
    warnings_json TEXT NOT NULL DEFAULT '[]',
    error TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS requests (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    arrival_s REAL NOT NULL,
    deadline_s REAL NOT NULL,
    deadline_at_s REAL NOT NULL,
    source_index INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    PRIMARY KEY (run_id, request_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_requests_segment ON requests(run_id, segment_id, request_id);
CREATE INDEX IF NOT EXISTS idx_requests_state ON requests(run_id, state);

CREATE TABLE IF NOT EXISTS assignments (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    replica_id TEXT,
    artifact_id TEXT,
    artifact_version TEXT,
    status TEXT NOT NULL,
    reason_code TEXT,
    reason_detail TEXT,
    conclusion TEXT,
    reference_conclusion TEXT,
    reference_artifact_id TEXT,
    reference_artifact_version TEXT,
    inconsistent INTEGER NOT NULL DEFAULT 0,
    adopted_version TEXT,
    arrival_s REAL NOT NULL,
    deadline_s REAL NOT NULL,
    deadline_at_s REAL NOT NULL,
    queue_wait_s REAL NOT NULL DEFAULT 0,
    started_at_s REAL,
    completed_at_s REAL,
    within_deadline INTEGER NOT NULL DEFAULT 0,
    ready_at_s REAL,
    exit_at_s REAL,
    vram_mb REAL,
    swap_id TEXT,
    size_bytes INTEGER NOT NULL,
    PRIMARY KEY (run_id, request_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_assignments_segment ON assignments(run_id, segment_id, request_id);
CREATE INDEX IF NOT EXISTS idx_assignments_request ON assignments(run_id, request_id);
CREATE INDEX IF NOT EXISTS idx_assignments_artifact ON assignments(run_id, artifact_version, request_id);
CREATE INDEX IF NOT EXISTS idx_assignments_inconsistent ON assignments(run_id, inconsistent);

CREATE TABLE IF NOT EXISTS inconsistencies (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    replica_id TEXT,
    artifact_id TEXT,
    artifact_version TEXT,
    adopted_version TEXT,
    adopted_conclusion TEXT,
    reference_artifact_id TEXT,
    reference_artifact_version TEXT,
    reference_conclusion TEXT,
    swap_id TEXT,
    PRIMARY KEY (run_id, request_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_inconsistencies_segment ON inconsistencies(run_id, segment_id, request_id);

CREATE TABLE IF NOT EXISTS swaps (
    run_id TEXT NOT NULL,
    swap_id TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    old_artifact_id TEXT,
    new_artifact_id TEXT,
    start_s REAL NOT NULL,
    end_s REAL NOT NULL,
    serviceable INTEGER NOT NULL,
    reason_code TEXT,
    reason_detail TEXT,
    first_request_at_s REAL,
    first_request_id TEXT,
    ready_gap_s REAL,
    within_1_5s INTEGER,
    requests_during_window INTEGER NOT NULL DEFAULT 0,
    requests_after_activation INTEGER NOT NULL DEFAULT 0,
    retry_recovered INTEGER NOT NULL DEFAULT 0,
    vram_mb REAL,
    vram_budget_mb REAL,
    PRIMARY KEY (run_id, swap_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS artifacts (
    run_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    version TEXT NOT NULL,
    size_bytes INTEGER NOT NULL,
    vram_mb REAL NOT NULL,
    expected_shards INTEGER NOT NULL,
    available_shards INTEGER NOT NULL,
    checksum_expected TEXT,
    checksum_actual TEXT,
    serviceable INTEGER NOT NULL,
    reason_code TEXT,
    reason_detail TEXT,
    PRIMARY KEY (run_id, artifact_id)
);

CREATE TABLE IF NOT EXISTS replicas (
    run_id TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    resource_pool TEXT NOT NULL,
    vram_budget_mb REAL NOT NULL,
    max_concurrency INTEGER NOT NULL,
    PRIMARY KEY (run_id, replica_id)
);

CREATE TABLE IF NOT EXISTS metrics (
    run_id TEXT PRIMARY KEY,
    metrics_json TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path), timeout=60.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=60000")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-65536")
    return conn


def init_db(db_path: str | Path) -> None:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(db_path)
    try:
        conn.executescript(SCHEMA)
        columns = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(swaps)").fetchall()
        }
        if "retry_recovered" not in columns:
            conn.execute(
                "ALTER TABLE swaps ADD COLUMN retry_recovered INTEGER NOT NULL DEFAULT 0"
            )
        conn.commit()
    finally:
        conn.close()


def create_run(
    conn: sqlite3.Connection,
    run_id: str,
    total_requests: int,
    result_dir: str,
    warnings: list[str],
) -> None:
    now = time.time()
    conn.execute(
        """
        INSERT INTO runs(
            run_id, status, created_at, updated_at, current_time_s, total_requests,
            result_dir, warnings_json
        ) VALUES (?, 'queued', ?, ?, NULL, ?, ?, ?)
        """,
        (run_id, now, now, total_requests, result_dir, json.dumps(warnings, ensure_ascii=False)),
    )
    conn.commit()


def insert_artifacts(conn: sqlite3.Connection, run_id: str, artifacts: Iterable[Any]) -> None:
    rows = []
    for artifact in artifacts:
        rows.append((
            run_id,
            artifact.artifact_id,
            artifact.version,
            artifact.size_bytes,
            artifact.vram_mb,
            artifact.expected_shards,
            artifact.available_shards,
            artifact.checksum_expected,
            artifact.checksum_actual,
            int(artifact.serviceable),
            artifact.reason_code,
            artifact.reason_detail,
        ))
    conn.executemany(
        """
        INSERT OR REPLACE INTO artifacts(
            run_id, artifact_id, version, size_bytes, vram_mb, expected_shards,
            available_shards, checksum_expected, checksum_actual, serviceable,
            reason_code, reason_detail
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def insert_replicas(conn: sqlite3.Connection, run_id: str, replicas: Iterable[Any]) -> None:
    rows = [
        (
            run_id,
            replica.replica_id,
            replica.resource_pool,
            replica.vram_budget_mb,
            replica.max_concurrency,
        )
        for replica in replicas
    ]
    conn.executemany(
        """
        INSERT OR REPLACE INTO replicas(
            run_id, replica_id, resource_pool, vram_budget_mb, max_concurrency
        ) VALUES (?, ?, ?, ?, ?)
        """,
        rows,
    )


def insert_requests(conn: sqlite3.Connection, run_id: str, requests: Iterable[Any]) -> None:
    rows = (
        (
            run_id,
            request.request_id,
            request.segment_id,
            request.terminal_id,
            request.size_bytes,
            request.arrival_s,
            request.deadline_s,
            request.deadline_at_s,
            request.source_index,
        )
        for request in requests
    )
    conn.executemany(
        """
        INSERT INTO requests(
            run_id, request_id, segment_id, terminal_id, size_bytes, arrival_s,
            deadline_s, deadline_at_s, source_index, state
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending')
        """,
        rows,
    )


def insert_assignment_batch(conn: sqlite3.Connection, run_id: str, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    assignment_rows = []
    inconsistency_rows = []
    state_rows = []
    for row in rows:
        assignment_rows.append((
            run_id,
            row["request_id"],
            row["segment_id"],
            row["terminal_id"],
            row.get("replica_id"),
            row.get("artifact_id"),
            row.get("artifact_version"),
            row["status"],
            row.get("reason_code"),
            row.get("reason_detail"),
            row.get("conclusion"),
            row.get("reference_conclusion"),
            row.get("reference_artifact_id"),
            row.get("reference_artifact_version"),
            int(bool(row.get("inconsistent"))),
            row.get("adopted_version"),
            row["arrival_s"],
            row["deadline_s"],
            row["deadline_at_s"],
            row.get("queue_wait_s", 0.0),
            row.get("started_at_s"),
            row.get("completed_at_s"),
            int(bool(row.get("within_deadline"))),
            row.get("ready_at_s"),
            row.get("exit_at_s"),
            row.get("vram_mb"),
            row.get("swap_id"),
            row["size_bytes"],
        ))
        state_rows.append((row["status"], run_id, row["request_id"]))
        if row.get("inconsistent"):
            inconsistency_rows.append((
                run_id,
                row["request_id"],
                row["segment_id"],
                row.get("replica_id"),
                row.get("artifact_id"),
                row.get("artifact_version"),
                row.get("adopted_version"),
                row.get("conclusion"),
                row.get("reference_artifact_id"),
                row.get("reference_artifact_version"),
                row.get("reference_conclusion"),
                row.get("swap_id"),
            ))
    conn.executemany(
        """
        INSERT INTO assignments(
            run_id, request_id, segment_id, terminal_id, replica_id, artifact_id,
            artifact_version, status, reason_code, reason_detail, conclusion,
            reference_conclusion, reference_artifact_id, reference_artifact_version,
            inconsistent, adopted_version, arrival_s, deadline_s, deadline_at_s,
            queue_wait_s, started_at_s, completed_at_s, within_deadline, ready_at_s,
            exit_at_s, vram_mb, swap_id, size_bytes
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        assignment_rows,
    )
    conn.executemany(
        "UPDATE requests SET state=? WHERE run_id=? AND request_id=?",
        state_rows,
    )
    if inconsistency_rows:
        conn.executemany(
            """
            INSERT OR REPLACE INTO inconsistencies(
                run_id, request_id, segment_id, replica_id, artifact_id,
                artifact_version, adopted_version, adopted_conclusion,
                reference_artifact_id, reference_artifact_version,
                reference_conclusion, swap_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            inconsistency_rows,
        )


def update_progress(
    conn: sqlite3.Connection,
    run_id: str,
    current_time_s: float | None,
    processed: int,
    concluded: int,
    failed: int,
    commit: bool = False,
) -> None:
    conn.execute(
        """
        UPDATE runs SET
            updated_at=?, current_time_s=?, processed_requests=?,
            concluded_requests=?, failed_requests=?
        WHERE run_id=?
        """,
        (time.time(), current_time_s, processed, concluded, failed, run_id),
    )
    if commit:
        conn.commit()


def set_run_status(
    conn: sqlite3.Connection,
    run_id: str,
    status: str,
    error: str = "",
) -> None:
    now = time.time()
    started = now if status == "running" else None
    finished = now if status in {"completed", "failed"} else None
    conn.execute(
        """
        UPDATE runs SET
            status=?, updated_at=?, error=?,
            started_at=COALESCE(started_at, ?),
            finished_at=CASE WHEN ? IS NULL THEN finished_at ELSE ? END
        WHERE run_id=?
        """,
        (status, now, error, started, finished, finished, run_id),
    )
    conn.commit()


def insert_swaps(conn: sqlite3.Connection, run_id: str, swaps: Iterable[Any], artifacts_by_id: dict[str, Any]) -> None:
    rows = []
    for swap in swaps:
        artifact = artifacts_by_id.get(swap.new_artifact_id)
        gap = None
        within = None
        if swap.serviceable and swap.first_request_at_s is not None:
            gap = max(0.0, swap.first_request_at_s - swap.end_s)
            within = int(gap <= 1.5 + 1e-9)
        rows.append((
            run_id,
            swap.swap_id,
            swap.replica_id,
            swap.old_artifact_id,
            swap.new_artifact_id,
            swap.start_s,
            swap.end_s,
            int(swap.serviceable),
            swap.reason_code,
            swap.reason_detail,
            swap.first_request_at_s,
            swap.first_request_id,
            gap,
            within,
            swap.requests_during_window,
            swap.requests_after_activation,
            int(swap.retry_recovered),
            artifact.vram_mb if artifact else None,
            None,
        ))
    conn.executemany(
        """
        INSERT OR REPLACE INTO swaps(
            run_id, swap_id, replica_id, old_artifact_id, new_artifact_id,
            start_s, end_s, serviceable, reason_code, reason_detail,
            first_request_at_s, first_request_id, ready_gap_s, within_1_5s,
            requests_during_window, requests_after_activation, retry_recovered,
            vram_mb, vram_budget_mb
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )


def update_swap_budget(conn: sqlite3.Connection, run_id: str) -> None:
    conn.execute(
        """
        UPDATE swaps
        SET vram_budget_mb=(
            SELECT r.vram_budget_mb FROM replicas r
            WHERE r.run_id=swaps.run_id AND r.replica_id=swaps.replica_id
        )
        WHERE run_id=?
        """,
        (run_id,),
    )


def store_metrics(conn: sqlite3.Connection, run_id: str, metrics: dict[str, Any]) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO metrics(run_id, metrics_json, updated_at) VALUES (?, ?, ?)",
        (run_id, json.dumps(metrics, ensure_ascii=False), time.time()),
    )


def run_row(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["warnings"] = json.loads(result.pop("warnings_json", "[]"))
    return result


def metrics_row(conn: sqlite3.Connection, run_id: str) -> dict[str, Any] | None:
    row = conn.execute("SELECT metrics_json FROM metrics WHERE run_id=?", (run_id,)).fetchone()
    return json.loads(row["metrics_json"]) if row else None


def _paged(
    conn: sqlite3.Connection,
    sql: str,
    params: list[Any],
    limit: int,
    offset: int,
) -> list[dict[str, Any]]:
    rows = conn.execute(sql + " LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
    return [dict(row) for row in rows]


def query_assignments(
    conn: sqlite3.Connection,
    run_id: str,
    segment_id: str | None = None,
    request_id: str | None = None,
    artifact_version: str | None = None,
    status: str | None = None,
    limit: int = 1000,
    offset: int = 0,
) -> list[dict[str, Any]]:
    clauses = ["run_id=?"]
    params: list[Any] = [run_id]
    if segment_id is not None:
        clauses.append("segment_id=?")
        params.append(segment_id)
    if request_id is not None:
        clauses.append("request_id=?")
        params.append(request_id)
    if artifact_version is not None:
        clauses.append("(artifact_version=? OR adopted_version=?)")
        params.extend([artifact_version, artifact_version])
    if status is not None:
        clauses.append("status=?")
        params.append(status)
    sql = "SELECT * FROM assignments WHERE " + " AND ".join(clauses) + " ORDER BY arrival_s, request_id"
    rows = _paged(conn, sql, params, min(limit, 10000), max(0, offset))
    for row in rows:
        row["inconsistent"] = bool(row["inconsistent"])
        row["within_deadline"] = bool(row["within_deadline"])
    return rows


def query_inconsistencies(
    conn: sqlite3.Connection,
    run_id: str,
    segment_id: str | None = None,
    limit: int = 1000,
    offset: int = 0,
) -> list[dict[str, Any]]:
    clauses = ["run_id=?"]
    params: list[Any] = [run_id]
    if segment_id is not None:
        clauses.append("segment_id=?")
        params.append(segment_id)
    sql = (
        "SELECT * FROM inconsistencies WHERE "
        + " AND ".join(clauses)
        + " ORDER BY segment_id, request_id"
    )
    return _paged(conn, sql, params, min(limit, 10000), max(0, offset))


def query_swaps(conn: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM swaps WHERE run_id=? ORDER BY start_s, replica_id, swap_id",
        (run_id,),
    ).fetchall()
    result = [dict(row) for row in rows]
    for row in result:
        row["serviceable"] = bool(row["serviceable"])
        row["within_1_5s"] = None if row["within_1_5s"] is None else bool(row["within_1_5s"])
        row["retry_recovered"] = bool(row.get("retry_recovered", 0))
    return result


def segment_summaries(
    conn: sqlite3.Connection,
    run_id: str,
    segment_id: str | None = None,
    include_request_ids: bool = True,
) -> list[dict[str, Any]]:
    where = "WHERE run_id=?"
    params: list[Any] = [run_id]
    if segment_id is not None:
        where += " AND segment_id=?"
        params.append(segment_id)
    base_rows = conn.execute(
        f"""
        SELECT
            segment_id,
            COUNT(*) AS total_fragments,
            SUM(CASE WHEN state='concluded' THEN 1 ELSE 0 END) AS parsed_count,
            SUM(CASE WHEN state='pending' THEN 1 ELSE 0 END) AS pending_count,
            SUM(CASE WHEN state='failed' THEN 1 ELSE 0 END) AS failed_count,
            MIN(arrival_s) AS first_arrival_s,
            MAX(arrival_s) AS last_arrival_s,
            MAX(deadline_at_s) AS last_deadline_at_s
        FROM requests
        {where}
        GROUP BY segment_id
        ORDER BY segment_id
        """,
        params,
    ).fetchall()
    if not base_rows:
        return []

    assignment_where = "run_id=?"
    assignment_params: list[Any] = [run_id]
    if segment_id is not None:
        assignment_where += " AND segment_id=?"
        assignment_params.append(segment_id)
    version_rows = conn.execute(
        f"""
        SELECT segment_id, artifact_version, COUNT(*) AS count
        FROM assignments
        WHERE {assignment_where} AND status='concluded'
        GROUP BY segment_id, artifact_version
        """,
        assignment_params,
    ).fetchall()
    conclusion_rows = conn.execute(
        f"""
        SELECT segment_id, conclusion, COUNT(*) AS count
        FROM assignments
        WHERE {assignment_where} AND status='concluded'
        GROUP BY segment_id, conclusion
        """,
        assignment_params,
    ).fetchall()
    inconsistent_rows = conn.execute(
        f"""
        SELECT segment_id, request_id
        FROM assignments
        WHERE {assignment_where} AND inconsistent=1
        ORDER BY segment_id, request_id
        """,
        assignment_params,
    ).fetchall()

    versions_by_segment: dict[str, dict[str, int]] = defaultdict(dict)
    for row in version_rows:
        versions_by_segment[row["segment_id"]][row["artifact_version"] or ""] = row["count"]
    conclusions_by_segment: dict[str, dict[str, int]] = defaultdict(dict)
    for row in conclusion_rows:
        conclusions_by_segment[row["segment_id"]][row["conclusion"] or ""] = row["count"]
    inconsistent_by_segment: dict[str, list[str]] = defaultdict(list)
    for row in inconsistent_rows:
        inconsistent_by_segment[row["segment_id"]].append(row["request_id"])

    result: list[dict[str, Any]] = []
    for row in base_rows:
        segment = row["segment_id"]
        total = row["total_fragments"]
        parsed = row["parsed_count"] or 0
        failed = row["failed_count"] or 0
        pending = row["pending_count"] or 0
        versions = dict(versions_by_segment.get(segment, {}))
        conclusions = dict(conclusions_by_segment.get(segment, {}))
        adopted_version = _dominant_key(versions)
        adopted_conclusion = _dominant_key(conclusions)
        inconsistency_ids = inconsistent_by_segment.get(segment, [])
        credible = len(inconsistency_ids) == 0
        item = {
            "segment_id": segment,
            "total_fragments": total,
            "parsed_count": parsed,
            "pending_count": pending,
            "unresolved_count": total - parsed,
            "failed_count": failed,
            "inconsistent_count": len(inconsistency_ids),
            "credible": credible,
            "credible_mark": credible,
            "dispatch_ready": credible and pending == 0 and failed == 0 and parsed > 0,
            "adopted_version": adopted_version,
            "version": adopted_version,
            "adopted_conclusion": adopted_conclusion,
            "conclusion_category": adopted_conclusion,
            "artifact_version_counts": versions,
            "conclusion_counts": conclusions,
            "first_arrival_s": row["first_arrival_s"],
            "last_arrival_s": row["last_arrival_s"],
            "last_deadline_at_s": row["last_deadline_at_s"],
        }
        if include_request_ids:
            item["inconsistent_request_ids"] = inconsistency_ids
        result.append(item)
    return result


def _dominant_key(counts: dict[str, int]) -> str | None:
    if not counts:
        return None
    return sorted(counts.items(), key=lambda item: (-item[1], item[0]))[0][0]


def assignment_stats(conn: sqlite3.Connection, run_id: str) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT
            COUNT(*) AS assignments,
            COUNT(DISTINCT request_id) AS unique_requests,
            SUM(CASE WHEN status='concluded' THEN 1 ELSE 0 END) AS concluded,
            SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
            SUM(CASE WHEN inconsistent=1 THEN 1 ELSE 0 END) AS inconsistent,
            SUM(CASE WHEN status='concluded' AND within_deadline=0 THEN 1 ELSE 0 END) AS deadline_misses
        FROM assignments WHERE run_id=?
        """,
        (run_id,),
    ).fetchone()
    return dict(row)


def fetch_all_assignments(conn: sqlite3.Connection, run_id: str):
    cursor = conn.execute(
        "SELECT * FROM assignments WHERE run_id=? ORDER BY arrival_s, request_id",
        (run_id,),
    )
    for row in cursor:
        item = dict(row)
        item["inconsistent"] = bool(item["inconsistent"])
        item["within_deadline"] = bool(item["within_deadline"])
        yield item


def fetch_all_inconsistencies(conn: sqlite3.Connection, run_id: str):
    cursor = conn.execute(
        "SELECT * FROM inconsistencies WHERE run_id=? ORDER BY segment_id, request_id",
        (run_id,),
    )
    for row in cursor:
        yield dict(row)
