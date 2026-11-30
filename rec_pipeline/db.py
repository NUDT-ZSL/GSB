"""本地 SQLite 曝光日志库 (仅使用标准库 sqlite3)。

表结构:
  events       通过校验的曝光事件, request_id 唯一
  quarantine   被隔离的坏记录与原因
  run_meta     切分边界、模型工件、增量运行记录等键值元数据
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .errors import ErrorCode, PipelineError


SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    request_id      TEXT PRIMARY KEY,
    ts              INTEGER NOT NULL,
    user_id         TEXT NOT NULL,
    user_segment    TEXT NOT NULL,
    category        TEXT NOT NULL,
    position        TEXT NOT NULL,
    clicked         INTEGER NOT NULL,
    converted       INTEGER,
    conv_observed   INTEGER NOT NULL,
    extra_json      TEXT NOT NULL,
    batch_id        TEXT NOT NULL,
    created_run     TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS idx_events_seg ON events(user_segment, category, position);

CREATE TABLE IF NOT EXISTS quarantine (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id  TEXT,
    code        TEXT NOT NULL,
    reason      TEXT NOT NULL,
    raw_json    TEXT NOT NULL,
    batch_id    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_meta (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        conn = sqlite3.connect(str(path))
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript(SCHEMA)
        conn.commit()
    except sqlite3.Error as exc:  # pragma: no cover - 环境级故障
        raise PipelineError(ErrorCode.E_DB, f"SQLite 初始化失败: {exc}") from exc
    return conn


def ping(db_path: str | Path) -> dict[str, Any]:
    """验证可写入与查询: 建临时表写入再读回, 最后清理。"""

    conn = connect(db_path)
    try:
        conn.execute("CREATE TEMP TABLE _ping(v INTEGER)")
        conn.execute("INSERT INTO _ping(v) VALUES (1)")
        got = conn.execute("SELECT v FROM _ping").fetchone()[0]
        conn.commit()
        sqlite_ver = conn.execute("SELECT sqlite_version()").fetchone()[0]
        if got != 1:
            raise PipelineError(ErrorCode.E_DB, "SQLite 写读回校验失败")
        return {"ok": True, "sqlite_version": sqlite_ver, "db_path": str(db_path)}
    finally:
        conn.close()


def upsert_meta(conn: sqlite3.Connection, key: str, value: Any, updated_at: str) -> None:
    conn.execute(
        "INSERT INTO run_meta(key, value_json, updated_at) VALUES(?,?,?) "
        "ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json, "
        "updated_at=excluded.updated_at",
        (key, json.dumps(value, ensure_ascii=False), updated_at),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    row = conn.execute("SELECT value_json FROM run_meta WHERE key=?", (key,)).fetchone()
    return json.loads(row["value_json"]) if row else default


def insert_events(conn: sqlite3.Connection, rows: Iterable[dict[str, Any]]) -> int:
    payload = [
        (
            r["request_id"],
            r["ts"],
            r["user_id"],
            r["user_segment"],
            r["category"],
            r["position"],
            int(r["clicked"]),
            None if r["converted"] is None else int(r["converted"]),
            int(r["conv_observed"]),
            json.dumps(r.get("extra", {}), ensure_ascii=False),
            r["batch_id"],
            r["created_run"],
        )
        for r in rows
    ]
    conn.executemany(
        "INSERT OR IGNORE INTO events(request_id, ts, user_id, user_segment, category, "
        "position, clicked, converted, conv_observed, extra_json, batch_id, created_run) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        payload,
    )
    return len(payload)


def insert_quarantine(
    conn: sqlite3.Connection,
    entries: Iterable[dict[str, Any]],
) -> int:
    payload = [
        (
            e.get("request_id"),
            e["code"],
            e["reason"],
            json.dumps(e.get("raw"), ensure_ascii=False, default=str),
            e["batch_id"],
        )
        for e in entries
    ]
    conn.executemany(
        "INSERT INTO quarantine(request_id, code, reason, raw_json, batch_id) "
        "VALUES (?,?,?,?,?)",
        payload,
    )
    return len(payload)


def fetch_events(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute("SELECT * FROM events ORDER BY ts, request_id").fetchall()
    out: list[dict[str, Any]] = []
    for row in rows:
        d = dict(row)
        d["extra"] = json.loads(d.pop("extra_json"))
        out.append(d)
    return out


def fetch_quarantine(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT request_id, code, reason, raw_json, batch_id FROM quarantine ORDER BY id"
    ).fetchall()
    return [dict(r) for r in rows]
