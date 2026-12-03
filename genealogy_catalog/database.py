"""SQLite persistence for immutable snapshots, cursors and cache state."""

from __future__ import annotations

import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterator

from .errors import InputError, RebuildRequired
from .model import IndexEntry, Rejection, Scope, snapshot_digest


SCHEMA_VERSION = 1


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class StoredEntry:
    snapshot_id: str
    position: int
    index_key: str
    branch: str
    lineage: str
    page_id: str
    object_id: str
    version: int
    shard: str
    source_path: str

    def public(self) -> dict[str, Any]:
        return {
            "index_key": self.index_key,
            "path": [self.branch, self.lineage, self.page_id],
            "branch": self.branch,
            "lineage": self.lineage,
            "page_id": self.page_id,
            "object_id": self.object_id,
            "version": self.version,
            "shard": self.shard,
            "position": self.position,
        }


class CatalogDB:
    def __init__(self, path: str | Path):
        self.path = Path(path).resolve()
        self.conn: sqlite3.Connection | None = None

    def open(self) -> "CatalogDB":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), timeout=30, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = FULL")
        self.conn.execute("PRAGMA busy_timeout = 30000")
        self._initialize()
        return self

    def close(self) -> None:
        if self.conn is not None:
            self.conn.close()
            self.conn = None

    def __enter__(self) -> "CatalogDB":
        return self.open()

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    @property
    def db(self) -> sqlite3.Connection:
        if self.conn is None:
            raise RuntimeError("database is not open")
        return self.conn

    def _initialize(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS snapshots (
                snapshot_id TEXT PRIMARY KEY,
                parent_snapshot_id TEXT,
                logical_time INTEGER NOT NULL,
                entry_count INTEGER NOT NULL,
                digest TEXT NOT NULL,
                index_generation INTEGER NOT NULL,
                source_pages_path TEXT,
                source_events_path TEXT,
                object_store_path TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS entries (
                snapshot_id TEXT NOT NULL,
                position INTEGER NOT NULL,
                index_key TEXT NOT NULL,
                branch TEXT NOT NULL,
                lineage TEXT NOT NULL,
                page_id TEXT NOT NULL,
                object_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                shard TEXT NOT NULL,
                source_path TEXT NOT NULL,
                PRIMARY KEY (snapshot_id, position),
                UNIQUE (snapshot_id, index_key),
                UNIQUE (snapshot_id, branch, lineage, object_id),
                FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
            );

            CREATE INDEX IF NOT EXISTS entries_scope_idx
                ON entries(snapshot_id, branch, lineage, page_id, position);

            CREATE TABLE IF NOT EXISTS rejections (
                snapshot_id TEXT NOT NULL,
                ordinal INTEGER NOT NULL,
                code TEXT NOT NULL,
                field_path TEXT NOT NULL,
                message TEXT NOT NULL,
                object_id TEXT,
                source_path TEXT NOT NULL,
                reason TEXT NOT NULL,
                PRIMARY KEY (snapshot_id, ordinal),
                FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
            );

            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                snapshot_id TEXT NOT NULL,
                scope_prefix TEXT NOT NULL,
                scope_json TEXT NOT NULL,
                scope_digest TEXT NOT NULL,
                page_size INTEGER NOT NULL,
                index_generation INTEGER NOT NULL,
                snapshot_digest TEXT NOT NULL,
                status TEXT NOT NULL,
                current_cursor_id TEXT,
                next_position INTEGER NOT NULL,
                page_no INTEGER NOT NULL,
                seen_count INTEGER NOT NULL,
                last_page_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
            );

            CREATE INDEX IF NOT EXISTS sessions_snapshot_idx ON sessions(snapshot_id);

            CREATE TABLE IF NOT EXISTS cursor_states (
                cursor_id TEXT PRIMARY KEY,
                token TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                session_id TEXT NOT NULL,
                snapshot_id TEXT NOT NULL,
                scope_digest TEXT NOT NULL,
                page_size INTEGER NOT NULL,
                from_position INTEGER NOT NULL,
                after_position INTEGER NOT NULL,
                after_key TEXT NOT NULL,
                page_count INTEGER NOT NULL,
                status TEXT NOT NULL,
                next_cursor_id TEXT,
                created_at TEXT NOT NULL,
                consumed_at TEXT,
                FOREIGN KEY (session_id) REFERENCES sessions(session_id),
                FOREIGN KEY (snapshot_id) REFERENCES snapshots(snapshot_id)
            );

            CREATE INDEX IF NOT EXISTS cursors_session_idx ON cursor_states(session_id, status);

            CREATE TABLE IF NOT EXISTS session_pages (
                session_id TEXT NOT NULL,
                page_no INTEGER NOT NULL,
                from_position INTEGER,
                to_position INTEGER,
                item_count INTEGER NOT NULL,
                items_json TEXT NOT NULL,
                next_cursor TEXT,
                created_at TEXT NOT NULL,
                PRIMARY KEY (session_id, page_no),
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            );

            CREATE TABLE IF NOT EXISTS object_cache (
                snapshot_id TEXT NOT NULL,
                index_key TEXT NOT NULL,
                object_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                payload_json TEXT NOT NULL,
                cached_at TEXT NOT NULL,
                PRIMARY KEY (snapshot_id, index_key)
            );

            CREATE TABLE IF NOT EXISTS cache_access (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_id TEXT NOT NULL,
                session_id TEXT,
                snapshot_id TEXT NOT NULL,
                branch TEXT NOT NULL,
                index_key TEXT NOT NULL,
                result TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS cache_access_operation_idx
                ON cache_access(operation_id, branch, result);

            CREATE INDEX IF NOT EXISTS cache_access_session_idx
                ON cache_access(session_id);

            CREATE TABLE IF NOT EXISTS source_reads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                operation_id TEXT NOT NULL,
                session_id TEXT,
                snapshot_id TEXT NOT NULL,
                branch TEXT NOT NULL,
                shard TEXT NOT NULL,
                object_id TEXT NOT NULL,
                version INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS source_reads_operation_idx
                ON source_reads(operation_id, branch);

            CREATE INDEX IF NOT EXISTS source_reads_session_idx
                ON source_reads(session_id);

            CREATE TABLE IF NOT EXISTS rebuild_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                snapshot_id TEXT NOT NULL,
                reason TEXT NOT NULL,
                old_digest TEXT,
                new_digest TEXT,
                index_generation INTEGER,
                created_at TEXT NOT NULL
            );
            """
        )
        current = self.get_meta("schema_version")
        if current is None:
            self.set_meta("schema_version", str(SCHEMA_VERSION))
        elif int(current) != SCHEMA_VERSION:
            raise RebuildRequired(
                "database schema version does not match this index kernel",
                {"database_schema": int(current), "kernel_schema": SCHEMA_VERSION},
            )

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield self.db
            self.db.execute("COMMIT")
        except BaseException:
            try:
                self.db.execute("ROLLBACK")
            except sqlite3.Error:
                pass
            raise

    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def set_meta(self, key: str, value: str) -> None:
        self.db.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def cursor_secret(self) -> str:
        secret = self.get_meta("cursor_secret")
        if secret is None:
            secret = uuid.uuid4().hex
            with self.transaction() as tx:
                tx.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('cursor_secret', ?)", (secret,))
            secret = self.get_meta("cursor_secret") or secret
        return secret

    def current_snapshot(self) -> str | None:
        return self.get_meta("current_snapshot")

    def snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)).fetchone()
        return None if row is None else dict(row)

    def require_snapshot(self, snapshot_id: str) -> dict[str, Any]:
        row = self.snapshot(snapshot_id)
        if row is None:
            raise InputError("snapshot does not exist", {"snapshot_id": snapshot_id})
        return row

    def snapshot_ids(self) -> list[str]:
        rows = self.db.execute(
            "SELECT snapshot_id FROM snapshots ORDER BY logical_time, created_at, snapshot_id"
        ).fetchall()
        return [str(row["snapshot_id"]) for row in rows]

    def next_generation(self) -> int:
        with self.transaction() as tx:
            current = self.get_meta("index_generation")
            value = int(current or "0") + 1
            tx.execute(
                "INSERT INTO meta(key, value) VALUES('index_generation', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(value),),
            )
            return value

    def create_snapshot(
        self,
        *,
        snapshot_id: str,
        parent_snapshot_id: str | None,
        logical_time: int,
        entries: list[IndexEntry],
        rejections: list[Rejection],
        index_generation: int,
        source_pages_path: str,
        source_events_path: str,
        object_store_path: str,
    ) -> dict[str, Any]:
        digest = snapshot_digest(entries)
        created_at = utc_now()
        with self.transaction() as tx:
            exists = tx.execute(
                "SELECT 1 FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            if exists is not None:
                raise InputError("snapshot already exists", {"snapshot_id": snapshot_id})
            tx.execute(
                """
                INSERT INTO snapshots(
                    snapshot_id, parent_snapshot_id, logical_time, entry_count,
                    digest, index_generation, source_pages_path, source_events_path,
                    object_store_path, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    parent_snapshot_id,
                    logical_time,
                    len(entries),
                    digest,
                    index_generation,
                    source_pages_path,
                    source_events_path,
                    object_store_path,
                    created_at,
                ),
            )
            self._insert_entries(tx, snapshot_id, entries)
            self._insert_rejections(tx, snapshot_id, rejections)
            tx.execute(
                "INSERT INTO meta(key, value) VALUES('current_snapshot', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (snapshot_id,),
            )
        return self.require_snapshot(snapshot_id)

    def _insert_entries(self, tx: sqlite3.Connection, snapshot_id: str, entries: list[IndexEntry]) -> None:
        for entry in entries:
            page = entry.page
            tx.execute(
                """
                INSERT INTO entries(
                    snapshot_id, position, index_key, branch, lineage, page_id,
                    object_id, version, shard, source_path
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    entry.position,
                    page.index_key,
                    page.branch,
                    page.lineage,
                    page.page_id,
                    page.object_id,
                    page.version,
                    page.shard,
                    page.source_path,
                ),
            )

    def _insert_rejections(self, tx: sqlite3.Connection, snapshot_id: str, rejections: list[Rejection]) -> None:
        for ordinal, rejection in enumerate(rejections):
            tx.execute(
                """
                INSERT INTO rejections(
                    snapshot_id, ordinal, code, field_path, message,
                    object_id, source_path, reason
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id,
                    ordinal,
                    rejection.code,
                    rejection.field_path,
                    rejection.message,
                    rejection.object_id,
                    rejection.source_path,
                    rejection.reason,
                ),
            )

    def rejections(self, snapshot_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM rejections WHERE snapshot_id = ? ORDER BY ordinal", (snapshot_id,)
        ).fetchall()
        result = []
        for row in rows:
            item = {
                "code": row["code"],
                "field_path": row["field_path"],
                "message": row["message"],
                "object_id": row["object_id"],
                "source_path": row["source_path"],
                "reason": row["reason"],
            }
            result.append(item)
        return result

    def list_entries(
        self,
        snapshot_id: str,
        scope: Scope,
        *,
        after_position: int | None = None,
        limit: int | None = None,
    ) -> list[StoredEntry]:
        clauses = ["snapshot_id = ?"]
        params: list[Any] = [snapshot_id]
        if scope.branch is not None:
            clauses.append("branch = ?")
            params.append(scope.branch)
        if scope.lineage is not None:
            clauses.append("lineage = ?")
            params.append(scope.lineage)
        if scope.page_id is not None:
            clauses.append("page_id = ?")
            params.append(scope.page_id)
        if after_position is not None:
            clauses.append("position > ?")
            params.append(after_position)
        sql = (
            "SELECT * FROM entries WHERE "
            + " AND ".join(clauses)
            + " ORDER BY position"
        )
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self.db.execute(sql, params).fetchall()
        return [self._row_to_entry(row) for row in rows]

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> StoredEntry:
        return StoredEntry(
            snapshot_id=str(row["snapshot_id"]),
            position=int(row["position"]),
            index_key=str(row["index_key"]),
            branch=str(row["branch"]),
            lineage=str(row["lineage"]),
            page_id=str(row["page_id"]),
            object_id=str(row["object_id"]),
            version=int(row["version"]),
            shard=str(row["shard"]),
            source_path=str(row["source_path"]),
        )

    def get_entry(self, snapshot_id: str, position: int) -> StoredEntry | None:
        row = self.db.execute(
            "SELECT * FROM entries WHERE snapshot_id = ? AND position = ?",
            (snapshot_id, position),
        ).fetchone()
        return None if row is None else self._row_to_entry(row)

    def entry_count(self, snapshot_id: str, scope: Scope | None = None) -> int:
        if scope is None:
            row = self.db.execute(
                "SELECT COUNT(*) AS n FROM entries WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()
            return int(row["n"])
        clauses = ["snapshot_id = ?"]
        params: list[Any] = [snapshot_id]
        if scope.branch is not None:
            clauses.append("branch = ?")
            params.append(scope.branch)
        if scope.lineage is not None:
            clauses.append("lineage = ?")
            params.append(scope.lineage)
        if scope.page_id is not None:
            clauses.append("page_id = ?")
            params.append(scope.page_id)
        row = self.db.execute(
            "SELECT COUNT(*) AS n FROM entries WHERE " + " AND ".join(clauses), params
        ).fetchone()
        return int(row["n"])

    def computed_snapshot_digest(self, snapshot_id: str) -> str:
        entries = self.list_entries(snapshot_id, Scope.parse(""))
        synthetic = [
            IndexEntry(
                position=entry.position,
                page=_DigestPage(
                    index_key=entry.index_key,
                    object_id=entry.object_id,
                    version=entry.version,
                    shard=entry.shard,
                ),
            )
            for entry in entries
        ]
        return snapshot_digest(synthetic)

    def validate_snapshot_integrity(self, snapshot_id: str) -> tuple[bool, str, str]:
        snapshot = self.require_snapshot(snapshot_id)
        stored = str(snapshot["digest"])
        computed = self.computed_snapshot_digest(snapshot_id)
        return computed == stored, stored, computed

    def replace_snapshot(
        self,
        *,
        snapshot_id: str,
        entries: list[IndexEntry],
        rejections: list[Rejection],
        index_generation: int,
        reason: str,
    ) -> tuple[str, str]:
        snapshot = self.require_snapshot(snapshot_id)
        old_digest = str(snapshot["digest"])
        new_digest = snapshot_digest(entries)
        with self.transaction() as tx:
            tx.execute("DELETE FROM entries WHERE snapshot_id = ?", (snapshot_id,))
            tx.execute("DELETE FROM rejections WHERE snapshot_id = ?", (snapshot_id,))
            self._insert_entries(tx, snapshot_id, entries)
            self._insert_rejections(tx, snapshot_id, rejections)
            tx.execute(
                """
                UPDATE snapshots
                SET entry_count = ?, digest = ?, index_generation = ?
                WHERE snapshot_id = ?
                """,
                (len(entries), new_digest, index_generation, snapshot_id),
            )
            tx.execute("DELETE FROM object_cache WHERE snapshot_id = ?", (snapshot_id,))
            tx.execute(
                """
                INSERT INTO rebuild_log(snapshot_id, reason, old_digest, new_digest,
                                        index_generation, created_at)
                VALUES(?, ?, ?, ?, ?, ?)
                """,
                (snapshot_id, reason, old_digest, new_digest, index_generation, utc_now()),
            )
        return old_digest, new_digest

    def rebuild_logs(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM rebuild_log ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def create_session(
        self,
        *,
        snapshot_id: str,
        scope: Scope,
        page_size: int,
        index_generation: int,
        snapshot_digest_value: str,
    ) -> str:
        session_id = str(uuid.uuid4())
        now = utc_now()
        with self.transaction() as tx:
            tx.execute(
                """
                INSERT INTO sessions(
                    session_id, snapshot_id, scope_prefix, scope_json, scope_digest,
                    page_size, index_generation, snapshot_digest, status,
                    current_cursor_id, next_position, page_no, seen_count,
                    last_page_json, created_at, updated_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL, 0, 0, 0, NULL, ?, ?)
                """,
                (
                    session_id,
                    snapshot_id,
                    scope.prefix,
                    _json(scope.canonical),
                    scope.digest,
                    page_size,
                    index_generation,
                    snapshot_digest_value,
                    now,
                    now,
                ),
            )
        return session_id

    def session(self, session_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        return None if row is None else dict(row)

    def require_session(self, session_id: str) -> dict[str, Any]:
        row = self.session(session_id)
        if row is None:
            raise InputError("session does not exist", {"session_id": session_id})
        return row

    def sessions(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM sessions ORDER BY created_at, session_id").fetchall()
        return [dict(row) for row in rows]

    def cursor(self, cursor_id: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM cursor_states WHERE cursor_id = ?", (cursor_id,)).fetchone()
        return None if row is None else dict(row)

    def cursor_by_hash(self, digest: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM cursor_states WHERE token_hash = ?", (digest,)).fetchone()
        return None if row is None else dict(row)

    def commit_page(
        self,
        *,
        operation_id: str,
        session_id: str,
        snapshot_id: str,
        scope: Scope,
        page_size: int,
        from_position: int | None,
        items: list[dict[str, Any]],
        new_cursor_id: str | None,
        new_cursor_token: str | None,
        new_cursor_hash: str | None,
        after_position: int | None,
        after_key: str | None,
        completed: bool,
        cache_hits: list[tuple[str, str]],
        cache_misses: list[tuple[str, str]],
        source_reads: list[tuple[str, str, str, int]],
        cache_payloads: list[tuple[str, str, str, int, str]],
        expected_old_cursor_id: str | None = None,
    ) -> dict[str, Any]:
        now = utc_now()
        session = self.require_session(session_id)
        page_no = int(session["page_no"]) + 1
        items_json = _json(items)
        with self.transaction() as tx:
            if expected_old_cursor_id is not None:
                old = tx.execute(
                    "SELECT * FROM cursor_states WHERE cursor_id = ?", (expected_old_cursor_id,)
                ).fetchone()
                if old is None or old["status"] != "active":
                    raise InputError(
                        "cursor is not active",
                        {"cursor_id": expected_old_cursor_id, "status": None if old is None else old["status"]},
                    )
                active_for_session = tx.execute(
                    "SELECT current_cursor_id FROM sessions WHERE session_id = ?", (session_id,)
                ).fetchone()
                if active_for_session is None or active_for_session["current_cursor_id"] != expected_old_cursor_id:
                    raise InputError(
                        "cursor does not match the active session position",
                        {"cursor_id": expected_old_cursor_id},
                    )
                tx.execute(
                    "UPDATE cursor_states SET status = 'consumed', consumed_at = ? WHERE cursor_id = ?",
                    (now, expected_old_cursor_id),
                )

            if new_cursor_id is not None:
                tx.execute(
                    """
                    INSERT INTO cursor_states(
                        cursor_id, token, token_hash, session_id, snapshot_id,
                        scope_digest, page_size, from_position, after_position,
                        after_key, page_count, status, next_cursor_id, created_at,
                        consumed_at
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', NULL, ?, NULL)
                    """,
                    (
                        new_cursor_id,
                        new_cursor_token,
                        new_cursor_hash,
                        session_id,
                        snapshot_id,
                        scope.digest,
                        page_size,
                        (from_position if from_position is not None else 0),
                        after_position,
                        after_key,
                        len(items),
                        now,
                    ),
                )
                if expected_old_cursor_id is not None:
                    tx.execute(
                        "UPDATE cursor_states SET next_cursor_id = ? WHERE cursor_id = ?",
                        (new_cursor_id, expected_old_cursor_id),
                    )

            tx.execute(
                """
                INSERT INTO session_pages(
                    session_id, page_no, from_position, to_position, item_count,
                    items_json, next_cursor, created_at
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    page_no,
                    from_position,
                    after_position,
                    len(items),
                    items_json,
                    new_cursor_token,
                    now,
                ),
            )
            status = "completed" if completed else "active"
            tx.execute(
                """
                UPDATE sessions
                SET status = ?, current_cursor_id = ?, next_position = ?,
                    page_no = ?, seen_count = seen_count + ?,
                    last_page_json = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (
                    status,
                    new_cursor_id,
                    (after_position + 1) if after_position is not None else 0,
                    page_no,
                    len(items),
                    items_json,
                    now,
                    session_id,
                ),
            )
            for branch, index_key in cache_hits:
                tx.execute(
                    """
                    INSERT INTO cache_access(operation_id, session_id, snapshot_id,
                                             branch, index_key, result, created_at)
                    VALUES(?, ?, ?, ?, ?, 'HIT', ?)
                    """,
                    (operation_id, session_id, snapshot_id, branch, index_key, now),
                )
            for branch, index_key in cache_misses:
                tx.execute(
                    """
                    INSERT INTO cache_access(operation_id, session_id, snapshot_id,
                                             branch, index_key, result, created_at)
                    VALUES(?, ?, ?, ?, ?, 'MISS', ?)
                    """,
                    (operation_id, session_id, snapshot_id, branch, index_key, now),
                )
            for branch, shard, object_id, version in source_reads:
                tx.execute(
                    """
                    INSERT INTO source_reads(operation_id, session_id, snapshot_id,
                                             branch, shard, object_id, version, created_at)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        operation_id,
                        session_id,
                        snapshot_id,
                        branch,
                        shard,
                        object_id,
                        version,
                        now,
                    ),
                )
            for snapshot_id_value, index_key, object_id, version, payload in cache_payloads:
                tx.execute(
                    """
                    INSERT INTO object_cache(snapshot_id, index_key, object_id,
                                             version, payload_json, cached_at)
                    VALUES(?, ?, ?, ?, ?, ?)
                    ON CONFLICT(snapshot_id, index_key) DO UPDATE SET
                        object_id = excluded.object_id,
                        version = excluded.version,
                        payload_json = excluded.payload_json,
                        cached_at = excluded.cached_at
                    """,
                    (snapshot_id_value, index_key, object_id, version, payload, now),
                )
        return {
            "session_id": session_id,
            "page_no": page_no,
            "status": "completed" if completed else "active",
            "items": items,
            "next_cursor": new_cursor_token,
        }

    def finish_rebuild_for_session(
        self,
        *,
        session_id: str,
        snapshot_digest_value: str,
        index_generation: int,
    ) -> None:
        with self.transaction() as tx:
            tx.execute(
                """
                UPDATE sessions
                SET snapshot_digest = ?, index_generation = ?, updated_at = ?
                WHERE session_id = ?
                """,
                (snapshot_digest_value, index_generation, utc_now(), session_id),
            )

    def mark_session_rebuild_required(self, session_id: str, reason: str) -> None:
        with self.transaction() as tx:
            tx.execute(
                "UPDATE sessions SET status = 'rebuild_required', updated_at = ? WHERE session_id = ?",
                (utc_now(), session_id),
            )
            tx.execute(
                """
                INSERT INTO rebuild_log(snapshot_id, reason, old_digest, new_digest,
                                        index_generation, created_at)
                SELECT snapshot_id, ?, snapshot_digest, NULL, NULL, ?
                FROM sessions WHERE session_id = ?
                """,
                (reason, utc_now(), session_id),
            )

    def commit_standalone_operation(
        self,
        *,
        operation_id: str,
        snapshot_id: str,
        cache_hits: list[tuple[str, str]],
        cache_misses: list[tuple[str, str]],
        source_reads: list[tuple[str, str, str, int]],
        cache_payloads: list[tuple[str, str, str, int, str]],
    ) -> None:
        now = utc_now()
        with self.transaction() as tx:
            for branch, index_key in cache_hits:
                tx.execute(
                    """
                    INSERT INTO cache_access(operation_id, session_id, snapshot_id,
                                             branch, index_key, result, created_at)
                    VALUES(?, NULL, ?, ?, ?, 'HIT', ?)
                    """,
                    (operation_id, snapshot_id, branch, index_key, now),
                )
            for branch, index_key in cache_misses:
                tx.execute(
                    """
                    INSERT INTO cache_access(operation_id, session_id, snapshot_id,
                                             branch, index_key, result, created_at)
                    VALUES(?, NULL, ?, ?, ?, 'MISS', ?)
                    """,
                    (operation_id, snapshot_id, branch, index_key, now),
                )
            for branch, shard, object_id, version in source_reads:
                tx.execute(
                    """
                    INSERT INTO source_reads(operation_id, session_id, snapshot_id,
                                             branch, shard, object_id, version, created_at)
                    VALUES(?, NULL, ?, ?, ?, ?, ?, ?)
                    """,
                    (operation_id, snapshot_id, branch, shard, object_id, version, now),
                )
            for snapshot_id_value, index_key, object_id, version, payload in cache_payloads:
                tx.execute(
                    """
                    INSERT INTO object_cache(snapshot_id, index_key, object_id,
                                             version, payload_json, cached_at)
                    VALUES(?, ?, ?, ?, ?, ?)
                    ON CONFLICT(snapshot_id, index_key) DO UPDATE SET
                        object_id = excluded.object_id,
                        version = excluded.version,
                        payload_json = excluded.payload_json,
                        cached_at = excluded.cached_at
                    """,
                    (snapshot_id_value, index_key, object_id, version, payload, now),
                )

    def cache_lookup(self, snapshot_id: str, index_key: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM object_cache WHERE snapshot_id = ? AND index_key = ?",
            (snapshot_id, index_key),
        ).fetchone()
        if row is None:
            return None
        return {
            "snapshot_id": row["snapshot_id"],
            "index_key": row["index_key"],
            "object_id": row["object_id"],
            "version": int(row["version"]),
            "payload": json.loads(row["payload_json"]),
        }

    def stats(self, operation_id: str) -> dict[str, Any]:
        rows = self.db.execute(
            """
            SELECT branch, result, COUNT(*) AS n
            FROM cache_access
            WHERE operation_id = ?
            GROUP BY branch, result
            """,
            (operation_id,),
        ).fetchall()
        reads = self.db.execute(
            """
            SELECT branch, COUNT(*) AS n
            FROM source_reads
            WHERE operation_id = ?
            GROUP BY branch
            """,
            (operation_id,),
        ).fetchall()
        branches: dict[str, dict[str, Any]] = {}
        for row in rows:
            branch = str(row["branch"])
            item = branches.setdefault(
                branch,
                {
                    "cache_hits": 0,
                    "cache_misses": 0,
                    "entries": 0,
                    "source_reads": 0,
                    "hit_rate": 0.0,
                    "miss_rate": 0.0,
                },
            )
            if row["result"] == "HIT":
                item["cache_hits"] += int(row["n"])
            else:
                item["cache_misses"] += int(row["n"])
        for row in reads:
            branch = str(row["branch"])
            item = branches.setdefault(
                branch,
                {
                    "cache_hits": 0,
                    "cache_misses": 0,
                    "entries": 0,
                    "source_reads": 0,
                    "hit_rate": 0.0,
                    "miss_rate": 0.0,
                },
            )
            item["source_reads"] += int(row["n"])
        total_hits = 0
        total_misses = 0
        total_reads = 0
        for item in branches.values():
            item["entries"] = item["cache_hits"] + item["cache_misses"]
            item["hit_rate"] = round(item["cache_hits"] / item["entries"], 6) if item["entries"] else 0.0
            item["miss_rate"] = round(item["cache_misses"] / item["entries"], 6) if item["entries"] else 0.0
            total_hits += item["cache_hits"]
            total_misses += item["cache_misses"]
            total_reads += item["source_reads"]
        total_entries = total_hits + total_misses
        return {
            "branches": dict(sorted(branches.items())),
            "totals": {
                "cache_hits": total_hits,
                "cache_misses": total_misses,
                "entries": total_entries,
                "source_reads": total_reads,
                "hit_rate": round(total_hits / total_entries, 6) if total_entries else 0.0,
            },
        }

    def session_stats(self, session_id: str) -> dict[str, Any]:
        rows = self.db.execute(
            """
            SELECT branch, result, COUNT(*) AS n
            FROM cache_access WHERE session_id = ? GROUP BY branch, result
            """,
            (session_id,),
        ).fetchall()
        reads = self.db.execute(
            "SELECT branch, COUNT(*) AS n FROM source_reads WHERE session_id = ? GROUP BY branch",
            (session_id,),
        ).fetchall()
        branches: dict[str, dict[str, Any]] = {}
        for row in rows:
            branch = str(row["branch"])
            item = branches.setdefault(
                branch,
                {"cache_hits": 0, "cache_misses": 0, "entries": 0, "source_reads": 0, "hit_rate": 0.0},
            )
            if row["result"] == "HIT":
                item["cache_hits"] += int(row["n"])
            else:
                item["cache_misses"] += int(row["n"])
        for row in reads:
            branch = str(row["branch"])
            item = branches.setdefault(
                branch,
                {"cache_hits": 0, "cache_misses": 0, "entries": 0, "source_reads": 0, "hit_rate": 0.0},
            )
            item["source_reads"] += int(row["n"])
        hits = 0
        misses = 0
        for item in branches.values():
            item["entries"] = item["cache_hits"] + item["cache_misses"]
            item["hit_rate"] = round(item["cache_hits"] / item["entries"], 6) if item["entries"] else 0.0
            hits += item["cache_hits"]
            misses += item["cache_misses"]
        total = hits + misses
        return {
            "branches": dict(sorted(branches.items())),
            "totals": {
                "cache_hits": hits,
                "cache_misses": misses,
                "entries": total,
                "source_reads": sum(item["source_reads"] for item in branches.values()),
                "hit_rate": round(hits / total, 6) if total else 0.0,
            },
        }

    def cache_status(self, snapshot_id: str | None = None) -> dict[str, Any]:
        if snapshot_id is None:
            total = self.db.execute("SELECT COUNT(*) AS n FROM entries").fetchone()["n"]
            cached = self.db.execute("SELECT COUNT(*) AS n FROM object_cache").fetchone()["n"]
            reads = self.db.execute("SELECT COUNT(*) AS n FROM source_reads").fetchone()["n"]
        else:
            total = self.db.execute(
                "SELECT COUNT(*) AS n FROM entries WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()["n"]
            cached = self.db.execute(
                "SELECT COUNT(*) AS n FROM object_cache WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()["n"]
            reads = self.db.execute(
                "SELECT COUNT(*) AS n FROM source_reads WHERE snapshot_id = ?", (snapshot_id,)
            ).fetchone()["n"]
        total = int(total)
        cached = int(cached)
        return {
            "snapshot_id": snapshot_id,
            "indexed_entries": total,
            "cached_entries": cached,
            "uncached_entries": max(0, total - cached),
            "cache_ratio": round(cached / total, 6) if total else 0.0,
            "source_reads": int(reads),
        }

    def clear_cache(self, snapshot_id: str | None = None) -> int:
        with self.transaction() as tx:
            if snapshot_id is None:
                row = tx.execute("SELECT COUNT(*) AS n FROM object_cache").fetchone()
                tx.execute("DELETE FROM object_cache")
            else:
                row = tx.execute(
                    "SELECT COUNT(*) AS n FROM object_cache WHERE snapshot_id = ?", (snapshot_id,)
                ).fetchone()
                tx.execute("DELETE FROM object_cache WHERE snapshot_id = ?", (snapshot_id,))
            return int(row["n"])

    def session_pages(self, session_id: str) -> list[dict[str, Any]]:
        rows = self.db.execute(
            "SELECT * FROM session_pages WHERE session_id = ? ORDER BY page_no", (session_id,)
        ).fetchall()
        return [dict(row) for row in rows]


class _DigestPage:
    """Minimal page shape accepted by snapshot_digest."""

    def __init__(self, *, index_key: str, object_id: str, version: int, shard: str):
        self.index_key = index_key
        self.object_id = object_id
        self.version = version
        self.shard = shard
