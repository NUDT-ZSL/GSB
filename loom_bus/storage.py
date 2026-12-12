"""SQLite handover store.

The store is deliberately small and local.  It keeps the latest checkpoint of
the live state, the recent stop ledger and occupancy change journal.  A killed
process can therefore expose a coherent handover view without replaying the
whole input.
"""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence


def _change_values(row: Any) -> tuple[Any, ...]:
    if isinstance(row, dict):
        return (
            int(row.get("at_time", 0)),
            row.get("event_id", ""),
            row.get("action", ""),
            row.get("stop_id", ""),
            row.get("loom_id", ""),
            row.get("axis_id", ""),
            row.get("task_id", ""),
            row.get("reason", ""),
            row.get("position", ""),
            "",
        )
    at_time, action, event_id, loom_id, axis_id, task_id, stop_id, reason, position = row
    return (
        int(at_time),
        event_id,
        action,
        stop_id,
        loom_id,
        axis_id,
        task_id,
        reason,
        position,
        "",
    )


def _change_dict(row: Sequence[Any]) -> dict[str, Any]:
    at_time, event_id, action, stop_id, loom_id, axis_id, task_id, reason, position = row
    return {
        "at_time": int(at_time or 0),
        "event_id": event_id or "",
        "action": action or "",
        "stop_id": stop_id or "",
        "loom_id": loom_id or "",
        "axis_id": axis_id or "",
        "task_id": task_id or "",
        "reason": reason or "",
        "position": position or "",
    }


_SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;
PRAGMA temp_store=FILE;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS looms (
    loom_id TEXT PRIMARY KEY,
    variety TEXT,
    state TEXT,
    current_stop_id TEXT,
    data TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stops (
    stop_id TEXT PRIMARY KEY,
    loom_id TEXT NOT NULL,
    start_time INTEGER NOT NULL,
    end_time INTEGER,
    status TEXT NOT NULL,
    step TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS stops_status_seq ON stops(status, sequence);
CREATE INDEX IF NOT EXISTS stops_loom_time ON stops(loom_id, start_time);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    loom_id TEXT NOT NULL,
    status TEXT NOT NULL,
    axis_id TEXT,
    position TEXT,
    stop_id TEXT,
    issue_time INTEGER,
    suspend_time INTEGER,
    cancel_time INTEGER,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS tasks_loom ON tasks(loom_id, status);

CREATE TABLE IF NOT EXISTS occupancy (
    axis_id TEXT PRIMARY KEY,
    loom_id TEXT NOT NULL,
    position TEXT,
    task_id TEXT,
    stop_id TEXT,
    since_time INTEGER,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS occupancy_loom ON occupancy(loom_id);

CREATE TABLE IF NOT EXISTS occupancy_changes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at_time INTEGER NOT NULL,
    event_id TEXT,
    action TEXT NOT NULL,
    stop_id TEXT,
    loom_id TEXT NOT NULL,
    axis_id TEXT,
    task_id TEXT,
    reason TEXT,
    position TEXT,
    data TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS change_stop ON occupancy_changes(stop_id);
CREATE INDEX IF NOT EXISTS change_axis_time ON occupancy_changes(axis_id, at_time);
"""


class HandoverStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.executescript(_SCHEMA)
        change_columns = {
            str(row[1])
            for row in self.connection.execute(
                "PRAGMA table_info(occupancy_changes)"
            ).fetchall()
        }
        if "event_id" not in change_columns:
            self.connection.execute(
                "ALTER TABLE occupancy_changes ADD COLUMN event_id TEXT"
            )
        if "position" not in change_columns:
            self.connection.execute(
                "ALTER TABLE occupancy_changes ADD COLUMN position TEXT"
            )
        self.connection.commit()
        self._inserted_changes = 0

    def close(self) -> None:
        self.connection.close()

    def reset(self) -> None:
        self.connection.executescript(
            """
            BEGIN;
            DELETE FROM meta;
            DELETE FROM looms;
            DELETE FROM stops;
            DELETE FROM tasks;
            DELETE FROM occupancy;
            DELETE FROM occupancy_changes;
            COMMIT;
            """
        )

    def set_meta(self, key: str, value: Any) -> None:
        payload = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        self.connection.execute(
            "INSERT INTO meta(key,value) VALUES(?,?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, payload),
        )

    def get_meta(self, key: str, default: Any = None) -> Any:
        row = self.connection.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        return row[0]

    def get_json(self, key: str, default: Any = None) -> Any:
        raw = self.get_meta(key)
        if raw is None:
            return default
        try:
            return json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            return default

    def checkpoint(
        self,
        *,
        cursor: bytes,
        cursor_time: int,
        stops: Sequence[dict[str, Any]],
        looms: Sequence[dict[str, Any]],
        tasks: Sequence[dict[str, Any]],
        occupancy: Sequence[dict[str, Any]],
        changes: Sequence[dict[str, Any]],
        output_state: dict[str, Any] | None = None,
        stop_sequence: int = 0,
        prune_before: int | None = None,
    ) -> None:
        conn = self.connection
        try:
            conn.execute("BEGIN")
            for row in stops:
                conn.execute(
                    "INSERT INTO stops(stop_id,loom_id,start_time,end_time,status,step,sequence,data) "
                    "VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(stop_id) DO UPDATE SET "
                    "loom_id=excluded.loom_id,start_time=excluded.start_time,end_time=excluded.end_time,"
                    "status=excluded.status,step=excluded.step,sequence=excluded.sequence,data=excluded.data",
                    (
                        row["stop_id"],
                        row["loom_id"],
                        int(row["start_time"]),
                        row.get("end_time"),
                        row["status"],
                        row["step"],
                        int(row["sequence"]),
                        json.dumps(row, ensure_ascii=False, separators=(",", ":")),
                    ),
                )
            for row in looms:
                conn.execute(
                    "INSERT INTO looms(loom_id,variety,state,current_stop_id,data) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(loom_id) DO UPDATE SET variety=excluded.variety,state=excluded.state,"
                    "current_stop_id=excluded.current_stop_id,data=excluded.data",
                    (
                        row["loom_id"],
                        row.get("variety", ""),
                        row.get("state", "idle"),
                        row.get("current_stop_id", ""),
                        json.dumps(row, ensure_ascii=False, separators=(",", ":")),
                    ),
                )

            conn.execute("DELETE FROM tasks")
            conn.executemany(
                "INSERT INTO tasks(task_id,loom_id,status,axis_id,position,stop_id,issue_time,suspend_time,cancel_time,data) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                [
                    (
                        row["task_id"],
                        row["loom_id"],
                        row["status"],
                        row.get("axis_id", ""),
                        row.get("position", ""),
                        row.get("stop_id", ""),
                        row.get("issue_time"),
                        row.get("suspend_time"),
                        row.get("cancel_time"),
                        json.dumps(row, ensure_ascii=False, separators=(",", ":")),
                    )
                    for row in tasks
                ],
            )

            conn.execute("DELETE FROM occupancy")
            conn.executemany(
                "INSERT INTO occupancy(axis_id,loom_id,position,task_id,stop_id,since_time,data) "
                "VALUES(?,?,?,?,?,?,?)",
                [
                    (
                        row["axis_id"],
                        row["loom_id"],
                        row.get("position", ""),
                        row.get("task_id", ""),
                        row.get("stop_id", ""),
                        row.get("since_time"),
                        json.dumps(row, ensure_ascii=False, separators=(",", ":")),
                    )
                    for row in occupancy
                ],
            )

            if changes:
                conn.executemany(
                    "INSERT INTO occupancy_changes(at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position,data) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?)",
                    [
                        _change_values(row)
                        for row in changes
                    ],
                )
                self._inserted_changes += len(changes)

            if prune_before is not None:
                old_stop_ids = [
                    row[0]
                    for row in conn.execute(
                        "SELECT stop_id FROM stops WHERE status='completed' AND sequence < ?",
                        (int(prune_before),),
                    ).fetchall()
                ]
                if old_stop_ids:
                    placeholders = ",".join("?" for _ in old_stop_ids)
                    conn.execute(
                        f"DELETE FROM occupancy_changes WHERE stop_id IN ({placeholders})",
                        old_stop_ids,
                    )
                conn.execute(
                    "DELETE FROM stops WHERE status='completed' AND sequence < ?",
                    (int(prune_before),),
                )

            self.set_meta("cursor_b64", __import__("base64").b64encode(cursor).decode("ascii"))
            self.set_meta("cursor_time", str(int(cursor_time)))
            self.set_meta("stop_sequence", str(int(stop_sequence)))
            if output_state is not None:
                self.set_meta(
                    "output_state",
                    json.dumps(output_state, ensure_ascii=False, separators=(",", ":")),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    def load_stops(self) -> list[dict[str, Any]]:
        rows = self.connection.execute("SELECT data FROM stops ORDER BY sequence").fetchall()
        return [json.loads(row[0]) for row in rows]

    def load_looms(self) -> list[dict[str, Any]]:
        rows = self.connection.execute("SELECT data FROM looms ORDER BY loom_id").fetchall()
        return [json.loads(row[0]) for row in rows]

    def load_tasks(self) -> list[dict[str, Any]]:
        rows = self.connection.execute("SELECT data FROM tasks ORDER BY task_id").fetchall()
        return [json.loads(row[0]) for row in rows]

    def load_occupancy(self) -> list[dict[str, Any]]:
        rows = self.connection.execute("SELECT data FROM occupancy ORDER BY loom_id,axis_id").fetchall()
        return [json.loads(row[0]) for row in rows]

    def load_cursor(self) -> tuple[bytes, int] | None:
        import base64

        raw = self.get_meta("cursor_b64")
        if not raw:
            return None
        try:
            return base64.b64decode(raw), int(self.get_meta("cursor_time", "0"))
        except (ValueError, TypeError):
            return None

    def changed_axis(self, axis_id: str, limit: int = 50) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
            "FROM occupancy_changes WHERE axis_id=? ORDER BY id DESC LIMIT ?",
            (axis_id, int(limit)),
        ).fetchall()
        return [_change_dict(row) for row in rows]

    def export_changes(self, limit: int | None = None) -> list[dict[str, Any]]:
        sql = (
            "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
            "FROM occupancy_changes ORDER BY id"
        )
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql = (
                "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
                "FROM (SELECT id,at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
                "FROM occupancy_changes ORDER BY id DESC LIMIT ?) ORDER BY id"
            )
            params = (int(limit),)
        rows = self.connection.execute(sql, params).fetchall()
        return [_change_dict(row) for row in rows]

    def iter_changes(self, limit: int | None = None) -> Iterable[dict[str, Any]]:
        sql = (
            "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
            "FROM occupancy_changes ORDER BY id"
        )
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql = (
                "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
                "FROM (SELECT id,at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
                "FROM occupancy_changes ORDER BY id DESC LIMIT ?) ORDER BY id"
            )
            params = (int(limit),)
        cursor = self.connection.execute(sql, params)
        for row in cursor:
            yield _change_dict(row)

    def query_loom(self, loom_id: str) -> dict[str, Any]:
        loom = self.connection.execute(
            "SELECT data FROM looms WHERE loom_id=?", (loom_id,)
        ).fetchone()
        stops = self.connection.execute(
            "SELECT data FROM stops WHERE loom_id=? ORDER BY sequence DESC LIMIT 50",
            (loom_id,),
        ).fetchall()
        occupancy = self.connection.execute(
            "SELECT data FROM occupancy WHERE loom_id=? ORDER BY axis_id",
            (loom_id,),
        ).fetchall()
        changes = self.connection.execute(
            "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
            "FROM occupancy_changes WHERE loom_id=? ORDER BY id DESC LIMIT 100",
            (loom_id,),
        ).fetchall()
        return {
            "loom": json.loads(loom[0]) if loom else None,
            "stops": [json.loads(row[0]) for row in stops],
            "occupancy": [json.loads(row[0]) for row in occupancy],
            "recent_occupancy_changes": [_change_dict(row) for row in changes],
        }

    def query_axis(self, axis_id: str) -> dict[str, Any]:
        current = self.connection.execute(
            "SELECT data FROM occupancy WHERE axis_id=?", (axis_id,)
        ).fetchone()
        changes = self.connection.execute(
            "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
            "FROM occupancy_changes WHERE axis_id=? ORDER BY id DESC LIMIT 100",
            (axis_id,),
        ).fetchall()
        return {
            "axis_id": axis_id,
            "current": json.loads(current[0]) if current else None,
            "segments_and_changes": [_change_dict(row) for row in changes],
        }

    def handover_data(self, recent_changes_limit: int = 10_000) -> dict[str, Any]:
        released = self.connection.execute(
            "SELECT stop_id,loom_id,start_time,end_time,step FROM stops "
            "WHERE status='completed' ORDER BY sequence"
        ).fetchall()
        pending = self.connection.execute(
            "SELECT stop_id,loom_id,start_time,end_time,step FROM stops "
            "WHERE status!='completed' ORDER BY sequence"
        ).fetchall()
        occupancy = self.load_occupancy()
        change_rows = self.connection.execute(
            "SELECT at_time,event_id,action,stop_id,loom_id,axis_id,task_id,reason,position "
            "FROM occupancy_changes ORDER BY id DESC LIMIT ?",
            (int(recent_changes_limit),),
        ).fetchall()
        changes = [_change_dict(row) for row in change_rows]
        try:
            axis_count = self.connection.execute(
                "SELECT COALESCE(SUM(json_array_length(json_extract(data,'$.released_occupancy'))),0) "
                "FROM stops WHERE status='completed'"
            ).fetchone()[0]
        except sqlite3.OperationalError:
            axis_count = 0
        return {
            "schema": "loom-handover-v1",
            "retained_stop_count": len(released) + len(pending),
            "released_stop_count": len(released),
            "pending_stop_count": len(pending),
            "released_set": [
                {
                    "stop_id": row[0],
                    "loom_id": row[1],
                    "start_time": row[2],
                    "end_time": row[3],
                    "step": row[4],
                }
                for row in released
            ],
            "occupying_set": [
                {
                    "stop_id": row[0],
                    "loom_id": row[1],
                    "start_time": row[2],
                    "step": row[4],
                }
                for row in pending
            ],
            "released_axis_assignment_count": axis_count,
            "released_axis_assignments_file": "handover_released_axes.jsonl",
            "current_occupancy": occupancy,
            "recent_occupancy_changes": changes,
        }

    def iter_released_axes(self) -> Iterable[dict[str, Any]]:
        cursor = self.connection.execute(
            "SELECT data FROM stops WHERE status='completed' ORDER BY sequence"
        )
        for (raw,) in cursor:
            stop = json.loads(raw)
            for item in stop.get("released_occupancy", []):
                yield {
                    "stop_id": stop["stop_id"],
                    "loom_id": stop["loom_id"],
                    "axis_id": item.get("axis_id", ""),
                    "position": item.get("position", ""),
                    "task_id": item.get("task_id", ""),
                    "at_time": item.get("at_time"),
                    "event_id": item.get("event_id", ""),
                    "reason": item.get("reason", ""),
                }
