"""业务要求8: SQLite 快照持久化, 支持中断后按版本恢复与查询."""

import json
import os
import sqlite3
import threading
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS batches (
    version INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL,
    received_at REAL NOT NULL,
    span_count INTEGER NOT NULL,
    event_count INTEGER NOT NULL,
    retract_count INTEGER NOT NULL DEFAULT 0,
    payload_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS spans (
    trace_id TEXT NOT NULL,
    span_id TEXT NOT NULL,
    parent_id TEXT,
    service TEXT NOT NULL,
    operation TEXT NOT NULL,
    call_id TEXT,
    start_ms REAL NOT NULL,
    end_ms REAL NOT NULL,
    status TEXT NOT NULL,
    version INTEGER NOT NULL,
    PRIMARY KEY (trace_id, span_id)
);
CREATE TABLE IF NOT EXISTS seal_events (
    event_id TEXT PRIMARY KEY,
    trace_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    ts_ms REAL NOT NULL,
    action TEXT NOT NULL,
    version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS trace_results (
    trace_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    fingerprint TEXT NOT NULL,
    skew_digest TEXT NOT NULL,
    result_json TEXT NOT NULL,
    PRIMARY KEY (trace_id, version)
);
CREATE TABLE IF NOT EXISTS skew_snapshots (
    version INTEGER PRIMARY KEY,
    snapshot_json TEXT NOT NULL
);
"""


class Store:
    def __init__(self, path):
        self.path = path
        if path != ":memory:":
            parent = os.path.dirname(os.path.abspath(path))
            if parent:
                os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    # ---- 版本 ----
    def current_version(self):
        row = self.conn.execute("SELECT COALESCE(MAX(version), 0) AS v FROM batches").fetchone()
        return int(row["v"])

    def list_versions(self):
        rows = self.conn.execute(
            "SELECT version, batch_id, received_at, span_count, event_count, retract_count "
            "FROM batches ORDER BY version"
        ).fetchall()
        return [dict(r) for r in rows]

    # ---- 批次写入 ----
    def ingest_batch(self, batch_id, spans, events, retract_ids, payload_hash):
        with self._lock, self.conn:
            version = self.current_version() + 1
            self.conn.execute(
                "INSERT INTO batches(version, batch_id, received_at, span_count, event_count,"
                " retract_count, payload_hash) VALUES (?,?,?,?,?,?,?)",
                (version, batch_id, time.time(), len(spans), len(events), len(retract_ids), payload_hash),
            )
            for span in spans:
                self.conn.execute(
                    "INSERT INTO spans(trace_id, span_id, parent_id, service, operation, call_id,"
                    " start_ms, end_ms, status, version) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        span["trace_id"], span["span_id"], span.get("parent_id"),
                        span["service"], span["operation"], span.get("call_id"),
                        span["start_ms"], span["end_ms"], span["status"], version,
                    ),
                )
            for event in events:
                self.conn.execute(
                    "INSERT OR REPLACE INTO seal_events(event_id, trace_id, request_id, ts_ms,"
                    " action, version) VALUES (?,?,?,?,?,?)",
                    (
                        event["event_id"], event["trace_id"], event["request_id"],
                        event["ts_ms"], event["action"], version,
                    ),
                )
            for span_id in retract_ids:
                self.conn.execute("DELETE FROM spans WHERE span_id = ?", (span_id,))
        return version

    # ---- 数据读取 ----
    def all_spans(self):
        rows = self.conn.execute(
            "SELECT trace_id, span_id, parent_id, service, operation, call_id,"
            " start_ms, end_ms, status FROM spans ORDER BY trace_id, span_id"
        ).fetchall()
        return [dict(r) for r in rows]

    def all_events(self):
        rows = self.conn.execute(
            "SELECT event_id, trace_id, request_id, ts_ms, action FROM seal_events"
            " ORDER BY trace_id, event_id"
        ).fetchall()
        return [dict(r) for r in rows]

    def trace_ids(self):
        rows = self.conn.execute("SELECT DISTINCT trace_id FROM spans ORDER BY trace_id").fetchall()
        return [r["trace_id"] for r in rows]

    # ---- 重建结果 ----
    def save_trace_result(self, trace_id, version, fingerprint, skew_digest, result):
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO trace_results(trace_id, version, fingerprint,"
                " skew_digest, result_json) VALUES (?,?,?,?,?)",
                (trace_id, version, fingerprint, skew_digest, json.dumps(result, ensure_ascii=False, sort_keys=True)),
            )

    def latest_trace_states(self):
        """每条 trace 最新版本结果的 (fingerprint, skew_digest, version)."""
        rows = self.conn.execute(
            "SELECT t.trace_id, t.version, t.fingerprint, t.skew_digest FROM trace_results t"
            " JOIN (SELECT trace_id, MAX(version) AS v FROM trace_results GROUP BY trace_id) m"
            " ON t.trace_id = m.trace_id AND t.version = m.v"
        ).fetchall()
        return {r["trace_id"]: dict(r) for r in rows}

    def get_trace_result(self, trace_id, version=None):
        if version is None:
            row = self.conn.execute(
                "SELECT result_json FROM trace_results WHERE trace_id = ?"
                " ORDER BY version DESC LIMIT 1",
                (trace_id,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT result_json FROM trace_results WHERE trace_id = ? AND version = ?",
                (trace_id, version),
            ).fetchone()
        if row is None:
            return None
        return json.loads(row["result_json"])

    def save_skew_snapshot(self, version, snapshot):
        with self._lock, self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO skew_snapshots(version, snapshot_json) VALUES (?,?)",
                (version, json.dumps(snapshot, ensure_ascii=False, sort_keys=True)),
            )

    def latest_skew_snapshot(self):
        row = self.conn.execute(
            "SELECT snapshot_json FROM skew_snapshots ORDER BY version DESC LIMIT 1"
        ).fetchone()
        return json.loads(row["snapshot_json"]) if row else None
