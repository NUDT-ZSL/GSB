"""SQLite 持久化：恢复批次执行状态、已隔离副本区间与已应用事件。"""
from __future__ import annotations

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches(
  batch_seq   INTEGER NOT NULL,
  photo_id    TEXT    NOT NULL,
  bytes       INTEGER NOT NULL,
  tier        TEXT    NOT NULL,
  over_budget INTEGER NOT NULL DEFAULT 0,
  status      TEXT    NOT NULL DEFAULT 'pending',
  PRIMARY KEY(batch_seq, photo_id)
);
CREATE TABLE IF NOT EXISTS intervals(
  media_id    TEXT    NOT NULL,
  idx_start   INTEGER NOT NULL,
  idx_end     INTEGER NOT NULL,
  copies_json TEXT    NOT NULL,
  status      TEXT    NOT NULL DEFAULT 'isolated',
  PRIMARY KEY(media_id, idx_start, idx_end)
);
CREATE TABLE IF NOT EXISTS events(
  seq     INTEGER PRIMARY KEY,
  payload TEXT NOT NULL
);
"""


class StateDB:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def reset_plan(self, batches, intervals, events):
        cur = self.conn.cursor()
        cur.execute("DELETE FROM batches")
        cur.execute("DELETE FROM intervals")
        cur.execute("DELETE FROM events")
        self._insert_batches(cur, batches)
        self._insert_intervals(cur, intervals)
        self._insert_events(cur, events)
        self.conn.commit()

    @staticmethod
    def _insert_batches(cur, batches):
        for batch in batches:
            for photo in batch["photos"]:
                cur.execute(
                    "INSERT OR REPLACE INTO batches"
                    "(batch_seq, photo_id, bytes, tier, over_budget, status)"
                    " VALUES(?,?,?,?,?,'pending')",
                    (batch["batch_seq"], photo["photo_id"], photo["bytes"],
                     photo["tier"], 1 if batch["over_budget"] else 0))

    @staticmethod
    def _insert_intervals(cur, intervals):
        for interval in intervals:
            cur.execute(
                "INSERT OR REPLACE INTO intervals"
                "(media_id, idx_start, idx_end, copies_json, status)"
                " VALUES(?,?,?,?,'isolated')",
                (interval["media_id"], interval["copy_index_start"],
                 interval["copy_index_end"], json.dumps(interval["copies"])))

    @staticmethod
    def _insert_events(cur, events):
        for event in events:
            cur.execute("INSERT OR IGNORE INTO events(seq, payload) VALUES(?,?)",
                        (event["seq"], json.dumps(event, ensure_ascii=False)))

    def commit_batch(self, batch_seq):
        cur = self.conn.execute(
            "UPDATE batches SET status='done'"
            " WHERE batch_seq=? AND status='pending'", (batch_seq,))
        self.conn.commit()
        return cur.rowcount

    def committed_photos(self):
        rows = self.conn.execute(
            "SELECT DISTINCT photo_id FROM batches WHERE status='done'").fetchall()
        return {row[0] for row in rows}

    def batch_status(self):
        rows = self.conn.execute(
            "SELECT batch_seq, status, COUNT(*), SUM(bytes) FROM batches"
            " GROUP BY batch_seq, status ORDER BY batch_seq").fetchall()
        return [{"batch_seq": r[0], "status": r[1], "photos": r[2], "bytes": r[3]}
                for r in rows]

    def interval_keys(self):
        rows = self.conn.execute(
            "SELECT media_id, idx_start, idx_end FROM intervals").fetchall()
        return {(r[0], r[1], r[2]) for r in rows}

    def isolated_copy_set(self):
        rows = self.conn.execute("SELECT copies_json FROM intervals").fetchall()
        copies = set()
        for (payload,) in rows:
            for item in json.loads(payload):
                copies.add((item["photo_id"], item["copy_index"]))
        return copies

    def add_intervals(self, intervals):
        cur = self.conn.cursor()
        self._insert_intervals(cur, intervals)
        self.conn.commit()

    def replace_pending_batches(self, batches):
        cur = self.conn.cursor()
        cur.execute("DELETE FROM batches WHERE status='pending'")
        self._insert_batches(cur, batches)
        self.conn.commit()

    def record_events(self, events):
        cur = self.conn.cursor()
        self._insert_events(cur, events)
        self.conn.commit()

    def max_batch_seq(self):
        row = self.conn.execute("SELECT MAX(batch_seq) FROM batches").fetchone()
        return row[0] or 0
