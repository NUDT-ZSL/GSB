from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .model import Event, Generation


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS generations (
    generation_id TEXT PRIMARY KEY,
    stage_no INTEGER NOT NULL,
    stage_code TEXT NOT NULL,
    stage_name TEXT NOT NULL,
    gen_seq INTEGER NOT NULL UNIQUE,
    status TEXT NOT NULL,
    opened_at REAL NOT NULL,
    deadline_at REAL,
    release_at REAL,
    trigger TEXT,
    release_basis TEXT,
    release_event_id TEXT,
    participants_json TEXT NOT NULL,
    arrived_json TEXT NOT NULL,
    exited_json TEXT NOT NULL,
    laggards_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS generation_members (
    generation_id TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    status TEXT NOT NULL,
    joined_at REAL,
    arrived_at REAL,
    exited_at REAL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (generation_id, terminal_id),
    FOREIGN KEY (generation_id) REFERENCES generations(generation_id)
);

CREATE TABLE IF NOT EXISTS dispatch_tasks (
    task_id INTEGER PRIMARY KEY AUTOINCREMENT,
    terminal_id TEXT NOT NULL,
    stage_no INTEGER NOT NULL,
    stage_name TEXT NOT NULL,
    barrier_generation_id TEXT NOT NULL,
    trigger_event_id TEXT,
    trigger_time REAL NOT NULL,
    reason TEXT NOT NULL,
    UNIQUE (terminal_id, stage_no),
    FOREIGN KEY (barrier_generation_id) REFERENCES generations(generation_id)
);

CREATE TABLE IF NOT EXISTS pending_confirmations (
    barrier_generation_id TEXT NOT NULL,
    stage_no INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    created_at REAL NOT NULL,
    reason TEXT NOT NULL,
    resolved_at REAL,
    late_ack_event_id TEXT,
    PRIMARY KEY (barrier_generation_id, terminal_id),
    FOREIGN KEY (barrier_generation_id) REFERENCES generations(generation_id)
);

CREATE TABLE IF NOT EXISTS frames (
    frame_no INTEGER PRIMARY KEY,
    logical_time REAL NOT NULL,
    event_index INTEGER,
    event_id TEXT,
    event_type TEXT,
    generation_id TEXT,
    state TEXT,
    decision TEXT NOT NULL,
    snapshot_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS processed_events (
    event_index INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL UNIQUE,
    logical_time REAL NOT NULL,
    event_seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    event_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_generations_stage
    ON generations(stage_no, gen_seq);
CREATE INDEX IF NOT EXISTS idx_tasks_terminal_stage
    ON dispatch_tasks(terminal_id, stage_no);
CREATE INDEX IF NOT EXISTS idx_pending_open
    ON pending_confirmations(resolved_at, terminal_id);
"""


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load(value: str | None, default: Any) -> Any:
    if value is None:
        return default
    return json.loads(value)


class LedgerDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: Any) -> None:
        if not isinstance(value, str):
            value = _dump(value)
        self.conn.execute(
            """
            INSERT INTO meta(key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )

    def load_runtime(self) -> dict[str, Any] | None:
        value = self.get_meta("runtime_state")
        if value is None:
            return None
        return json.loads(value)

    def save_runtime(self, state: dict[str, Any]) -> None:
        self.set_meta("runtime_state", state)

    def record_event(self, event: Event) -> None:
        self.conn.execute(
            """
            INSERT INTO processed_events(
                event_index, event_id, logical_time, event_seq,
                event_type, terminal_id, event_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event.index,
                event.event_id,
                event.logical_time,
                event.seq,
                event.type,
                event.terminal_id,
                _dump(event.fingerprint_dict()),
            ),
        )

    def upsert_generation(self, generation: Generation) -> None:
        if generation.release_snapshot is None:
            participants = sorted(generation.members)
            arrived = self._member_details(generation, "arrived")
            exited = self._member_details(generation, "exited")
            laggards = generation.laggards
            evidence: dict[str, Any] = {}
        else:
            snapshot = generation.release_snapshot
            participants = list(snapshot.get("participants", []))
            arrived = list(snapshot.get("arrived", []))
            exited = list(snapshot.get("exited", []))
            laggards = list(snapshot.get("laggards", []))
            evidence = dict(snapshot.get("evidence", {}))

        self.conn.execute(
            """
            INSERT INTO generations(
                generation_id, stage_no, stage_code, stage_name, gen_seq,
                status, opened_at, deadline_at, release_at, trigger,
                release_basis, release_event_id, participants_json,
                arrived_json, exited_json, laggards_json, evidence_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(generation_id) DO UPDATE SET
                status = excluded.status,
                deadline_at = excluded.deadline_at,
                release_at = excluded.release_at,
                trigger = excluded.trigger,
                release_basis = excluded.release_basis,
                release_event_id = excluded.release_event_id,
                participants_json = excluded.participants_json,
                arrived_json = excluded.arrived_json,
                exited_json = excluded.exited_json,
                laggards_json = excluded.laggards_json,
                evidence_json = excluded.evidence_json
            """,
            (
                generation.generation_id,
                generation.stage_no,
                generation.stage_code,
                generation.stage_name,
                generation.gen_seq,
                generation.status,
                generation.opened_at,
                generation.deadline_at,
                generation.release_at,
                generation.trigger,
                generation.release_basis,
                generation.release_event_id,
                _dump(participants),
                _dump(arrived),
                _dump(exited),
                _dump(laggards),
                _dump(evidence),
            ),
        )

        self.conn.execute(
            "DELETE FROM generation_members WHERE generation_id = ?",
            (generation.generation_id,),
        )
        for terminal_id, member in sorted(generation.members.items()):
            self.conn.execute(
                """
                INSERT INTO generation_members(
                    generation_id, terminal_id, status, joined_at,
                    arrived_at, exited_at, detail_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    generation.generation_id,
                    terminal_id,
                    member.status,
                    member.joined_at,
                    member.arrived_at,
                    member.exited_at,
                    _dump(member.to_dict()),
                ),
            )

    @staticmethod
    def _member_details(
        generation: Generation, status: str
    ) -> list[dict[str, Any]]:
        details: list[dict[str, Any]] = []
        for terminal_id in sorted(generation.members):
            member = generation.members[terminal_id]
            if member.status != status:
                continue
            item: dict[str, Any] = {"terminal_id": terminal_id}
            if member.arrived_at is not None:
                item["at"] = member.arrived_at
            if member.ack_event_id is not None:
                item["event_id"] = member.ack_event_id
            if member.exited_at is not None:
                item["at"] = member.exited_at
            if member.exit_event_id is not None:
                item["event_id"] = member.exit_event_id
            if member.exit_reason is not None:
                item["reason"] = member.exit_reason
            details.append(item)
        return details

    def insert_frame(self, snapshot: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO frames(
                frame_no, logical_time, event_index, event_id, event_type,
                generation_id, state, decision, snapshot_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot["frame_no"],
                snapshot["logical_time"],
                snapshot.get("event_index"),
                snapshot.get("event_id"),
                snapshot.get("event_type"),
                snapshot.get("generation_id"),
                snapshot.get("state"),
                snapshot["decision"],
                _dump(snapshot),
            ),
        )

    def insert_task(
        self,
        terminal_id: str,
        stage_no: int,
        stage_name: str,
        barrier_generation_id: str,
        trigger_event_id: str | None,
        trigger_time: int | float,
        reason: str,
    ) -> bool:
        before = self.conn.total_changes
        self.conn.execute(
            """
            INSERT OR IGNORE INTO dispatch_tasks(
                terminal_id, stage_no, stage_name, barrier_generation_id,
                trigger_event_id, trigger_time, reason
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                terminal_id,
                stage_no,
                stage_name,
                barrier_generation_id,
                trigger_event_id,
                trigger_time,
                reason,
            ),
        )
        return self.conn.total_changes > before

    def upsert_pending_confirmation(
        self,
        barrier_generation_id: str,
        stage_no: int,
        terminal_id: str,
        created_at: int | float,
        reason: str,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO pending_confirmations(
                barrier_generation_id, stage_no, terminal_id,
                created_at, reason
            ) VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(barrier_generation_id, terminal_id) DO NOTHING
            """,
            (barrier_generation_id, stage_no, terminal_id, created_at, reason),
        )

    def resolve_pending_confirmation(
        self,
        barrier_generation_id: str,
        terminal_id: str,
        resolved_at: int | float,
        late_ack_event_id: str,
    ) -> bool:
        cursor = self.conn.execute(
            """
            UPDATE pending_confirmations
            SET resolved_at = ?, late_ack_event_id = ?
            WHERE barrier_generation_id = ?
              AND terminal_id = ?
              AND resolved_at IS NULL
            """,
            (
                resolved_at,
                late_ack_event_id,
                barrier_generation_id,
                terminal_id,
            ),
        )
        return cursor.rowcount > 0

    def queued_for_terminal(
        self, terminal_id: str
    ) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT barrier_generation_id, stage_no, resolved_at, late_ack_event_id
            FROM pending_confirmations
            WHERE terminal_id = ?
            ORDER BY stage_no, barrier_generation_id
            """,
            (terminal_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def task_count(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) AS count FROM dispatch_tasks").fetchone()
        return int(row["count"])

    def processed_event_count(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS count FROM processed_events"
        ).fetchone()
        return int(row["count"])

    def build_report(self) -> dict[str, Any]:
        generation_rows = self.conn.execute(
            "SELECT * FROM generations ORDER BY gen_seq"
        ).fetchall()
        generations: list[dict[str, Any]] = []
        for row in generation_rows:
            members = self.conn.execute(
                """
                SELECT terminal_id, status, joined_at, arrived_at, exited_at, detail_json
                FROM generation_members
                WHERE generation_id = ?
                ORDER BY terminal_id
                """,
                (row["generation_id"],),
            ).fetchall()
            generations.append(
                {
                    "generation_id": row["generation_id"],
                    "stage_no": row["stage_no"],
                    "stage_code": row["stage_code"],
                    "stage_name": row["stage_name"],
                    "gen_seq": row["gen_seq"],
                    "status": row["status"],
                    "opened_at": row["opened_at"],
                    "deadline_at": row["deadline_at"],
                    "release_at": row["release_at"],
                    "trigger": row["trigger"],
                    "release_basis": row["release_basis"],
                    "release_event_id": row["release_event_id"],
                    "participants": _load(row["participants_json"], []),
                    "arrived": _load(row["arrived_json"], []),
                    "exited": _load(row["exited_json"], []),
                    "laggards": _load(row["laggards_json"], []),
                    "evidence": _load(row["evidence_json"], {}),
                    "members": [
                        {
                            "terminal_id": member["terminal_id"],
                            "status": member["status"],
                            "joined_at": member["joined_at"],
                            "arrived_at": member["arrived_at"],
                            "exited_at": member["exited_at"],
                            "detail": _load(member["detail_json"], {}),
                        }
                        for member in members
                    ],
                }
            )

        task_rows = self.conn.execute(
            """
            SELECT task_id, terminal_id, stage_no, stage_name,
                   barrier_generation_id, trigger_event_id, trigger_time, reason
            FROM dispatch_tasks
            ORDER BY task_id
            """
        ).fetchall()
        dispatch_plan = [dict(row) for row in task_rows]

        pending_rows = self.conn.execute(
            """
            SELECT barrier_generation_id, stage_no, terminal_id, created_at,
                   reason, resolved_at, late_ack_event_id
            FROM pending_confirmations
            ORDER BY stage_no, terminal_id
            """
        ).fetchall()
        pending_confirmations = [dict(row) for row in pending_rows]

        frame_rows = self.conn.execute(
            "SELECT snapshot_json FROM frames ORDER BY frame_no"
        ).fetchall()
        frames = [_load(row["snapshot_json"], {}) for row in frame_rows]

        event_rows = self.conn.execute(
            "SELECT event_index, event_id FROM processed_events ORDER BY event_index"
        ).fetchall()
        return {
            "generations": generations,
            "dispatch_plan": dispatch_plan,
            "pending_confirmations": pending_confirmations,
            "frames": frames,
            "processed_events": [dict(row) for row in event_rows],
        }
