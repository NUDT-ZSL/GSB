from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS directory_snapshots (
    directory_version INTEGER PRIMARY KEY,
    logical_time TEXT NOT NULL,
    created_from TEXT NOT NULL DEFAULT 'adjudicator'
);

CREATE TABLE IF NOT EXISTS institution_snapshots (
    directory_version INTEGER NOT NULL,
    org_id TEXT NOT NULL,
    available INTEGER NOT NULL,
    route_kind TEXT NOT NULL,
    source_instance_id TEXT,
    source_version INTEGER,
    coverage_start TEXT,
    coverage_end TEXT,
    source_lease_state TEXT,
    judged_at TEXT,
    routing_basis_json TEXT NOT NULL,
    fallback_json TEXT,
    isolation_json TEXT NOT NULL,
    PRIMARY KEY (directory_version, org_id),
    FOREIGN KEY (directory_version)
        REFERENCES directory_snapshots(directory_version) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS isolation_attributions (
    directory_version INTEGER NOT NULL,
    org_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    lease_state TEXT NOT NULL,
    reason TEXT NOT NULL,
    winner_instance_id TEXT,
    excluded_at TEXT,
    PRIMARY KEY (directory_version, org_id, instance_id),
    FOREIGN KEY (directory_version, org_id)
        REFERENCES institution_snapshots(directory_version, org_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS fallback_provenance (
    directory_version INTEGER NOT NULL,
    org_id TEXT NOT NULL,
    source_instance_id TEXT NOT NULL,
    source_version INTEGER NOT NULL,
    reason TEXT NOT NULL,
    judged_at TEXT NOT NULL,
    last_visible_at TEXT,
    PRIMARY KEY (directory_version, org_id),
    FOREIGN KEY (directory_version, org_id)
        REFERENCES institution_snapshots(directory_version, org_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS run_metadata (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS validation_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT,
    record_index INTEGER,
    org_id TEXT,
    instance_id TEXT,
    field_name TEXT,
    code TEXT,
    message TEXT
);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class SnapshotStore:
    """Append-only SQLite snapshot history."""

    def __init__(self, path: str | Path, *, reset: bool = False):
        self.path = Path(path)
        if reset and self.path.exists():
            self.path.unlink()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._connection = sqlite3.connect(self.path)
        self._connection.row_factory = sqlite3.Row
        self._connection.executescript(SCHEMA)
        self._connection.commit()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self) -> "SnapshotStore":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def write_result(self, result: dict[str, Any]) -> None:
        snapshots = result.get("snapshots", [])
        connection = self._connection
        try:
            connection.execute("BEGIN IMMEDIATE")
            for snapshot in snapshots:
                version = int(snapshot["directory_version"])
                connection.execute(
                    "INSERT INTO directory_snapshots(directory_version, logical_time) VALUES (?, ?)",
                    (version, snapshot["logical_time"]),
                )
                for org_id, entry in sorted(snapshot["directory"].items()):
                    coverage = entry.get("source_coverage")
                    connection.execute(
                        """
                        INSERT INTO institution_snapshots(
                            directory_version, org_id, available, route_kind,
                            source_instance_id, source_version, coverage_start, coverage_end,
                            source_lease_state, judged_at, routing_basis_json,
                            fallback_json, isolation_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            version,
                            org_id,
                            int(bool(entry.get("available"))),
                            entry.get("route_kind"),
                            entry.get("source_instance_id"),
                            entry.get("source_version"),
                            coverage.get("start") if isinstance(coverage, dict) else None,
                            coverage.get("end") if isinstance(coverage, dict) else None,
                            entry.get("source_lease_state"),
                            entry.get("judged_at"),
                            _json(entry.get("routing_basis", {})),
                            _json(entry["fallback"]) if entry.get("fallback") is not None else None,
                            _json(entry.get("isolation", [])),
                        ),
                    )
                    for attribution in entry.get("isolation", []):
                        connection.execute(
                            """
                            INSERT INTO isolation_attributions(
                                directory_version, org_id, instance_id, version,
                                lease_state, reason, winner_instance_id, excluded_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                version,
                                org_id,
                                attribution["instance_id"],
                                attribution["version"],
                                attribution["lease_state"],
                                attribution["reason"],
                                attribution.get("winner_instance_id"),
                                attribution.get("excluded_at"),
                            ),
                        )
                    fallback = entry.get("fallback")
                    if isinstance(fallback, dict):
                        connection.execute(
                            """
                            INSERT INTO fallback_provenance(
                                directory_version, org_id, source_instance_id,
                                source_version, reason, judged_at, last_visible_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                version,
                                org_id,
                                fallback["source_instance_id"],
                                fallback["source_version"],
                                fallback["reason"],
                                fallback["judged_at"],
                                fallback.get("last_visible_at"),
                            ),
                        )

            metadata = {
                "schema_version": result.get("schema_version"),
                "routing_rule": result.get("routing_rule"),
                "clock": result.get("clock"),
                "latest_directory_version": result.get("latest_directory_version"),
                "default_grace_seconds": result.get("inputs", {}).get("default_grace_seconds"),
            }
            for key, value in metadata.items():
                connection.execute(
                    "INSERT INTO run_metadata(key, value_json) VALUES (?, ?)",
                    (key, _json(value)),
                )
            for error in result.get("inputs", {}).get("validation_errors", []):
                connection.execute(
                    """
                    INSERT INTO validation_errors(
                        kind, record_index, org_id, instance_id, field_name, code, message
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        error.get("kind"),
                        error.get("record_index"),
                        error.get("org_id"),
                        error.get("instance_id"),
                        error.get("field"),
                        error.get("code"),
                        error.get("message"),
                    ),
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    def latest_version(self) -> int | None:
        row = self._connection.execute(
            "SELECT MAX(directory_version) AS version FROM directory_snapshots"
        ).fetchone()
        return int(row["version"]) if row and row["version"] is not None else None

    def versions_for_org(self, org_id: str) -> list[int]:
        rows = self._connection.execute(
            """
            SELECT directory_version
            FROM institution_snapshots
            WHERE org_id = ?
            ORDER BY directory_version ASC
            """,
            (org_id,),
        ).fetchall()
        return [int(row["directory_version"]) for row in rows]

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> dict[str, Any]:
        coverage = None
        if row["coverage_start"] is not None:
            coverage = {"start": row["coverage_start"], "end": row["coverage_end"]}
        return {
            "org_id": row["org_id"],
            "available": bool(row["available"]),
            "route_kind": row["route_kind"],
            "source_instance_id": row["source_instance_id"],
            "source_version": row["source_version"],
            "source_coverage": coverage,
            "source_lease_state": row["source_lease_state"],
            "judged_at": row["judged_at"],
            "fallback": json.loads(row["fallback_json"]) if row["fallback_json"] else None,
            "routing_basis": json.loads(row["routing_basis_json"]),
            "isolation": json.loads(row["isolation_json"]),
        }

    def snapshot_at(
        self,
        directory_version: int,
        *,
        org_id: str | None = None,
    ) -> dict[str, Any] | None:
        """Return exactly the requested immutable snapshot, never a newer one."""
        version_row = self._connection.execute(
            "SELECT logical_time FROM directory_snapshots WHERE directory_version = ?",
            (directory_version,),
        ).fetchone()
        if version_row is None:
            return None
        query = "SELECT * FROM institution_snapshots WHERE directory_version = ?"
        params: list[Any] = [directory_version]
        if org_id is not None:
            query += " AND org_id = ?"
            params.append(org_id)
        query += " ORDER BY org_id ASC"
        rows = self._connection.execute(query, params).fetchall()
        entries = {row["org_id"]: self._row_to_entry(row) for row in rows}
        result: dict[str, Any] = {
            "directory_version": directory_version,
            "logical_time": version_row["logical_time"],
            "entries": entries,
        }
        if org_id is not None:
            result["entry"] = entries.get(org_id)
        return result

    def all_entries_at(self, directory_version: int) -> list[dict[str, Any]]:
        snapshot = self.snapshot_at(directory_version)
        if snapshot is None:
            return []
        return list(snapshot["entries"].values())

    def metadata(self) -> dict[str, Any]:
        rows = self._connection.execute("SELECT key, value_json FROM run_metadata").fetchall()
        return {row["key"]: json.loads(row["value_json"]) for row in rows}

    def isolation_rows(self, directory_version: int, org_id: str) -> list[dict[str, Any]]:
        rows = self._connection.execute(
            """
            SELECT instance_id, version, lease_state, reason, winner_instance_id, excluded_at
            FROM isolation_attributions
            WHERE directory_version = ? AND org_id = ?
            ORDER BY instance_id ASC
            """,
            (directory_version, org_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def fallback_row(self, directory_version: int, org_id: str) -> dict[str, Any] | None:
        row = self._connection.execute(
            """
            SELECT source_instance_id, source_version, reason, judged_at, last_visible_at
            FROM fallback_provenance
            WHERE directory_version = ? AND org_id = ?
            """,
            (directory_version, org_id),
        ).fetchone()
        return dict(row) if row is not None else None


def write_result(
    db_path: str | Path,
    result: dict[str, Any],
    *,
    reset: bool = False,
) -> None:
    with SnapshotStore(db_path, reset=reset) as store:
        store.write_result(result)


def snapshot_at(
    db_path: str | Path,
    directory_version: int,
    *,
    org_id: str | None = None,
) -> dict[str, Any] | None:
    with SnapshotStore(db_path) as store:
        return store.snapshot_at(directory_version, org_id=org_id)


def verify_snapshot_integrity(store: SnapshotStore) -> list[str]:
    """Check that normalized provenance agrees with stored institution snapshots."""
    problems: list[str] = []
    rows = store._connection.execute(
        "SELECT directory_version, org_id, isolation_json, fallback_json FROM institution_snapshots"
    ).fetchall()
    for row in rows:
        version = int(row["directory_version"])
        org_id = row["org_id"]
        stored_isolation = json.loads(row["isolation_json"])
        normalized = store.isolation_rows(version, org_id)
        expected_pairs = sorted(
            (
                item["instance_id"],
                item["version"],
                item["lease_state"],
                item["reason"],
                item.get("winner_instance_id"),
                item.get("excluded_at"),
            )
            for item in stored_isolation
        )
        actual_pairs = sorted(
            (
                item["instance_id"],
                item["version"],
                item["lease_state"],
                item["reason"],
                item.get("winner_instance_id"),
                item.get("excluded_at"),
            )
            for item in normalized
        )
        if expected_pairs != actual_pairs:
            problems.append(f"隔离归因不一致: version={version}, org_id={org_id}")
        stored_fallback = json.loads(row["fallback_json"]) if row["fallback_json"] else None
        normalized_fallback = store.fallback_row(version, org_id)
        if stored_fallback is not None:
            expected_fallback = (
                stored_fallback["source_instance_id"],
                stored_fallback["source_version"],
                stored_fallback["reason"],
                stored_fallback["judged_at"],
                stored_fallback.get("last_visible_at"),
            )
            actual_fallback = (
                normalized_fallback["source_instance_id"],
                normalized_fallback["source_version"],
                normalized_fallback["reason"],
                normalized_fallback["judged_at"],
                normalized_fallback.get("last_visible_at"),
            ) if normalized_fallback else None
            if expected_fallback != actual_fallback:
                problems.append(f"回退凭据不一致: version={version}, org_id={org_id}")
    return problems
