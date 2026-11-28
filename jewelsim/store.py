"""SQLite persistence for snapshots and deterministic simulation runs."""

import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime, timezone

from .domain import validate_payload
from .errors import conflict, not_found
from .util import canonical_json, deep_copy, payload_hash


SCHEMA = """
CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    parent_id TEXT,
    label TEXT NOT NULL,
    seed INTEGER NOT NULL,
    payload_hash TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT NOT NULL,
    mode TEXT NOT NULL,
    status TEXT NOT NULL,
    result_hash TEXT NOT NULL,
    result_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY(snapshot_id) REFERENCES snapshots(snapshot_id)
);

CREATE INDEX IF NOT EXISTS idx_runs_snapshot ON runs(snapshot_id, run_id DESC);
"""


def _now():
    return datetime.now(timezone.utc).isoformat()


class Store:
    def __init__(self, path):
        self.path = path
        directory = os.path.dirname(os.path.abspath(path))
        os.makedirs(directory, exist_ok=True)
        with closing(self._connect()) as connection:
            connection.executescript(SCHEMA)
            connection.commit()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    def create_base_snapshot(self, payload, label="base"):
        validate_payload(payload)
        with closing(self._connect()) as connection:
            existing = connection.execute(
                "SELECT 1 FROM snapshots WHERE snapshot_id = 'base'"
            ).fetchone()
            if existing:
                raise conflict(
                    "E_SNAPSHOT_EXISTS",
                    "base snapshot already exists",
                    {"snapshot_id": "base"},
                )
            connection.execute(
                """
                INSERT INTO snapshots
                (snapshot_id, parent_id, label, seed, payload_hash, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    "base",
                    None,
                    label,
                    int(payload.get("seed", 0)),
                    payload_hash(payload),
                    canonical_json(payload),
                    _now(),
                ),
            )
            connection.commit()
        return self.get_snapshot("base")

    def create_snapshot(self, payload, parent_id, label="instruction snapshot"):
        validate_payload(payload)
        with closing(self._connect()) as connection:
            if parent_id is not None:
                parent = connection.execute(
                    "SELECT 1 FROM snapshots WHERE snapshot_id = ?", (parent_id,)
                ).fetchone()
                if not parent:
                    raise not_found(
                        "E_UNKNOWN_SNAPSHOT",
                        "parent snapshot does not exist",
                        {"snapshot_id": parent_id},
                    )
            row = connection.execute(
                """
                SELECT COALESCE(MAX(CAST(SUBSTR(snapshot_id, 6) AS INTEGER)), 0) + 1 AS next_id
                FROM snapshots
                WHERE snapshot_id LIKE 'snap-%'
                """
            ).fetchone()
            snapshot_id = f"snap-{int(row['next_id']):06d}"
            connection.execute(
                """
                INSERT INTO snapshots
                (snapshot_id, parent_id, label, seed, payload_hash, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    parent_id,
                    label,
                    int(payload.get("seed", 0)),
                    payload_hash(payload),
                    canonical_json(payload),
                    _now(),
                ),
            )
            connection.commit()
        return self.get_snapshot(snapshot_id)

    def get_snapshot(self, snapshot_id):
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
        if not row:
            raise not_found(
                "E_UNKNOWN_SNAPSHOT",
                "snapshot does not exist",
                {"snapshot_id": snapshot_id},
            )
        result = dict(row)
        result["payload"] = json.loads(result.pop("payload_json"))
        return result

    def list_snapshots(self):
        with closing(self._connect()) as connection:
            rows = connection.execute(
                """
                SELECT s.snapshot_id, s.parent_id, s.label, s.seed, s.payload_hash,
                       s.created_at,
                       (SELECT COUNT(*) FROM runs r WHERE r.snapshot_id = s.snapshot_id)
                           AS run_count
                FROM snapshots s
                ORDER BY s.created_at, s.snapshot_id
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def save_run(self, snapshot_id, result, mode="full"):
        if not isinstance(result, dict):
            raise TypeError("result must be a dict")
        status = result.get("status", "ok")
        run_hash = payload_hash(result)
        with closing(self._connect()) as connection:
            exists = connection.execute(
                "SELECT 1 FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            if not exists:
                raise not_found(
                    "E_UNKNOWN_SNAPSHOT",
                    "snapshot does not exist",
                    {"snapshot_id": snapshot_id},
                )
            cursor = connection.execute(
                """
                INSERT INTO runs
                (snapshot_id, mode, status, result_hash, result_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    mode,
                    status,
                    run_hash,
                    canonical_json(result),
                    _now(),
                ),
            )
            connection.commit()
            run_id = cursor.lastrowid
        return {
            "run_id": run_id,
            "snapshot_id": snapshot_id,
            "mode": mode,
            "status": status,
            "result_hash": run_hash,
        }

    def get_run(self, run_id):
        with closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT * FROM runs WHERE run_id = ?", (int(run_id),)
            ).fetchone()
        if not row:
            raise not_found("E_UNKNOWN_RUN", "run does not exist", {"run_id": run_id})
        result = dict(row)
        result["result"] = json.loads(result.pop("result_json"))
        return result

    def get_latest_run(self, snapshot_id, mode=None):
        query = "SELECT * FROM runs WHERE snapshot_id = ?"
        params = [snapshot_id]
        if mode is not None:
            query += " AND mode = ?"
            params.append(mode)
        query += " ORDER BY run_id DESC LIMIT 1"
        with closing(self._connect()) as connection:
            row = connection.execute(query, params).fetchone()
        if not row:
            return None
        result = dict(row)
        result["result"] = json.loads(result.pop("result_json"))
        return result

    def list_runs(self, snapshot_id=None, limit=50):
        query = """
            SELECT run_id, snapshot_id, mode, status, result_hash, created_at
            FROM runs
        """
        params = []
        if snapshot_id is not None:
            query += " WHERE snapshot_id = ?"
            params.append(snapshot_id)
        query += " ORDER BY run_id DESC LIMIT ?"
        params.append(int(limit))
        with closing(self._connect()) as connection:
            rows = connection.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def clone_payload(self, snapshot_id):
        return deep_copy(self.get_snapshot(snapshot_id)["payload"])
