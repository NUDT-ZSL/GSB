from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

from .errors import LEDGER_VERSION_NOT_FOUND, BusinessError
from .models import KernelResult


SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS ledger_versions (
    version TEXT PRIMARY KEY,
    source_fingerprint TEXT NOT NULL,
    seed INTEGER,
    status TEXT NOT NULL,
    previous_version TEXT,
    created_at TEXT NOT NULL,
    summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS kernel_events (
    version TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    tick INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    device_id TEXT NOT NULL,
    replica_id TEXT,
    reason TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (version, seq)
);
CREATE INDEX IF NOT EXISTS idx_events_replica_tick
    ON kernel_events(version, replica_id, tick);
CREATE INDEX IF NOT EXISTS idx_events_tick
    ON kernel_events(version, tick);
CREATE INDEX IF NOT EXISTS idx_events_type
    ON kernel_events(version, event_type);
CREATE TABLE IF NOT EXISTS initial_states (
    version TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    state_json TEXT NOT NULL,
    PRIMARY KEY (version, replica_id)
);
CREATE TABLE IF NOT EXISTS leases (
    version TEXT NOT NULL,
    lease_id TEXT NOT NULL,
    replica_id TEXT NOT NULL,
    device_id TEXT NOT NULL,
    start_tick INTEGER NOT NULL,
    end_tick INTEGER NOT NULL,
    time_slices INTEGER NOT NULL,
    memory_mb INTEGER NOT NULL,
    retention_weight REAL NOT NULL,
    status TEXT NOT NULL,
    actual_end_tick INTEGER,
    renewal_count INTEGER NOT NULL,
    PRIMARY KEY (version, lease_id)
);
CREATE INDEX IF NOT EXISTS idx_leases_replica_interval
    ON leases(version, replica_id, start_tick, end_tick);
CREATE TABLE IF NOT EXISTS utilization (
    version TEXT NOT NULL,
    device_id TEXT NOT NULL,
    tick INTEGER NOT NULL,
    row_json TEXT NOT NULL,
    PRIMARY KEY (version, device_id, tick)
);
CREATE TABLE IF NOT EXISTS comparisons (
    version TEXT PRIMARY KEY,
    consistent INTEGER NOT NULL,
    comparison_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS capacity_audits (
    version TEXT PRIMARY KEY,
    ok INTEGER NOT NULL,
    audit_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS metrics_reports (
    version TEXT PRIMARY KEY,
    report_json TEXT NOT NULL
);
"""


class LedgerStore:
    def __init__(self, database_path: str | Path):
        self.path = Path(database_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        with self._connect() as connection:
            connection.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path)
        connection.row_factory = sqlite3.Row
        return connection

    # ------------------------------------------------------------------
    def get_version(self, version: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM ledger_versions WHERE version = ?", (version,)
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["summary"] = json.loads(result.pop("summary_json"))
        result["previous_version"] = result.get("previous_version")
        return result

    def require_version(self, version: str | None) -> dict[str, Any]:
        if version is None:
            version = self.latest_version()
        if version is None:
            raise BusinessError(
                LEDGER_VERSION_NOT_FOUND,
                "no ledger has been written yet",
            )
        row = self.get_version(version)
        if row is None:
            raise BusinessError(
                LEDGER_VERSION_NOT_FOUND,
                f"ledger version '{version}' was not found",
                details={"version": version},
            )
        return row

    def latest_version(self) -> str | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT version FROM ledger_versions ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        return str(row["version"]) if row else None

    def previous_version(self, version: str) -> str | None:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT previous_version FROM ledger_versions WHERE version = ?",
                (version,),
            ).fetchone()
        return str(row["previous_version"]) if row and row["previous_version"] else None

    def write_run(
        self,
        *,
        version: str,
        fingerprint: str,
        seed: int | None,
        created_at: str,
        kernel_result: KernelResult,
        comparison: dict[str, Any],
        metrics_report: dict[str, Any],
    ) -> None:
        with self._lock, self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            previous = connection.execute(
                "SELECT version FROM ledger_versions ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            previous_version = str(previous["version"]) if previous else None
            summary = {
                **kernel_result.summary,
                "metrics": {
                    key: value
                    for key, value in metrics_report.items()
                    if key != "utilization"
                },
                "reference_comparison": {
                    "consistent": comparison["consistent"],
                    "mismatch_count": len(comparison["mismatches"]),
                    "code": comparison["code"],
                },
            }
            connection.execute(
                """
                INSERT INTO ledger_versions
                (version, source_fingerprint, seed, status, previous_version,
                 created_at, summary_json)
                VALUES (?, ?, ?, 'completed', ?, ?, ?)
                """,
                (
                    version,
                    fingerprint,
                    seed,
                    previous_version,
                    created_at,
                    json.dumps(summary, ensure_ascii=False, sort_keys=True),
                ),
            )
            for state in kernel_result.initial_states:
                connection.execute(
                    "INSERT INTO initial_states(version, replica_id, state_json)"
                    " VALUES (?, ?, ?)",
                    (
                        version,
                        state["replica_id"],
                        json.dumps(state, ensure_ascii=False, sort_keys=True),
                    ),
                )
            for event in kernel_result.events:
                connection.execute(
                    """
                    INSERT INTO kernel_events
                    (version, seq, event_id, tick, event_type, device_id,
                     replica_id, reason, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version,
                        event.seq,
                        event.event_id,
                        event.tick,
                        event.event_type,
                        event.device_id,
                        event.replica_id,
                        event.reason,
                        json.dumps(event.payload, ensure_ascii=False, sort_keys=True),
                    ),
                )
            for lease in kernel_result.leases:
                connection.execute(
                    """
                    INSERT INTO leases
                    (version, lease_id, replica_id, device_id, start_tick, end_tick,
                     time_slices, memory_mb, retention_weight, status,
                     actual_end_tick, renewal_count)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version,
                        lease.lease_id,
                        lease.replica_id,
                        lease.device_id,
                        lease.start_tick,
                        lease.end_tick,
                        lease.time_slices,
                        lease.memory_mb,
                        lease.retention_weight,
                        lease.status,
                        lease.actual_end_tick,
                        lease.renewal_count,
                    ),
                )
            for row in kernel_result.utilization:
                connection.execute(
                    """
                    INSERT INTO utilization(version, device_id, tick, row_json)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        version,
                        row["device_id"],
                        row["tick"],
                        json.dumps(row, ensure_ascii=False, sort_keys=True),
                    ),
                )
            connection.execute(
                "INSERT INTO comparisons(version, consistent, comparison_json)"
                " VALUES (?, ?, ?)",
                (
                    version,
                    int(comparison["consistent"]),
                    json.dumps(comparison, ensure_ascii=False, sort_keys=True),
                ),
            )
            connection.execute(
                "INSERT INTO capacity_audits(version, ok, audit_json)"
                " VALUES (?, ?, ?)",
                (
                    version,
                    int(kernel_result.capacity_audit["ok"]),
                    json.dumps(
                        kernel_result.capacity_audit,
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                ),
            )
            connection.execute(
                "INSERT INTO metrics_reports(version, report_json) VALUES (?, ?)",
                (
                    version,
                    json.dumps(metrics_report, ensure_ascii=False, sort_keys=True),
                ),
            )
            connection.commit()

    def list_versions(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT version, source_fingerprint, seed, status,"
                " previous_version, created_at FROM ledger_versions"
                " ORDER BY rowid ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def get_initial_states(self, version: str) -> list[dict[str, Any]]:
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT state_json FROM initial_states WHERE version = ?"
                " ORDER BY replica_id",
                (version,),
            ).fetchall()
        return [json.loads(row["state_json"]) for row in rows]

    def query_events(
        self,
        version: str,
        *,
        replica_id: str | None = None,
        from_tick: int | None = None,
        to_tick: int | None = None,
        event_types: Iterable[str] | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clauses = ["version = ?"]
        parameters: list[Any] = [version]
        if replica_id is not None:
            clauses.append("replica_id = ?")
            parameters.append(replica_id)
        if from_tick is not None:
            clauses.append("tick >= ?")
            parameters.append(from_tick)
        if to_tick is not None:
            clauses.append("tick <= ?")
            parameters.append(to_tick)
        if event_types:
            values = list(event_types)
            placeholders = ",".join("?" for _ in values)
            clauses.append(f"event_type IN ({placeholders})")
            parameters.extend(values)
        parameters.append(max(1, min(limit, 5000)))
        sql = (
            "SELECT * FROM kernel_events WHERE "
            + " AND ".join(clauses)
            + " ORDER BY seq ASC LIMIT ?"
        )
        with self._lock, self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        return [self._event_row(row) for row in rows]

    def _event_row(self, row: sqlite3.Row) -> dict[str, Any]:
        payload = json.loads(row["payload_json"])
        return {
            "seq": row["seq"],
            "event_id": row["event_id"],
            "tick": row["tick"],
            "type": row["event_type"],
            "device_id": row["device_id"],
            "replica_id": row["replica_id"],
            "reason": row["reason"],
            **payload,
        }

    def query_leases(
        self,
        version: str,
        *,
        replica_id: str | None = None,
        from_tick: int | None = None,
        to_tick: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["version = ?"]
        parameters: list[Any] = [version]
        if replica_id is not None:
            clauses.append("replica_id = ?")
            parameters.append(replica_id)
        if from_tick is not None:
            clauses.append("end_tick >= ?")
            parameters.append(from_tick)
        if to_tick is not None:
            clauses.append("start_tick <= ?")
            parameters.append(to_tick)
        sql = (
            "SELECT * FROM leases WHERE "
            + " AND ".join(clauses)
            + " ORDER BY start_tick, replica_id, lease_id"
        )
        with self._lock, self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        result = []
        for row in rows:
            record = {key: row[key] for key in row.keys()}
            record["memory_mb"] = int(record["memory_mb"])
            record["retention_weight"] = float(record["retention_weight"])
            result.append(record)
        return result

    def query_utilization(
        self,
        version: str,
        device_id: str,
        *,
        from_tick: int | None = None,
        to_tick: int | None = None,
    ) -> list[dict[str, Any]]:
        clauses = ["version = ?", "device_id = ?"]
        parameters: list[Any] = [version, device_id]
        if from_tick is not None:
            clauses.append("tick >= ?")
            parameters.append(from_tick)
        if to_tick is not None:
            clauses.append("tick <= ?")
            parameters.append(to_tick)
        sql = (
            "SELECT row_json FROM utilization WHERE "
            + " AND ".join(clauses)
            + " ORDER BY tick"
        )
        with self._lock, self._connect() as connection:
            rows = connection.execute(sql, parameters).fetchall()
        results = []
        for row in rows:
            item = json.loads(row["row_json"])
            item["version"] = version
            results.append(item)
        return results

    def get_comparison(self, version: str) -> dict[str, Any]:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT comparison_json FROM comparisons WHERE version = ?",
                (version,),
            ).fetchone()
        if row is None:
            raise BusinessError(
                LEDGER_VERSION_NOT_FOUND,
                f"comparison for ledger version '{version}' was not found",
            )
        return json.loads(row["comparison_json"])

    def get_capacity_audit(self, version: str) -> dict[str, Any]:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT audit_json FROM capacity_audits WHERE version = ?",
                (version,),
            ).fetchone()
        if row is None:
            raise BusinessError(
                LEDGER_VERSION_NOT_FOUND,
                f"capacity audit for ledger version '{version}' was not found",
            )
        return json.loads(row["audit_json"])

    def get_metrics_report(self, version: str) -> dict[str, Any]:
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT report_json FROM metrics_reports WHERE version = ?",
                (version,),
            ).fetchone()
        if row is None:
            raise BusinessError(
                LEDGER_VERSION_NOT_FOUND,
                f"metrics report for ledger version '{version}' was not found",
            )
        return json.loads(row["report_json"])

