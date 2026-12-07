"""SQLite 恢复进度持久化（业务要求 7）。

持久化拓扑排序结果、裁决参数与各步骤完成状态；支持中断续作，
已写入副本的步骤不得重复执行。
"""
from __future__ import annotations

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS steps (
    step_id TEXT PRIMARY KEY,
    target_node TEXT NOT NULL,
    write_bytes INTEGER NOT NULL,
    rate_bps INTEGER NOT NULL,
    gap_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    start_ts TEXT,
    end_ts TEXT,
    decision TEXT
);
CREATE TABLE IF NOT EXISTS node_snapshot (
    node_id TEXT PRIMARY KEY,
    used_bytes INTEGER NOT NULL
);
"""


class Store:
    def __init__(self, path):
        self.conn = sqlite3.connect(str(path))
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def reset(self):
        self.conn.executescript(
            "DROP TABLE IF EXISTS meta;"
            "DROP TABLE IF EXISTS steps;"
            "DROP TABLE IF EXISTS node_snapshot;" + SCHEMA
        )
        self.conn.commit()

    def set_meta(self, key, value):
        self.conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, str(value))
        )
        self.conn.commit()

    def get_meta(self, key):
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else None

    def completed_steps(self):
        return {
            row[0]
            for row in self.conn.execute("SELECT step_id FROM steps WHERE status='done'")
        }

    def mark_done(self, entry, gap_bytes, decision):
        self.conn.execute(
            "INSERT OR REPLACE INTO steps"
            "(step_id, target_node, write_bytes, rate_bps, gap_bytes, status,"
            " start_ts, end_ts, decision) VALUES(?,?,?,?,?,?,?,?,?)",
            (
                entry["step_id"],
                entry["target_node"],
                entry["write_bytes"],
                entry["rate_bps"],
                gap_bytes,
                "done",
                entry["start"],
                entry["end"],
                json.dumps(decision, ensure_ascii=False, sort_keys=True)
                if decision
                else None,
            ),
        )
        self.conn.execute(
            "INSERT OR REPLACE INTO node_snapshot(node_id, used_bytes) VALUES(?, ?)",
            (entry["target_node"], entry["used_after"]),
        )
        self.conn.commit()

    def load_node_snapshot(self):
        return {
            row[0]: row[1]
            for row in self.conn.execute("SELECT node_id, used_bytes FROM node_snapshot")
        }

    def close(self):
        self.conn.close()
