"""sqlite3 持久化层：事务日志、暂存区残留、事件与状态提交记录。"""

from __future__ import annotations

import os
import sqlite3
from typing import Any


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS containers (
    container_id  TEXT PRIMARY KEY,
    state         TEXT NOT NULL,
    initial_state TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS samples (
    barcode             TEXT PRIMARY KEY,
    container_id        TEXT NOT NULL,
    initial_container_id TEXT NOT NULL
);

-- 暂存区：两阶段提交第一阶段落盘内容，中断后可能残留
CREATE TABLE IF NOT EXISTS staging (
    action_id    TEXT NOT NULL,
    event_index  INTEGER NOT NULL,
    decl_seq     INTEGER NOT NULL,
    container_id TEXT NOT NULL,
    target_state TEXT NOT NULL,
    barcode      TEXT,
    from_container TEXT,
    to_container   TEXT,
    event_type   TEXT NOT NULL,
    PRIMARY KEY (action_id, event_index)
);

-- 事务日志：每次动作的暂存、裁决、发布、修复均追加留痕
CREATE TABLE IF NOT EXISTS txn_log (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id  TEXT NOT NULL,
    phase      TEXT NOT NULL,
    outcome    TEXT NOT NULL,
    detail     TEXT NOT NULL,
    created_at TEXT NOT NULL
);

-- 已落盘的容器状态提交记录
CREATE TABLE IF NOT EXISTS state_commits (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id    TEXT NOT NULL,
    event_index  INTEGER NOT NULL,
    container_id TEXT NOT NULL,
    target_state TEXT NOT NULL,
    barcode      TEXT,
    from_container TEXT,
    to_container   TEXT
);

-- 已发布交接事件；VOIDED 表示事件先行后被回退撤销
CREATE TABLE IF NOT EXISTS events (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id      TEXT NOT NULL,
    publish_seq    INTEGER,
    event_index    INTEGER NOT NULL,
    event_type     TEXT NOT NULL,
    barcode        TEXT,
    from_container TEXT,
    to_container   TEXT,
    target_state   TEXT,
    status         TEXT NOT NULL
);

-- 每个交接动作的最终裁决
CREATE TABLE IF NOT EXISTS action_status (
    action_id  TEXT PRIMARY KEY,
    verdict    TEXT NOT NULL,
    reason     TEXT,
    finalized  INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

-- 部分提交检出记录（修复后仍保留，供账目核对）
CREATE TABLE IF NOT EXISTS partial_findings (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id     TEXT NOT NULL,
    kind          TEXT NOT NULL,
    evidence      TEXT NOT NULL,
    repair_action TEXT NOT NULL,
    detail        TEXT NOT NULL,
    detected_at   TEXT NOT NULL
);

-- 发布序号审计发现（跳号/重号/孤儿记录）
CREATE TABLE IF NOT EXISTS audit_findings (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    action_id   TEXT NOT NULL,
    stage       TEXT NOT NULL,
    kind        TEXT NOT NULL,
    detail      TEXT NOT NULL,
    status      TEXT NOT NULL,
    created_at  TEXT NOT NULL
);

-- 失败注入只允许触发一次，恢复后不得再次引爆
CREATE TABLE IF NOT EXISTS injection_fired (
    action_id  TEXT NOT NULL,
    stage     TEXT NOT NULL,
    fired_at  TEXT NOT NULL,
    PRIMARY KEY (action_id, stage)
);

-- 进程运行与恢复履历
CREATE TABLE IF NOT EXISTS runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at   TEXT NOT NULL,
    mode         TEXT NOT NULL,
    resumed_from TEXT,
    recovered    TEXT NOT NULL,
    exit_note    TEXT
);

CREATE TABLE IF NOT EXISTS kv (
    k TEXT PRIMARY KEY,
    v TEXT NOT NULL
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    directory = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def rows_to_dicts(rows: Any) -> list[dict[str, Any]]:
    return [dict(row) for row in rows]

