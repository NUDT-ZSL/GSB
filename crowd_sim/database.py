"""SQLite 持久化：场景、逐帧单位状态、力分量、事件与重放摘要。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .scene import Scene
from .simulator import FrameOutput


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    seed INTEGER NOT NULL,
    label TEXT NOT NULL,
    scene_json TEXT NOT NULL,
    frame_count INTEGER NOT NULL,
    state_hash TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS frames (
    run_id INTEGER NOT NULL,
    frame INTEGER NOT NULL,
    time REAL NOT NULL,
    center_x REAL NOT NULL,
    center_y REAL NOT NULL,
    PRIMARY KEY (run_id, frame),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS agent_states (
    run_id INTEGER NOT NULL,
    frame INTEGER NOT NULL,
    agent_id TEXT NOT NULL,
    pos_x REAL NOT NULL,
    pos_y REAL NOT NULL,
    vel_x REAL NOT NULL,
    vel_y REAL NOT NULL,
    speed REAL NOT NULL,
    force_json TEXT NOT NULL,
    PRIMARY KEY (run_id, frame, agent_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS events (
    run_id INTEGER NOT NULL,
    event_id INTEGER NOT NULL,
    frame INTEGER NOT NULL,
    time REAL NOT NULL,
    kind TEXT NOT NULL,
    agent_ids TEXT NOT NULL,
    positions_json TEXT NOT NULL,
    metric REAL NOT NULL,
    threshold REAL NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, event_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_agent_states ON agent_states(run_id, agent_id, frame);
CREATE INDEX IF NOT EXISTS idx_events_frame ON events(run_id, frame);
CREATE INDEX IF NOT EXISTS idx_events_kind ON events(run_id, kind);
"""


class SimulationDatabase:
    def __init__(self, path: str):
        self.path = path
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def __enter__(self) -> "SimulationDatabase":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def save_run(
        self,
        scene: Scene,
        frames: list[FrameOutput],
        state_hash: str,
        label: str,
    ) -> int:
        cursor = self.conn.cursor()
        cursor.execute(
            "INSERT INTO runs(seed, label, scene_json, frame_count, state_hash) VALUES (?, ?, ?, ?, ?)",
            (
                scene.seed,
                label,
                json.dumps(scene.to_dict(), ensure_ascii=False, sort_keys=True),
                len(frames),
                state_hash,
            ),
        )
        run_id = int(cursor.lastrowid)

        frame_rows = []
        state_rows = []
        event_rows = []
        for output in frames:
            frame_rows.append(
                (
                    run_id,
                    output.frame,
                    output.time,
                    float(output.center[0]),
                    float(output.center[1]),
                )
            )
            for agent_id in sorted(output.positions):
                position = output.positions[agent_id]
                velocity = output.velocities[agent_id]
                state_rows.append(
                    (
                        run_id,
                        output.frame,
                        agent_id,
                        float(position[0]),
                        float(position[1]),
                        float(velocity[0]),
                        float(velocity[1]),
                        float((velocity @ velocity) ** 0.5),
                        json.dumps(output.forces[agent_id], ensure_ascii=False, sort_keys=True),
                    )
                )
            for event in output.events:
                event_rows.append(
                    (
                        run_id,
                        event.event_id,
                        event.frame,
                        event.time,
                        event.kind,
                        json.dumps(event.agent_ids, ensure_ascii=False),
                        json.dumps(event.positions, ensure_ascii=False),
                        float(event.metric),
                        float(event.threshold),
                        event.reason,
                    )
                )

        self.conn.executemany(
            "INSERT INTO frames(run_id, frame, time, center_x, center_y) VALUES (?, ?, ?, ?, ?)",
            frame_rows,
        )
        self.conn.executemany(
            """INSERT INTO agent_states(run_id, frame, agent_id, pos_x, pos_y,
               vel_x, vel_y, speed, force_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            state_rows,
        )
        self.conn.executemany(
            """INSERT INTO events(run_id, event_id, frame, time, kind, agent_ids,
               positions_json, metric, threshold, reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            event_rows,
        )
        self.conn.commit()
        return run_id

    def list_runs(self) -> list[dict]:
        rows = self.conn.execute(
            "SELECT run_id, seed, label, frame_count, state_hash, created_at FROM runs ORDER BY run_id"
        ).fetchall()
        return [dict(row) for row in rows]

    def get_run(self, run_id: int) -> dict | None:
        row = self.conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return dict(row) if row else None

    def latest_run_id(self) -> int | None:
        row = self.conn.execute("SELECT MAX(run_id) AS rid FROM runs").fetchone()
        value = row["rid"]
        return int(value) if value is not None else None

    def get_frame(self, run_id: int, frame: int) -> dict | None:
        frame_row = self.conn.execute(
            "SELECT * FROM frames WHERE run_id = ? AND frame = ?", (run_id, frame)
        ).fetchone()
        if frame_row is None:
            return None
        states = [
            self._hydrate_state(row)
            for row in self.conn.execute(
                "SELECT * FROM agent_states WHERE run_id = ? AND frame = ? ORDER BY agent_id",
                (run_id, frame),
            ).fetchall()
        ]
        events = [
            self._hydrate_event(row)
            for row in self.conn.execute(
                "SELECT * FROM events WHERE run_id = ? AND frame = ? ORDER BY event_id",
                (run_id, frame),
            ).fetchall()
        ]
        return {"frame": dict(frame_row), "agents": states, "events": events}

    def get_agent_frames(self, run_id: int, agent_id: str) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM agent_states WHERE run_id = ? AND agent_id = ? ORDER BY frame",
            (run_id, agent_id),
        ).fetchall()
        return [self._hydrate_state(row) for row in rows]

    def get_agent_frame(self, run_id: int, agent_id: str, frame: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM agent_states WHERE run_id = ? AND agent_id = ? AND frame = ?",
            (run_id, agent_id, frame),
        ).fetchone()
        return self._hydrate_state(row) if row else None

    def get_event(self, run_id: int, event_id: int) -> dict | None:
        row = self.conn.execute(
            "SELECT * FROM events WHERE run_id = ? AND event_id = ?", (run_id, event_id)
        ).fetchone()
        return self._hydrate_event(row) if row else None

    def list_events(self, run_id: int, kind: str | None = None) -> list[dict]:
        if kind:
            rows = self.conn.execute(
                "SELECT * FROM events WHERE run_id = ? AND kind = ? ORDER BY event_id",
                (run_id, kind),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM events WHERE run_id = ? ORDER BY event_id", (run_id,)
            ).fetchall()
        return [self._hydrate_event(row) for row in rows]

    def events_at_frame(self, run_id: int, frame: int) -> list[dict]:
        rows = self.conn.execute(
            "SELECT * FROM events WHERE run_id = ? AND frame = ? ORDER BY event_id",
            (run_id, frame),
        ).fetchall()
        return [self._hydrate_event(row) for row in rows]

    @staticmethod
    def _hydrate_state(row: sqlite3.Row) -> dict:
        data = dict(row)
        data["forces"] = json.loads(data.pop("force_json"))
        return data

    @staticmethod
    def _hydrate_event(row: sqlite3.Row) -> dict:
        data = dict(row)
        data["agent_ids"] = json.loads(data["agent_ids"])
        data["positions"] = json.loads(data.pop("positions_json"))
        return data
