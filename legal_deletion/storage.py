"""SQLite ledger schema and persistence helpers."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .util import canonical_json, write_json


SCHEMA_VERSION = "1"


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = str(db_path)
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=30, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = DELETE")
    connection.execute("PRAGMA synchronous = FULL")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


_TABLE_DDLS = [
    """
    CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE documents (
        object_id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        kind TEXT NOT NULL,
        declared_current_version_id TEXT,
        head_version_id TEXT,
        status TEXT NOT NULL CHECK (status IN ('active', 'invalid')),
        error_code INTEGER,
        rejection_json TEXT
    )
    """,
    """
    CREATE TABLE versions (
        version_id TEXT PRIMARY KEY,
        object_id TEXT NOT NULL,
        version_no INTEGER NOT NULL,
        title TEXT NOT NULL,
        content TEXT,
        checksum TEXT,
        size_bytes INTEGER NOT NULL DEFAULT 0,
        initial_current INTEGER NOT NULL DEFAULT 0,
        state TEXT NOT NULL CHECK (state IN ('live', 'tombstone', 'reclaimed')),
        tombstoned_at INTEGER,
        reclaimed_at INTEGER,
        protected_class TEXT,
        prev_version_id TEXT,
        next_version_id TEXT,
        FOREIGN KEY (object_id) REFERENCES documents(object_id)
    )
    """,
    """
    CREATE INDEX versions_object_order_idx
        ON versions(object_id, version_no)
    """,
    """
    CREATE TABLE version_chains (
        object_id TEXT NOT NULL,
        ordinal INTEGER NOT NULL,
        version_id TEXT NOT NULL,
        version_no INTEGER NOT NULL,
        prev_version_id TEXT,
        next_version_id TEXT,
        initial_current INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('live', 'tombstone', 'reclaimed')),
        PRIMARY KEY (object_id, version_id),
        UNIQUE (object_id, ordinal),
        FOREIGN KEY (version_id) REFERENCES versions(version_id)
    )
    """,
    """
    CREATE TABLE reference_edges (
        reference_id TEXT PRIMARY KEY,
        source_version_id TEXT NOT NULL,
        target_version_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        category TEXT NOT NULL CHECK (category IN ('snapshot', 'collaborator')),
        actor_id TEXT,
        context TEXT,
        valid INTEGER NOT NULL,
        missing_endpoints_json TEXT NOT NULL,
        metadata_json TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX reference_edges_target_idx
        ON reference_edges(target_version_id, valid)
    """,
    """
    CREATE INDEX reference_edges_source_idx
        ON reference_edges(source_version_id, valid)
    """,
    """
    CREATE TABLE build_errors (
        error_no INTEGER PRIMARY KEY AUTOINCREMENT,
        object_id TEXT,
        version_id TEXT,
        code INTEGER NOT NULL,
        name TEXT NOT NULL,
        message TEXT NOT NULL,
        details_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE deletion_requests (
        request_id TEXT PRIMARY KEY,
        target_version_id TEXT NOT NULL,
        requested_at INTEGER NOT NULL,
        requested_by TEXT NOT NULL,
        reason TEXT NOT NULL,
        metadata_json TEXT NOT NULL,
        processed INTEGER NOT NULL DEFAULT 0,
        logical_time INTEGER,
        decision TEXT,
        decision_code INTEGER,
        protection_priority TEXT,
        protected_refs_json TEXT,
        protected_ref_ids_json TEXT,
        protected_sources_json TEXT,
        accepted INTEGER NOT NULL DEFAULT 0,
        tombstone_id TEXT,
        target_missing INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE INDEX deletion_requests_target_idx
        ON deletion_requests(target_version_id)
    """,
    """
    CREATE TABLE tombstones (
        tombstone_id TEXT PRIMARY KEY,
        version_id TEXT NOT NULL UNIQUE,
        object_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        tombstoned_at INTEGER NOT NULL,
        retention_until INTEGER NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('active', 'reclaimed')),
        reclaimed_at INTEGER,
        content_bytes INTEGER NOT NULL DEFAULT 0,
        batch_id TEXT,
        FOREIGN KEY (version_id) REFERENCES versions(version_id),
        FOREIGN KEY (request_id) REFERENCES deletion_requests(request_id)
    )
    """,
    """
    CREATE INDEX tombstones_eligibility_idx
        ON tombstones(state, retention_until, tombstoned_at)
    """,
    """
    CREATE TABLE visibility_snapshots (
        snapshot_no INTEGER PRIMARY KEY AUTOINCREMENT,
        snapshot_key TEXT NOT NULL UNIQUE,
        logical_time INTEGER NOT NULL,
        source_request_id TEXT,
        reason TEXT NOT NULL,
        baseline_for_reclamation INTEGER NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE visibility_snapshot_objects (
        snapshot_no INTEGER NOT NULL,
        object_id TEXT NOT NULL,
        visible INTEGER NOT NULL,
        current_version_id TEXT,
        live_versions INTEGER NOT NULL,
        tombstone_versions INTEGER NOT NULL,
        reclaimed_versions INTEGER NOT NULL,
        PRIMARY KEY (snapshot_no, object_id),
        FOREIGN KEY (snapshot_no) REFERENCES visibility_snapshots(snapshot_no)
    )
    """,
    """
    CREATE TABLE visibility_snapshot_versions (
        snapshot_no INTEGER NOT NULL,
        version_id TEXT NOT NULL,
        object_id TEXT NOT NULL,
        version_no INTEGER NOT NULL,
        state TEXT NOT NULL,
        visible INTEGER NOT NULL,
        is_current_head INTEGER NOT NULL,
        prev_version_id TEXT,
        next_version_id TEXT,
        PRIMARY KEY (snapshot_no, version_id),
        FOREIGN KEY (snapshot_no) REFERENCES visibility_snapshots(snapshot_no)
    )
    """,
    """
    CREATE TABLE reclamation_batches (
        batch_no INTEGER PRIMARY KEY AUTOINCREMENT,
        batch_key TEXT NOT NULL UNIQUE,
        logical_time INTEGER NOT NULL,
        batch_limit INTEGER NOT NULL,
        candidate_count INTEGER NOT NULL,
        reclaimed_count INTEGER NOT NULL,
        released_bytes INTEGER NOT NULL,
        protected_skips INTEGER NOT NULL,
        remaining_tombstones INTEGER NOT NULL,
        reclaimed_versions_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE reclamation_batch_items (
        batch_no INTEGER NOT NULL,
        version_id TEXT NOT NULL,
        object_id TEXT NOT NULL,
        tombstone_id TEXT NOT NULL,
        released_bytes INTEGER NOT NULL,
        PRIMARY KEY (batch_no, version_id),
        FOREIGN KEY (batch_no) REFERENCES reclamation_batches(batch_no)
    )
    """,
    """
    CREATE TABLE verification_runs (
        report_key TEXT PRIMARY KEY,
        logical_time INTEGER NOT NULL,
        baseline_snapshot_no INTEGER,
        consistent INTEGER NOT NULL,
        object_count INTEGER NOT NULL,
        version_count INTEGER NOT NULL,
        protection_count INTEGER NOT NULL,
        diff_count INTEGER NOT NULL,
        report_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE verification_items (
        report_key TEXT NOT NULL,
        item_no INTEGER NOT NULL,
        item_type TEXT NOT NULL,
        object_id TEXT,
        version_id TEXT,
        passed INTEGER NOT NULL,
        expected_json TEXT,
        actual_json TEXT,
        details_json TEXT NOT NULL,
        PRIMARY KEY (report_key, item_no),
        FOREIGN KEY (report_key) REFERENCES verification_runs(report_key)
    )
    """,
    """
    CREATE TABLE current_visibility (
        object_id TEXT PRIMARY KEY,
        current_version_id TEXT,
        visible INTEGER NOT NULL,
        state TEXT NOT NULL,
        live_versions INTEGER NOT NULL,
        tombstone_versions INTEGER NOT NULL,
        reclaimed_versions INTEGER NOT NULL,
        refreshed_at_logical_time INTEGER NOT NULL
    )
    """,
]


_VIEW_DDL = """
CREATE VIEW current_visibility_live AS
SELECT object_id, current_version_id, visible, state,
       live_versions, tombstone_versions, reclaimed_versions,
       refreshed_at_logical_time
FROM current_visibility
"""


def initialize_schema(connection: sqlite3.Connection, reset: bool = True) -> None:
    if reset:
        connection.execute("DROP VIEW IF EXISTS current_visibility_live")
        for table in (
            "verification_items",
            "verification_runs",
            "reclamation_batch_items",
            "reclamation_batches",
            "visibility_snapshot_versions",
            "visibility_snapshot_objects",
            "visibility_snapshots",
            "tombstones",
            "deletion_requests",
            "build_errors",
            "reference_edges",
            "version_chains",
            "versions",
            "documents",
            "current_visibility",
            "meta",
        ):
            connection.execute(f"DROP TABLE IF EXISTS {table}")
    connection.execute("BEGIN IMMEDIATE")
    try:
        for ddl in _TABLE_DDLS:
            connection.execute(ddl)
        connection.execute(_VIEW_DDL)
        connection.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
            (SCHEMA_VERSION,),
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def set_meta(connection: sqlite3.Connection, key: str, value: Any) -> None:
    text = value if isinstance(value, str) else canonical_json(value)
    connection.execute(
        "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
        (key, text),
    )


def get_meta(connection: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = connection.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    if row is None:
        return default
    value = row["value"]
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return value


def _chain_state(version_id: str, index_state: str = "live") -> str:
    return index_state


def persist_index(
    connection: sqlite3.Connection,
    index: dict[str, Any],
    *,
    input_digest: str,
    retention: int,
    batch_size: int,
) -> None:
    connection.execute("BEGIN IMMEDIATE")
    try:
        set_meta(connection, "input_digest", input_digest)
        set_meta(connection, "retention_period", retention)
        set_meta(connection, "batch_size_max", batch_size)
        set_meta(connection, "stats", index["stats"])

        rejected = index["rejected_objects"]
        for document in index["documents"]:
            object_id = document["object_id"]
            chain = index["chains"].get(object_id)
            rejection = rejected.get(object_id)
            status = "active" if chain else "invalid"
            error_code = (
                rejection["error_codes"][0]
                if rejection and rejection.get("error_codes")
                else None
            )
            declared = document["declared_currents"]
            declared_current = declared[0] if len(declared) == 1 else None
            connection.execute(
                """
                INSERT INTO documents(
                    object_id, title, kind, declared_current_version_id,
                    head_version_id, status, error_code, rejection_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    object_id,
                    document["title"],
                    document["kind"],
                    declared_current,
                    chain["head_version_id"] if chain else None,
                    status,
                    error_code,
                    canonical_json(rejection) if rejection else "{}",
                ),
            )

        for chain in index["chains"].values():
            for version in chain["versions"]:
                connection.execute(
                    """
                    INSERT INTO versions(
                        version_id, object_id, version_no, title, content,
                        checksum, size_bytes, initial_current, state,
                        prev_version_id, next_version_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'live', ?, ?)
                    """,
                    (
                        version["version_id"],
                        version["object_id"],
                        version["version_no"],
                        version["title"],
                        version["content"],
                        version["checksum"],
                        len(version["content"].encode("utf-8")),
                        1 if version["is_current"] else 0,
                        version["prev_version_id"],
                        version["next_version_id"],
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO version_chains(
                        object_id, ordinal, version_id, version_no,
                        prev_version_id, next_version_id, initial_current, state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'live')
                    """,
                    (
                        chain["object_id"],
                        version["position"],
                        version["version_id"],
                        version["version_no"],
                        version["prev_version_id"],
                        version["next_version_id"],
                        version["is_current"],
                    ),
                )

        for reference in index["references"]:
            connection.execute(
                """
                INSERT INTO reference_edges(
                    reference_id, source_version_id, target_version_id,
                    kind, category, actor_id, context, valid,
                    missing_endpoints_json, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    reference["reference_id"],
                    reference["source_version_id"],
                    reference["target_version_id"],
                    reference["kind"],
                    reference["category"],
                    reference.get("actor_id"),
                    reference.get("context", ""),
                    1 if reference["valid"] else 0,
                    canonical_json(reference.get("missing_endpoints", [])),
                    canonical_json(reference.get("metadata", {})),
                ),
            )

        for error in index["errors"]:
            connection.execute(
                """
                INSERT INTO build_errors(
                    object_id, version_id, code, name, message, details_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    error.get("object_id"),
                    error.get("version_id"),
                    int(error["code"]),
                    error["name"],
                    error["message"],
                    canonical_json(error.get("details", {})),
                ),
            )

        for request in index["requests"]:
            connection.execute(
                """
                INSERT INTO deletion_requests(
                    request_id, target_version_id, requested_at,
                    requested_by, reason, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    request["request_id"],
                    request["target_version_id"],
                    request["requested_at"],
                    request["requested_by"],
                    request["reason"],
                    canonical_json(request.get("metadata", {})),
                ),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def refresh_current_visibility(
    connection: sqlite3.Connection, logical_time: int
) -> list[dict[str, Any]]:
    """Materialize the researcher-facing current visibility table."""

    rows = connection.execute(
        """
        SELECT d.object_id,
               d.head_version_id AS current_version_id,
               CASE WHEN d.status = 'active' AND d.head_version_id IS NOT NULL
                    THEN 1 ELSE 0 END AS visible,
               CASE WHEN d.status = 'invalid' THEN 'invalid'
                    WHEN d.head_version_id IS NULL THEN 'empty'
                    ELSE 'active' END AS state,
               SUM(CASE WHEN v.state = 'live' THEN 1 ELSE 0 END) AS live_versions,
               SUM(CASE WHEN v.state = 'tombstone' THEN 1 ELSE 0 END) AS tombstone_versions,
               SUM(CASE WHEN v.state = 'reclaimed' THEN 1 ELSE 0 END) AS reclaimed_versions
        FROM documents d
        LEFT JOIN versions v ON v.object_id = d.object_id
        GROUP BY d.object_id, d.head_version_id, d.status
        ORDER BY d.object_id
        """
    ).fetchall()
    connection.execute("DELETE FROM current_visibility")
    materialized = []
    for row in rows:
        live_count = int(row["live_versions"] or 0)
        visible = 1 if row["visible"] and live_count > 0 else 0
        values = (
            row["object_id"],
            row["current_version_id"],
            visible,
            row["state"],
            live_count,
            int(row["tombstone_versions"] or 0),
            int(row["reclaimed_versions"] or 0),
            logical_time,
        )
        connection.execute(
            """
            INSERT INTO current_visibility(
                object_id, current_version_id, visible, state,
                live_versions, tombstone_versions, reclaimed_versions,
                refreshed_at_logical_time
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )
        materialized.append(
            {
                "object_id": row["object_id"],
                "current_version_id": row["current_version_id"],
                "visible": bool(visible),
                "state": row["state"],
                "live_versions": live_count,
                "tombstone_versions": int(row["tombstone_versions"] or 0),
                "reclaimed_versions": int(row["reclaimed_versions"] or 0),
            }
        )
    return materialized


def fetch_versions(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT * FROM versions
        ORDER BY object_id, version_no, version_id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_documents(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute("SELECT * FROM documents ORDER BY object_id").fetchall()
    return [dict(row) for row in rows]


def fetch_valid_edges(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT * FROM reference_edges WHERE valid = 1 ORDER BY reference_id"
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_inbound_edges(
    connection: sqlite3.Connection, version_id: str
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT reference_id, source_version_id, target_version_id,
               kind, category, actor_id, context
        FROM reference_edges
        WHERE valid = 1 AND target_version_id = ?
        ORDER BY reference_id
        """,
        (version_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_tombstones(
    connection: sqlite3.Connection, *, active_only: bool = False
) -> list[dict[str, Any]]:
    where = "WHERE t.state = 'active'" if active_only else ""
    rows = connection.execute(
        f"""
        SELECT t.*, v.version_no, v.state AS version_state,
               v.reclaimed_at AS version_reclaimed_at
        FROM tombstones t
        JOIN versions v ON v.version_id = t.version_id
        {where}
        ORDER BY t.tombstoned_at, t.tombstone_id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_snapshots(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    snapshots = []
    for row in connection.execute(
        """
        SELECT * FROM visibility_snapshots
        ORDER BY snapshot_no
        """
    ).fetchall():
        objects = [
            {
                **dict(item),
                "visible": bool(item["visible"]),
            }
            for item in connection.execute(
                """
                SELECT object_id, visible, current_version_id,
                       live_versions, tombstone_versions, reclaimed_versions
                FROM visibility_snapshot_objects
                WHERE snapshot_no = ?
                ORDER BY object_id
                """,
                (row["snapshot_no"],),
            ).fetchall()
        ]
        versions = [
            {
                **dict(item),
                "visible": bool(item["visible"]),
                "is_current_head": bool(item["is_current_head"]),
            }
            for item in connection.execute(
                """
                SELECT version_id, object_id, version_no, state,
                       visible, is_current_head, prev_version_id, next_version_id
                FROM visibility_snapshot_versions
                WHERE snapshot_no = ?
                ORDER BY object_id, version_no, version_id
                """,
                (row["snapshot_no"],),
            ).fetchall()
        ]
        snapshots.append({**dict(row), "objects": objects, "versions": versions})
    return snapshots


def fetch_batches(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    batches = []
    for row in connection.execute(
        "SELECT * FROM reclamation_batches ORDER BY batch_no"
    ).fetchall():
        items = [
            dict(item)
            for item in connection.execute(
                """
                SELECT version_id, object_id, tombstone_id, released_bytes
                FROM reclamation_batch_items
                WHERE batch_no = ?
                ORDER BY version_id
                """,
                (row["batch_no"],),
            ).fetchall()
        ]
        batch = dict(row)
        batch["reclaimed_versions"] = json.loads(
            batch.pop("reclaimed_versions_json")
        )
        batch["items"] = items
        batches.append(batch)
    return batches


def fetch_verification_items(
    connection: sqlite3.Connection, report_key: str
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT * FROM verification_items
        WHERE report_key = ?
        ORDER BY item_no
        """,
        (report_key,),
    ).fetchall()
    return [
        {
            **dict(row),
            "passed": bool(row["passed"]),
            "expected": json.loads(row["expected_json"])
            if row["expected_json"]
            else None,
            "actual": json.loads(row["actual_json"]) if row["actual_json"] else None,
            "details": json.loads(row["details_json"]),
        }
        for row in rows
    ]

