"""SQLite checkpoint storage of committed packaging state (requirement 7).

Only an explicit :meth:`Checkpoint.commit` writes durable state.  Rejected or
in-flight revisions never touch the database, so a forced kill always leaves
the last committed project recoverable.  Each commit is a single transaction
plus a frame-hash row used to prove post-recovery pixel identity.
"""

from __future__ import annotations

import json
import sqlite3


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS commits (
    revision_id TEXT PRIMARY KEY,
    baseline INTEGER NOT NULL,
    committed_at TEXT NOT NULL DEFAULT (datetime('now')),
    project_json TEXT NOT NULL,
    geometry_version INTEGER NOT NULL,
    affected_tiles TEXT NOT NULL,
    frame_hashes TEXT NOT NULL
);
"""


class Checkpoint:
    def __init__(self, db_path: str):
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    def commit(self, revision_id: str, baseline: int, project_dict: dict,
               geometry_version: int, affected_tiles: list[tuple[int, int]],
               frame_hashes: dict[int, str]) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO commits "
                "(revision_id, baseline, project_json, geometry_version, "
                "affected_tiles, frame_hashes) VALUES (?, ?, ?, ?, ?, ?)",
                (revision_id, baseline, json.dumps(project_dict),
                 geometry_version, json.dumps(affected_tiles),
                 json.dumps(frame_hashes, sort_keys=True)),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                ("latest_revision", revision_id),
            )

    def latest(self) -> dict | None:
        row = self.conn.execute(
            "SELECT revision_id, baseline, project_json, geometry_version, "
            "affected_tiles, frame_hashes, committed_at FROM commits "
            "ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return {
            "revision_id": row[0],
            "baseline": row[1],
            "project": json.loads(row[2]),
            "geometry_version": row[3],
            "affected_tiles": json.loads(row[4]),
            "frame_hashes": json.loads(row[5]),
            "committed_at": row[6],
        }

    def reset(self) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM commits")
            self.conn.execute("DELETE FROM meta")
