from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .util import write_json


class StateStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path), timeout=30)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self._init_schema()

    def _init_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                fingerprint TEXT NOT NULL,
                config_json TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'active',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS connections (
                run_id TEXT NOT NULL,
                connection_id TEXT NOT NULL,
                connection_order INTEGER NOT NULL,
                status TEXT NOT NULL,
                migration_count INTEGER NOT NULL,
                checkpoint_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, connection_id)
            );
            CREATE TABLE IF NOT EXISTS migrations (
                run_id TEXT NOT NULL,
                migration_id TEXT NOT NULL,
                connection_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                record_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, migration_id)
            );
            CREATE TABLE IF NOT EXISTS stream_verdicts (
                run_id TEXT NOT NULL,
                stream_id TEXT NOT NULL,
                connection_id TEXT NOT NULL,
                verdict_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, stream_id)
            );
            CREATE TABLE IF NOT EXISTS artifact_accounts (
                run_id TEXT NOT NULL,
                artifact_id TEXT NOT NULL,
                account_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, artifact_id)
            );
            """
        )
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def initialize_run(self, run_id: str, fingerprint: str, config: dict[str, Any]) -> None:
        now = _now()
        self.connection.execute(
            """
            INSERT INTO runs(run_id, fingerprint, config_json, status, created_at, updated_at)
            VALUES (?, ?, ?, 'active', ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                fingerprint=excluded.fingerprint,
                config_json=excluded.config_json,
                updated_at=excluded.updated_at
            """,
            (run_id, fingerprint, json.dumps(config, ensure_ascii=False, sort_keys=True), now, now),
        )
        self.connection.commit()

    def mark_run_completed(self, run_id: str) -> None:
        self.connection.execute(
            "UPDATE runs SET status='completed', updated_at=? WHERE run_id=?",
            (_now(), run_id),
        )
        self.connection.commit()

    def upsert_migration(self, run_id: str, migration: dict[str, Any]) -> None:
        now = _now()
        self.connection.execute(
            """
            INSERT INTO migrations(run_id, migration_id, connection_id, seq, record_json, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id, migration_id) DO UPDATE SET
                connection_id=excluded.connection_id,
                seq=excluded.seq,
                record_json=excluded.record_json,
                updated_at=excluded.updated_at
            """,
            (
                run_id,
                migration["migration_id"],
                migration["connection_id"],
                int(migration.get("seq", 0)),
                json.dumps(migration, ensure_ascii=False, sort_keys=True),
                now,
            ),
        )
        self.connection.commit()

    def commit_connection(self, run_id: str, order: int, result: dict[str, Any]) -> None:
        now = _now()
        connection_id = result["connection_id"]
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO connections(run_id, connection_id, connection_order, status, migration_count, checkpoint_json, updated_at)
                VALUES (?, ?, ?, 'completed', ?, ?, ?)
                ON CONFLICT(run_id, connection_id) DO UPDATE SET
                    connection_order=excluded.connection_order,
                    status='completed',
                    migration_count=excluded.migration_count,
                    checkpoint_json=excluded.checkpoint_json,
                    updated_at=excluded.updated_at
                """,
                (
                    run_id,
                    connection_id,
                    order,
                    len(result["migrations"]),
                    json.dumps(result, ensure_ascii=False, sort_keys=True),
                    now,
                ),
            )
            for migration in result["migrations"]:
                self.connection.execute(
                    """
                    INSERT INTO migrations(run_id, migration_id, connection_id, seq, record_json, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, migration_id) DO UPDATE SET
                        record_json=excluded.record_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        run_id,
                        migration["migration_id"],
                        connection_id,
                        int(migration.get("seq", 0)),
                        json.dumps(migration, ensure_ascii=False, sort_keys=True),
                        now,
                    ),
                )
            for decision in result["stream_decisions"]:
                self.connection.execute(
                    """
                    INSERT INTO stream_verdicts(run_id, stream_id, connection_id, verdict_json, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(run_id, stream_id) DO UPDATE SET
                        connection_id=excluded.connection_id,
                        verdict_json=excluded.verdict_json,
                        updated_at=excluded.updated_at
                    """,
                    (
                        run_id,
                        decision["stream_id"],
                        connection_id,
                        json.dumps(decision, ensure_ascii=False, sort_keys=True),
                        now,
                    ),
                )

    def completed_connection_ids(self, run_id: str) -> list[str]:
        rows = self.connection.execute(
            "SELECT connection_id FROM connections WHERE run_id=? AND status='completed' ORDER BY connection_order",
            (run_id,),
        ).fetchall()
        return [row["connection_id"] for row in rows]

    def load_completed_results(self, run_id: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT checkpoint_json FROM connections WHERE run_id=? AND status='completed' ORDER BY connection_order",
            (run_id,),
        ).fetchall()
        return [json.loads(row["checkpoint_json"]) for row in rows]

    def migration_count(self, run_id: str) -> int:
        row = self.connection.execute("SELECT COUNT(*) AS count FROM migrations WHERE run_id=?", (run_id,)).fetchone()
        return int(row["count"])

    def stream_verdict_count(self, run_id: str) -> int:
        row = self.connection.execute("SELECT COUNT(*) AS count FROM stream_verdicts WHERE run_id=?", (run_id,)).fetchone()
        return int(row["count"])

    def replace_accounts(self, run_id: str, accounts: dict[str, Any]) -> None:
        now = _now()
        with self.connection:
            self.connection.execute("DELETE FROM artifact_accounts WHERE run_id=?", (run_id,))
            for account in accounts["artifact_accounts"]:
                self.connection.execute(
                    "INSERT INTO artifact_accounts(run_id, artifact_id, account_json, updated_at) VALUES (?, ?, ?, ?)",
                    (run_id, account["artifact_id"], json.dumps(account, ensure_ascii=False, sort_keys=True), now),
                )

    def load_accounts(self, run_id: str) -> dict[str, Any] | None:
        rows = self.connection.execute(
            "SELECT account_json FROM artifact_accounts WHERE run_id=? ORDER BY artifact_id",
            (run_id,),
        ).fetchall()
        if not rows:
            return None
        return {"artifact_accounts": [json.loads(row["account_json"]) for row in rows]}

    def export_debug_snapshot(self, run_id: str, path: str | Path) -> None:
        payload = {
            "run_id": run_id,
            "completed_connections": self.completed_connection_ids(run_id),
            "migration_count": self.migration_count(run_id),
            "stream_verdict_count": self.stream_verdict_count(run_id),
            "migrations": [
                json.loads(row["record_json"])
                for row in self.connection.execute(
                    "SELECT record_json FROM migrations WHERE run_id=? ORDER BY connection_id, seq",
                    (run_id,),
                ).fetchall()
            ],
            "stream_verdicts": [
                json.loads(row["verdict_json"])
                for row in self.connection.execute(
                    "SELECT verdict_json FROM stream_verdicts WHERE run_id=? ORDER BY connection_id, stream_id",
                    (run_id,),
                ).fetchall()
            ],
        }
        write_json(path, payload)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")
