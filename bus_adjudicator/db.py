"""SQLite 建表与批量写入工具。"""

from __future__ import annotations

import sqlite3
from typing import Iterable, Sequence

SCHEMA = """
CREATE TABLE run_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE input_messages (
    msg_index INTEGER PRIMARY KEY,
    message_id TEXT NOT NULL UNIQUE,
    category INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    priority INTEGER NOT NULL,
    arrival_tick INTEGER NOT NULL,
    payload_bytes INTEGER NOT NULL
);

CREATE TABLE input_groups (
    group_id INTEGER PRIMARY KEY,
    quota_weight INTEGER NOT NULL,
    quota_tier TEXT NOT NULL
);

CREATE TABLE dispatch_seq (
    tick INTEGER NOT NULL,
    seq_in_tick INTEGER NOT NULL,
    slot_no INTEGER NOT NULL,
    msg_index INTEGER NOT NULL,
    message_id TEXT NOT NULL,
    group_id INTEGER NOT NULL,
    priority INTEGER NOT NULL,
    category INTEGER NOT NULL,
    attempt_no INTEGER NOT NULL,
    credit_after INTEGER NOT NULL,
    PRIMARY KEY (tick, seq_in_tick)
);
CREATE INDEX idx_dispatch_group ON dispatch_seq(group_id, tick);
CREATE INDEX idx_dispatch_msg ON dispatch_seq(msg_index);

CREATE TABLE message_trace (
    msg_index INTEGER PRIMARY KEY,
    message_id TEXT NOT NULL,
    group_id INTEGER NOT NULL,
    category INTEGER NOT NULL,
    priority INTEGER NOT NULL,
    arrival_tick INTEGER NOT NULL,
    payload_bytes INTEGER NOT NULL,
    first_enqueue_tick INTEGER NOT NULL,
    enq_seq INTEGER NOT NULL,
    dispatch_attempts INTEGER NOT NULL,
    preempted_count INTEGER NOT NULL,
    completed_tick INTEGER,
    final_state TEXT NOT NULL,
    redelivery_required INTEGER NOT NULL
);

CREATE TABLE preemptions (
    decl_id TEXT NOT NULL,
    tick INTEGER NOT NULL,
    preemptor_index INTEGER NOT NULL,
    preemptor_id TEXT NOT NULL,
    victim_index INTEGER NOT NULL,
    victim_id TEXT NOT NULL,
    preemptor_priority INTEGER NOT NULL,
    victim_priority INTEGER NOT NULL,
    priority_relation TEXT NOT NULL,
    verdict TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    requeue_tick INTEGER,
    requeue_position INTEGER,
    redelivered_tick INTEGER,
    basis_complete INTEGER NOT NULL,
    PRIMARY KEY (decl_id)
);
CREATE INDEX idx_preempt_victim ON preemptions(victim_index);
CREATE INDEX idx_preempt_group ON preemptions(preemptor_index);

CREATE TABLE preemption_queue_snapshot (
    decl_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    msg_index INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    priority INTEGER NOT NULL,
    enq_seq INTEGER NOT NULL,
    PRIMARY KEY (decl_id, position)
);

CREATE TABLE debt_ledger (
    ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
    tick INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    delta_scaled INTEGER NOT NULL,
    credit_after INTEGER NOT NULL,
    reason TEXT NOT NULL
);
CREATE INDEX idx_debt_group ON debt_ledger(group_id, tick);

CREATE TABLE group_summary (
    group_id INTEGER PRIMARY KEY,
    quota_weight INTEGER NOT NULL,
    quota_tier TEXT NOT NULL,
    total_messages INTEGER NOT NULL,
    delivered_messages INTEGER NOT NULL,
    preempted_suffered INTEGER NOT NULL,
    final_debt_scaled INTEGER NOT NULL,
    debt_bound_scaled INTEGER NOT NULL,
    debt_in_bound INTEGER NOT NULL,
    max_backlog_idle_ticks INTEGER NOT NULL,
    starve_threshold_ticks INTEGER NOT NULL,
    starved INTEGER NOT NULL,
    delivery_share REAL NOT NULL
);

CREATE TABLE backlog_snapshot (
    tick INTEGER NOT NULL,
    group_id INTEGER NOT NULL,
    queued_count INTEGER NOT NULL,
    queued_bytes INTEGER NOT NULL,
    inflight_count INTEGER NOT NULL,
    inflight_bytes INTEGER NOT NULL,
    undelivered_count INTEGER NOT NULL,
    undelivered_bytes INTEGER NOT NULL,
    quota_weight INTEGER NOT NULL,
    quota_tier TEXT NOT NULL,
    PRIMARY KEY (tick, group_id)
);

CREATE TABLE quota_tier_summary (
    quota_tier TEXT PRIMARY KEY,
    quota_weight_min INTEGER NOT NULL,
    quota_weight_max INTEGER NOT NULL,
    group_count INTEGER NOT NULL
);

CREATE TABLE findings (
    finding_id INTEGER PRIMARY KEY AUTOINCREMENT,
    severity TEXT NOT NULL,
    code TEXT NOT NULL,
    tick INTEGER,
    msg_index INTEGER,
    detail TEXT NOT NULL
);
CREATE INDEX idx_findings_code ON findings(code);

CREATE TABLE run_metrics (
    metric TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE VIEW v_group_delivery AS
SELECT d.tick, d.seq_in_tick, d.slot_no, d.message_id, d.group_id,
       d.priority, d.category, d.attempt_no
FROM dispatch_seq d
ORDER BY d.group_id, d.tick, d.seq_in_tick;

CREATE VIEW v_message_preempt AS
SELECT p.decl_id, p.tick, p.preemptor_id, p.victim_id,
       p.priority_relation, p.verdict, p.requeue_tick,
       p.requeue_position, p.redelivered_tick
FROM preemptions p;
"""


def open_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=MEMORY")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-16384")  # 16 MiB 页缓存
    conn.execute("PRAGMA mmap_size=0")
    conn.execute("PRAGMA page_size=4096")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)


class BatchWriter:
    """分批 executemany，避免在内存里攒全量结果。"""

    def __init__(self, conn: sqlite3.Connection, sql: str, batch: int = 4096):
        self.conn = conn
        self.sql = sql
        self.batch = batch
        self.rows: list[tuple] = []

    def add(self, row: Sequence) -> None:
        self.rows.append(tuple(row))
        if len(self.rows) >= self.batch:
            self.flush()

    def extend(self, rows: Iterable[Sequence]) -> None:
        for row in rows:
            self.add(row)

    def flush(self) -> None:
        if self.rows:
            self.conn.executemany(self.sql, self.rows)
            self.rows.clear()
