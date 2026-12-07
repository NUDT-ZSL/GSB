"""SQLite persistence: batch ledger, per-txn acks, failure/rebatch list (req. 6)."""

import json
import sqlite3

SCHEMA = [
    """
    CREATE TABLE queue_entries (
        txn_id INTEGER PRIMARY KEY,
        position INTEGER NOT NULL,
        commit_time INTEGER NOT NULL,
        wal_bytes INTEGER NOT NULL,
        cumulative_bytes INTEGER NOT NULL,
        durable INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE batches (
        batch_no INTEGER PRIMARY KEY,
        txn_ids TEXT NOT NULL,
        reason TEXT NOT NULL,
        merge_basis TEXT NOT NULL,
        window_start INTEGER NOT NULL,
        window_end INTEGER NOT NULL,
        close_time INTEGER NOT NULL,
        fsync_start INTEGER NOT NULL,
        fsync_end INTEGER NOT NULL,
        status TEXT NOT NULL,
        failed_txn_ids TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE txn_finals (
        txn_id INTEGER PRIMARY KEY,
        status TEXT NOT NULL,
        ack_time INTEGER,
        commit_time INTEGER NOT NULL,
        latency INTEGER,
        retry_count INTEGER NOT NULL,
        batch_no INTEGER
    )
    """,
    """
    CREATE TABLE failure_events (
        event_id INTEGER PRIMARY KEY,
        attempt INTEGER NOT NULL,
        batch_no INTEGER NOT NULL,
        txn_id INTEGER NOT NULL,
        retry_count_after INTEGER NOT NULL,
        outcome TEXT NOT NULL,
        requeued_at INTEGER NOT NULL
    )
    """,
]

TABLES = ["queue_entries", "batches", "txn_finals", "failure_events"]


class Ledger:
    def __init__(self, path):
        self.conn = sqlite3.connect(path)

    def rebuild(self):
        cur = self.conn.cursor()
        for t in TABLES:
            cur.execute(f"DROP TABLE IF EXISTS {t}")
        for stmt in SCHEMA:
            cur.execute(stmt)
        self.conn.commit()

    def load(self, result):
        cur = self.conn.cursor()
        for e in result.queue_entries:
            cur.execute(
                "INSERT INTO queue_entries VALUES (?,?,?,?,?,?)",
                (e["txn_id"], e["position"], e["commit_time"], e["wal_bytes"],
                 e["cumulative_bytes"], 1 if e["durable"] else 0))
        for b in result.batches:
            cur.execute(
                "INSERT INTO batches VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (b.batch_no, json.dumps(b.txn_ids), b.reason, b.merge_basis,
                 b.window_start, b.window_end, b.close_time, b.fsync_start,
                 b.fsync_end, b.status, json.dumps(b.failed_txn_ids)))
        for tid in sorted(result.finals):
            f = result.finals[tid]
            cur.execute(
                "INSERT INTO txn_finals VALUES (?,?,?,?,?,?,?)",
                (tid, f["status"], f["ack_time"], f["commit_time"],
                 f["latency"], f["retry_count"], f["batch_no"]))
        for ev in result.failure_events:
            cur.execute(
                "INSERT INTO failure_events VALUES (?,?,?,?,?,?,?)",
                (ev.event_id, ev.attempt, ev.batch_no, ev.txn_id,
                 ev.retry_count_after, ev.outcome, ev.requeued_at))
        self.conn.commit()

    def query_txn(self, txn_id):
        """Look up one transaction: batch, ack time, retries, final state."""
        cur = self.conn.cursor()
        row = cur.execute(
            "SELECT txn_id, status, ack_time, commit_time, latency, "
            "retry_count, batch_no FROM txn_finals WHERE txn_id = ?",
            (txn_id,)).fetchone()
        if row is None:
            return None
        keys = ["txn_id", "status", "ack_time", "commit_time", "latency",
                "retry_count", "batch_no"]
        rec = dict(zip(keys, row))
        rec["queue"] = cur.execute(
            "SELECT position, cumulative_bytes, durable FROM queue_entries "
            "WHERE txn_id = ?", (txn_id,)).fetchone()
        rec["failure_events"] = cur.execute(
            "SELECT event_id, batch_no, retry_count_after, outcome "
            "FROM failure_events WHERE txn_id = ? ORDER BY event_id",
            (txn_id,)).fetchall()
        return rec

    def dump(self):
        """Canonical full-content dump; identical runs must match field by field."""
        cur = self.conn.cursor()
        out = []
        for t in TABLES:
            out.append(f"== {t} ==")
            for row in cur.execute(f"SELECT * FROM {t} ORDER BY 1"):
                out.append(repr(row))
        return "\n".join(out)

    def close(self):
        self.conn.close()
