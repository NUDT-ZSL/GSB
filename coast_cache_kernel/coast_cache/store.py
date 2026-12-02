"""SQLite 持久化：缓存条目及其模型版本归属、已应用版本事件、序列指纹。

仅使用标准库 sqlite3。数据库文件位于项目输出目录，无需外部数据库服务。
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from .kernel import CacheEntry
from .spec import key_hash

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS cache_meta (
    meta_key   TEXT PRIMARY KEY,
    meta_value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cache_entries (
    cache_key           TEXT PRIMARY KEY,
    key_hash            TEXT NOT NULL,
    region_code         TEXT NOT NULL,
    model_version       TEXT NOT NULL,
    level               INTEGER NOT NULL,
    score               REAL NOT NULL,
    feature_version     TEXT,
    entry_seq           INTEGER NOT NULL,
    created_at          REAL NOT NULL,
    last_access_at      REAL NOT NULL,
    expires_at          REAL NOT NULL,
    last_access_clock   INTEGER NOT NULL,
    last_hit_at         REAL,
    hit_count           INTEGER NOT NULL DEFAULT 0,
    first_request_id    TEXT,
    first_terminal_id   TEXT,
    first_seen_at       REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cache_entries_region_version
    ON cache_entries (region_code, model_version);

CREATE TABLE IF NOT EXISTS applied_version_events (
    event_id     TEXT PRIMARY KEY,
    event_seq    INTEGER NOT NULL,
    timestamp    REAL NOT NULL,
    event_type   TEXT NOT NULL,
    region_code  TEXT NOT NULL,
    from_version TEXT,
    to_version   TEXT NOT NULL
);
"""

META_EVENT_HASH = "event_sequence_hash"
META_SEED = "seed"
META_CAPACITY = "cache_capacity"
META_TTL = "ttl_seconds"
META_SCHEMA = "store_schema_version"
META_FINALIZED = "finalized"
META_RUN_ID = "run_id"


class EventSequenceMismatch(RuntimeError):
    """持久化快照的事件序列指纹与当前事件序列不匹配。"""

    def __init__(self, expected: str, actual: str | None):
        super().__init__(f"事件序列不匹配: expected={expected}, actual={actual}")
        self.expected = expected
        self.actual = actual


class SqliteStore:
    def __init__(self, db_path: str):
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.commit()
        self.conn.close()

    # ---- meta -----------------------------------------------------------

    def put_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO cache_meta(meta_key, meta_value) VALUES (?, ?) "
            "ON CONFLICT(meta_key) DO UPDATE SET meta_value=excluded.meta_value",
            (key, str(value)),
        )
        self.conn.commit()

    def get_meta(self, key: str) -> str | None:
        row = self.conn.execute(
            "SELECT meta_value FROM cache_meta WHERE meta_key=?", (key,)
        ).fetchone()
        return None if row is None else row["meta_value"]

    def all_meta(self) -> dict[str, str]:
        return {row["meta_key"]: row["meta_value"] for row in
                self.conn.execute("SELECT meta_key, meta_value FROM cache_meta")}

    # ---- entries --------------------------------------------------------

    def upsert_entry(self, row: dict[str, Any]) -> None:
        params = dict(row)
        params.setdefault("key_hash", key_hash(row["cache_key"]))
        self.conn.execute(
            """
            INSERT INTO cache_entries (
                cache_key, key_hash, region_code, model_version, level, score,
                feature_version, entry_seq, created_at, last_access_at, expires_at,
                last_access_clock, last_hit_at, hit_count, first_request_id,
                first_terminal_id, first_seen_at
            ) VALUES (
                :cache_key, :key_hash, :region_code, :model_version, :level, :score,
                :feature_version, :entry_seq, :created_at, :last_access_at, :expires_at,
                :last_access_clock, :last_hit_at, :hit_count, :first_request_id,
                :first_terminal_id, :first_seen_at
            )
            ON CONFLICT(cache_key) DO UPDATE SET
                key_hash=excluded.key_hash,
                region_code=excluded.region_code,
                model_version=excluded.model_version,
                level=excluded.level,
                score=excluded.score,
                feature_version=excluded.feature_version,
                entry_seq=excluded.entry_seq,
                created_at=excluded.created_at,
                last_access_at=excluded.last_access_at,
                expires_at=excluded.expires_at,
                last_access_clock=excluded.last_access_clock,
                last_hit_at=excluded.last_hit_at,
                hit_count=excluded.hit_count,
                first_request_id=excluded.first_request_id,
                first_terminal_id=excluded.first_terminal_id,
                first_seen_at=excluded.first_seen_at
            """,
            params,
        )
        self.conn.commit()

    def delete_entry(self, cache_key: str) -> None:
        self.conn.execute("DELETE FROM cache_entries WHERE cache_key=?", (cache_key,))
        self.conn.commit()

    def count_entries(self) -> int:
        return int(self.conn.execute("SELECT COUNT(*) AS n FROM cache_entries").fetchone()["n"])

    def list_entry_rows(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM cache_entries ORDER BY entry_seq").fetchall()
        return [dict(row) for row in rows]

    def list_entries(self) -> list[CacheEntry]:
        return [CacheEntry.from_row(row) for row in self.list_entry_rows()]

    # ---- events ---------------------------------------------------------

    def upsert_event(self, event: dict[str, Any], event_seq: int) -> None:
        self.conn.execute(
            """
            INSERT INTO applied_version_events (
                event_id, event_seq, timestamp, event_type, region_code,
                from_version, to_version
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_id) DO UPDATE SET
                event_seq=excluded.event_seq,
                timestamp=excluded.timestamp,
                event_type=excluded.event_type,
                region_code=excluded.region_code,
                from_version=excluded.from_version,
                to_version=excluded.to_version
            """,
            (
                event["event_id"], event_seq, float(event["timestamp"]),
                event["event_type"], event["region_code"],
                event.get("from_version"), event["to_version"],
            ),
        )
        self.conn.commit()

    def list_applied_event_ids(self) -> list[str]:
        return [row["event_id"] for row in self.conn.execute(
            "SELECT event_id FROM applied_version_events ORDER BY event_seq")]

    # ---- 恢复与快照替换 -------------------------------------------------

    def verify_event_sequence(self, expected_hash: str) -> None:
        actual = self.get_meta(META_EVENT_HASH)
        if actual != expected_hash:
            raise EventSequenceMismatch(expected_hash, actual)

    def discard_ownership_records(self) -> int:
        """整份快照版本不匹配时，丢弃旧归属记录（条目 + 事件归属）。"""
        deleted = self.count_entries()
        self.conn.execute("DELETE FROM cache_entries")
        self.conn.execute("DELETE FROM applied_version_events")
        self.conn.execute(
            "DELETE FROM cache_meta WHERE meta_key IN (?, ?)",
            (META_EVENT_HASH, META_FINALIZED),
        )
        self.conn.commit()
        return deleted

    def overwrite_event_hash_for_demo(self, foreign_hash: str) -> None:
        """验收演示：把快照的序列指纹替换为另一条版本序列的指纹。"""
        self.put_meta(META_EVENT_HASH, foreign_hash)
