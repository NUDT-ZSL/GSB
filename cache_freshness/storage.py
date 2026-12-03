"""SQLite 持久化层：缓存条目、依赖索引与各类账本。

一个 SQLite 文件同时承载：

- ``cache_entries``：缓存检索结果（含候选 JSON、命中文献号集合、各文献版本、
  索引版本、累计命中次数与最近命中时刻）；
- ``dep_key_doc``：缓存键 -> 文献号（含当时文献版本）的依赖索引，
  建有文献号反向索引；
- ``dep_key_index``：缓存键 -> 索引版本的依赖索引，建有索引版本反向索引；
- ``invalidation_log``：每次事件/校验失效的原因、事件标识、缓存键与语种对；
- ``eviction_log``：容量淘汰记录；
- ``query_log``：每条查询的命中/回源判定流水；
- ``documents``：当前文献元数据（入库/修订事件持久化，重启后仍为最新）；
- ``state``：当前索引版本等内核状态。

缓存键与依赖记录在同一事务内写入/删除，保证二者不出现半更新。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS state (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS documents (
        doc_id TEXT PRIMARY KEY,
        language TEXT NOT NULL,
        version INTEGER NOT NULL,
        title TEXT NOT NULL,
        abstract TEXT NOT NULL,
        concept TEXT,
        payload_json TEXT NOT NULL,
        updated_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS cache_entries (
        cache_key TEXT PRIMARY KEY,
        pair_src TEXT NOT NULL,
        pair_tgt TEXT NOT NULL,
        pair TEXT NOT NULL,
        norm_query TEXT NOT NULL,
        index_version TEXT NOT NULL,
        result_json TEXT NOT NULL,
        doc_ids_json TEXT NOT NULL,
        doc_versions_json TEXT NOT NULL,
        hit_count INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        last_hit_at TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_cache_pair ON cache_entries(pair)",
    "CREATE INDEX IF NOT EXISTS idx_cache_indexver ON cache_entries(index_version)",
    """
    CREATE TABLE IF NOT EXISTS dep_key_doc (
        cache_key TEXT NOT NULL,
        doc_id TEXT NOT NULL,
        doc_version INTEGER NOT NULL,
        PRIMARY KEY (cache_key, doc_id)
    ) WITHOUT ROWID
    """,
    "CREATE INDEX IF NOT EXISTS idx_dep_doc_id ON dep_key_doc(doc_id)",
    """
    CREATE TABLE IF NOT EXISTS dep_key_index (
        cache_key TEXT NOT NULL,
        index_version TEXT NOT NULL,
        PRIMARY KEY (cache_key, index_version)
    ) WITHOUT ROWID
    """,
    "CREATE INDEX IF NOT EXISTS idx_dep_index_version ON dep_key_index(index_version)",
    """
    CREATE TABLE IF NOT EXISTS invalidation_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        invalidated_at TEXT NOT NULL,
        run_id TEXT,
        event_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        reason TEXT NOT NULL,
        scope TEXT NOT NULL,
        cache_key TEXT NOT NULL,
        pair TEXT NOT NULL,
        pair_src TEXT NOT NULL,
        pair_tgt TEXT NOT NULL,
        index_version TEXT NOT NULL,
        trigger_doc_ids_json TEXT NOT NULL DEFAULT '[]'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_inv_event ON invalidation_log(event_id)",
    "CREATE INDEX IF NOT EXISTS idx_inv_pair ON invalidation_log(pair)",
    "CREATE INDEX IF NOT EXISTS idx_inv_key ON invalidation_log(cache_key)",
    """
    CREATE TABLE IF NOT EXISTS eviction_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        evicted_at TEXT NOT NULL,
        run_id TEXT,
        cache_key TEXT NOT NULL,
        pair TEXT NOT NULL,
        pair_src TEXT NOT NULL,
        pair_tgt TEXT NOT NULL,
        index_version TEXT NOT NULL,
        hit_count INTEGER NOT NULL,
        last_hit_at TEXT NOT NULL,
        reason TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS query_log (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        query_id TEXT NOT NULL,
        queried_at TEXT NOT NULL,
        pair TEXT NOT NULL,
        cache_key TEXT NOT NULL,
        index_version TEXT NOT NULL,
        decision TEXT NOT NULL,
        source_reason TEXT NOT NULL,
        hit_count_after INTEGER,
        candidate_count INTEGER NOT NULL,
        candidate_doc_ids_json TEXT NOT NULL,
        logged_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_qlog_run ON query_log(run_id)",
    "CREATE INDEX IF NOT EXISTS idx_qlog_query ON query_log(query_id)",
]


class Database:
    """SQLite 账本封装；所有方法均为短事务，适合单进程 CLI 内核。"""

    def __init__(self, path: str | Path, reset: bool = False):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if reset and self.path.exists():
            for suffix in ("", "-wal", "-shm"):
                target = Path(str(self.path) + suffix)
                if target.exists():
                    target.unlink()
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._create_schema()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Database":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def _create_schema(self) -> None:
        with self.conn:
            for statement in SCHEMA_STATEMENTS:
                self.conn.execute(statement)

    # ------------------------------------------------------------------ state
    def get_state(self, key: str, default: Optional[str] = None) -> Optional[str]:
        row = self.conn.execute(
            "SELECT value FROM state WHERE key=?", (key,)
        ).fetchone()
        return row["value"] if row else default

    def set_state(self, key: str, value: str) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO state(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, str(value)),
            )

    # -------------------------------------------------------------- documents
    def seed_documents(self, documents: Sequence[Dict[str, Any]]) -> int:
        """首次初始化时把样本文献元数据写入文献表（仅在未播种时调用）。"""
        count = 0
        with self.conn:
            for doc in documents:
                self._upsert_document_row(doc)
                count += 1
        self.set_state("documents_seeded", "1")
        return count

    def is_documents_seeded(self) -> bool:
        return self.get_state("documents_seeded") == "1"

    def _upsert_document_row(self, doc: Dict[str, Any]) -> None:
        payload = dict(doc)
        self.conn.execute(
            """
            INSERT INTO documents(doc_id, language, version, title, abstract,
                                  concept, payload_json, updated_at)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(doc_id) DO UPDATE SET
                language=excluded.language,
                version=excluded.version,
                title=excluded.title,
                abstract=excluded.abstract,
                concept=excluded.concept,
                payload_json=excluded.payload_json,
                updated_at=excluded.updated_at
            """,
            (
                str(doc["doc_id"]),
                str(doc.get("language", "")),
                int(doc.get("version", 1)),
                str(doc.get("title", "")),
                str(doc.get("abstract", "")),
                doc.get("concept"),
                json.dumps(payload, ensure_ascii=False, sort_keys=True),
                doc.get("updated_at") or doc.get("created_at"),
            ),
        )

    def upsert_document(self, doc: Dict[str, Any]) -> None:
        with self.conn:
            self._upsert_document_row(doc)

    def get_document(self, doc_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT payload_json FROM documents WHERE doc_id=?", (doc_id,)
        ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def all_documents(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT payload_json FROM documents ORDER BY doc_id"
        ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def document_versions(self) -> Dict[str, int]:
        rows = self.conn.execute("SELECT doc_id, version FROM documents").fetchall()
        return {row["doc_id"]: int(row["version"]) for row in rows}

    def current_index_version(self, default: str) -> str:
        return self.get_state("index_version", default) or default

    def set_index_version(self, version: str) -> None:
        self.set_state("index_version", str(version))

    # ----------------------------------------------------------------- cache
    def get_entry(self, cache_key: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM cache_entries WHERE cache_key=?", (cache_key,)
        ).fetchone()
        return self._entry_to_dict(row) if row else None

    @staticmethod
    def _entry_to_dict(row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "cache_key": row["cache_key"],
            "pair_src": row["pair_src"],
            "pair_tgt": row["pair_tgt"],
            "pair": row["pair"],
            "norm_query": row["norm_query"],
            "index_version": row["index_version"],
            "result": json.loads(row["result_json"]),
            "doc_ids": json.loads(row["doc_ids_json"]),
            "doc_versions": json.loads(row["doc_versions_json"]),
            "hit_count": int(row["hit_count"]),
            "created_at": row["created_at"],
            "last_hit_at": row["last_hit_at"],
            "status": row["status"],
        }

    def put_entry(
        self,
        *,
        cache_key: str,
        pair_src: str,
        pair_tgt: str,
        pair: str,
        norm_query: str,
        index_version: str,
        result: Dict[str, Any],
        doc_versions: Dict[str, int],
        accessed_at: str,
    ) -> None:
        """写入缓存条目及其全部依赖记录（单事务）。"""
        doc_ids = sorted(doc_versions.keys())
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO cache_entries(cache_key, pair_src, pair_tgt, pair,
                    norm_query, index_version, result_json, doc_ids_json,
                    doc_versions_json, hit_count, created_at, last_hit_at, status)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, 'active')
                ON CONFLICT(cache_key) DO UPDATE SET
                    pair_src=excluded.pair_src,
                    pair_tgt=excluded.pair_tgt,
                    pair=excluded.pair,
                    norm_query=excluded.norm_query,
                    index_version=excluded.index_version,
                    result_json=excluded.result_json,
                    doc_ids_json=excluded.doc_ids_json,
                    doc_versions_json=excluded.doc_versions_json,
                    hit_count=0,
                    created_at=excluded.created_at,
                    last_hit_at=excluded.last_hit_at,
                    status='active'
                """,
                (
                    cache_key, pair_src, pair_tgt, pair, norm_query, index_version,
                    json.dumps(result, ensure_ascii=False, sort_keys=True),
                    json.dumps(doc_ids, ensure_ascii=False),
                    json.dumps(doc_versions, ensure_ascii=False, sort_keys=True),
                    accessed_at, accessed_at,
                ),
            )
            self.conn.execute(
                "DELETE FROM dep_key_doc WHERE cache_key=?", (cache_key,)
            )
            self.conn.execute(
                "DELETE FROM dep_key_index WHERE cache_key=?", (cache_key,)
            )
            for doc_id in doc_ids:
                self.conn.execute(
                    "INSERT INTO dep_key_doc(cache_key, doc_id, doc_version) "
                    "VALUES(?, ?, ?)",
                    (cache_key, doc_id, int(doc_versions[doc_id])),
                )
            self.conn.execute(
                "INSERT INTO dep_key_index(cache_key, index_version) VALUES(?, ?)",
                (cache_key, index_version),
            )

    def record_hit(self, cache_key: str, accessed_at: str) -> int:
        with self.conn:
            self.conn.execute(
                "UPDATE cache_entries SET hit_count=hit_count+1, last_hit_at=? "
                "WHERE cache_key=?",
                (accessed_at, cache_key),
            )
        row = self.conn.execute(
            "SELECT hit_count FROM cache_entries WHERE cache_key=?", (cache_key,)
        ).fetchone()
        return int(row["hit_count"]) if row else 0

    def delete_key_and_deps(self, cache_key: str) -> bool:
        """删除缓存键及其全部依赖记录；返回该键是否存在于缓存表。"""
        with self.conn:
            cursor = self.conn.execute(
                "DELETE FROM cache_entries WHERE cache_key=?", (cache_key,)
            )
            existed = cursor.rowcount > 0
            self.conn.execute(
                "DELETE FROM dep_key_doc WHERE cache_key=?", (cache_key,)
            )
            self.conn.execute(
                "DELETE FROM dep_key_index WHERE cache_key=?", (cache_key,)
            )
        return existed

    def active_cache_count(self) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS n FROM cache_entries WHERE status='active'"
        ).fetchone()
        return int(row["n"])

    def list_active_entries(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT cache_key, pair, pair_src, pair_tgt, index_version, "
            "hit_count, last_hit_at, created_at FROM cache_entries "
            "WHERE status='active' ORDER BY cache_key"
        ).fetchall()
        return [dict(row) for row in rows]

    def evict_to_capacity(
        self, capacity: int, evicted_at: str, run_id: Optional[str]
    ) -> List[Dict[str, Any]]:
        """按 (命中次数升序, 最近命中时刻升序, 键升序) 淘汰到容量以内。"""
        victims: List[Dict[str, Any]] = []
        with self.conn:
            while self.active_cache_count() > capacity:
                row = self.conn.execute(
                    """
                    SELECT cache_key, pair, pair_src, pair_tgt, index_version,
                           hit_count, last_hit_at
                    FROM cache_entries
                    WHERE status='active'
                    ORDER BY hit_count ASC, last_hit_at ASC, cache_key ASC
                    LIMIT 1
                    """
                ).fetchone()
                if row is None:
                    break
                victim = dict(row)
                self.conn.execute(
                    "DELETE FROM cache_entries WHERE cache_key=?",
                    (victim["cache_key"],),
                )
                self.conn.execute(
                    "DELETE FROM dep_key_doc WHERE cache_key=?",
                    (victim["cache_key"],),
                )
                self.conn.execute(
                    "DELETE FROM dep_key_index WHERE cache_key=?",
                    (victim["cache_key"],),
                )
                self.conn.execute(
                    """
                    INSERT INTO eviction_log(evicted_at, run_id, cache_key, pair,
                        pair_src, pair_tgt, index_version, hit_count,
                        last_hit_at, reason)
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, 'capacity_lfu_lru')
                    """,
                    (
                        evicted_at, run_id, victim["cache_key"], victim["pair"],
                        victim["pair_src"], victim["pair_tgt"],
                        victim["index_version"], victim["hit_count"],
                        victim["last_hit_at"],
                    ),
                )
                victims.append(victim)
        return victims

    # ------------------------------------------------------- reverse deps
    def reverse_keys_by_doc(self, doc_id: str) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT DISTINCT c.cache_key AS cache_key, c.pair AS pair,
                   c.pair_src AS pair_src, c.pair_tgt AS pair_tgt,
                   c.index_version AS index_version
            FROM dep_key_doc d
            JOIN cache_entries c ON c.cache_key = d.cache_key
            WHERE d.doc_id=? AND c.status='active'
            ORDER BY c.cache_key
            """,
            (doc_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def reverse_keys_by_index_version(self, index_version: str) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT DISTINCT c.cache_key AS cache_key, c.pair AS pair,
                   c.pair_src AS pair_src, c.pair_tgt AS pair_tgt,
                   c.index_version AS index_version
            FROM dep_key_index d
            JOIN cache_entries c ON c.cache_key = d.cache_key
            WHERE d.index_version=? AND c.status='active'
            ORDER BY c.cache_key
            """,
            (index_version,),
        ).fetchall()
        return [dict(row) for row in rows]

    def reverse_lookup_all(self, cache_key: str) -> Dict[str, Any]:
        entry = self.get_entry(cache_key)
        doc_rows = self.conn.execute(
            "SELECT doc_id, doc_version FROM dep_key_doc WHERE cache_key=? "
            "ORDER BY doc_id",
            (cache_key,),
        ).fetchall()
        index_rows = self.conn.execute(
            "SELECT index_version FROM dep_key_index WHERE cache_key=? "
            "ORDER BY index_version",
            (cache_key,),
        ).fetchall()
        return {
            "cache_key": cache_key,
            "entry": entry,
            "documents": [dict(row) for row in doc_rows],
            "index_versions": [row["index_version"] for row in index_rows],
        }

    # ----------------------------------------------------------- reconcile
    def all_dep_keys(self) -> List[str]:
        rows = self.conn.execute(
            "SELECT cache_key FROM dep_key_doc UNION "
            "SELECT cache_key FROM dep_key_index"
        ).fetchall()
        return sorted({row["cache_key"] for row in rows})

    def dep_doc_rows(self, cache_key: str) -> Dict[str, int]:
        rows = self.conn.execute(
            "SELECT doc_id, doc_version FROM dep_key_doc WHERE cache_key=?",
            (cache_key,),
        ).fetchall()
        return {row["doc_id"]: int(row["doc_version"]) for row in rows}

    def has_index_dep(self, cache_key: str, index_version: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM dep_key_index WHERE cache_key=? AND index_version=?",
            (cache_key, index_version),
        ).fetchone()
        return row is not None

    def purge_dep_rows_for_missing_key(self, cache_key: str) -> None:
        with self.conn:
            self.conn.execute("DELETE FROM dep_key_doc WHERE cache_key=?", (cache_key,))
            self.conn.execute("DELETE FROM dep_key_index WHERE cache_key=?", (cache_key,))

    # -------------------------------------------------------------- ledgers
    def log_invalidation(
        self,
        *,
        invalidated_at: str,
        run_id: Optional[str],
        event_id: str,
        event_type: str,
        reason: str,
        scope: str,
        cache_key: str,
        pair: str,
        pair_src: str,
        pair_tgt: str,
        index_version: str,
        trigger_doc_ids: Sequence[str],
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO invalidation_log(invalidated_at, run_id, event_id,
                    event_type, reason, scope, cache_key, pair, pair_src,
                    pair_tgt, index_version, trigger_doc_ids_json)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    invalidated_at, run_id, event_id, event_type, reason, scope,
                    cache_key, pair, pair_src, pair_tgt, index_version,
                    json.dumps(list(trigger_doc_ids), ensure_ascii=False),
                ),
            )

    def log_query(
        self,
        *,
        run_id: str,
        seq: int,
        query_id: str,
        queried_at: str,
        pair: str,
        cache_key: str,
        index_version: str,
        decision: str,
        source_reason: str,
        hit_count_after: Optional[int],
        candidate_count: int,
        candidate_doc_ids: Sequence[str],
        logged_at: str,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO query_log(run_id, seq, query_id, queried_at, pair,
                    cache_key, index_version, decision, source_reason,
                    hit_count_after, candidate_count, candidate_doc_ids_json,
                    logged_at)
                VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id, seq, query_id, queried_at, pair, cache_key,
                    index_version, decision, source_reason, hit_count_after,
                    candidate_count,
                    json.dumps(list(candidate_doc_ids), ensure_ascii=False),
                    logged_at,
                ),
            )

    def latest_removal_reason(self, cache_key: str) -> Optional[Dict[str, str]]:
        """返回该键最近一次被移除的原因（失效或淘汰），用于回源原因标注。"""
        inv = self.conn.execute(
            "SELECT invalidated_at AS at, event_id AS ref, scope AS kind, "
            "reason AS detail FROM invalidation_log WHERE cache_key=? "
            "ORDER BY invalidated_at DESC, id DESC LIMIT 1",
            (cache_key,),
        ).fetchone()
        evi = self.conn.execute(
            "SELECT evicted_at AS at, cache_key AS ref, reason AS kind, "
            "'' AS detail FROM eviction_log WHERE cache_key=? "
            "ORDER BY evicted_at DESC, id DESC LIMIT 1",
            (cache_key,),
        ).fetchone()
        candidates = [row for row in (inv, evi) if row is not None]
        if not candidates:
            return None
        latest = max(candidates, key=lambda row: (row["at"],))
        return {"kind": latest["kind"], "ref": latest["ref"], "detail": latest["detail"]}

    def invalidation_rows(self, event_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if event_id:
            rows = self.conn.execute(
                "SELECT * FROM invalidation_log WHERE event_id=? ORDER BY id",
                (event_id,),
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM invalidation_log ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    def eviction_rows(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM eviction_log ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]

    def query_rows(self, run_id: Optional[str] = None) -> List[Dict[str, Any]]:
        if run_id:
            rows = self.conn.execute(
                "SELECT * FROM query_log WHERE run_id=? ORDER BY seq",
                (run_id,),
            ).fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM query_log ORDER BY id").fetchall()
        return [dict(row) for row in rows]

    def ledger_stats(self) -> Dict[str, Any]:
        def count(sql: str, params: Sequence[Any] = ()) -> int:
            return int(self.conn.execute(sql, params).fetchone()[0])

        pair_rows = self.conn.execute(
            """
            SELECT pair,
                   SUM(CASE WHEN decision='hit' THEN 1 ELSE 0 END) AS hits,
                   SUM(CASE WHEN decision='source' THEN 1 ELSE 0 END) AS sources,
                   COUNT(*) AS queries
            FROM query_log GROUP BY pair ORDER BY pair
            """
        ).fetchall()
        inv_rows = self.conn.execute(
            "SELECT pair, COUNT(*) AS n FROM invalidation_log GROUP BY pair"
        ).fetchall()
        evi_rows = self.conn.execute(
            "SELECT pair, COUNT(*) AS n FROM eviction_log GROUP BY pair"
        ).fetchall()
        inv_by_pair = {row["pair"]: int(row["n"]) for row in inv_rows}
        evi_by_pair = {row["pair"]: int(row["n"]) for row in evi_rows}
        pairs = sorted(
            {row["pair"] for row in pair_rows}
            | set(inv_by_pair)
            | set(evi_by_pair)
        )
        per_pair = []
        for pair in pairs:
            qrow = next((row for row in pair_rows if row["pair"] == pair), None)
            per_pair.append({
                "pair": pair,
                "queries": int(qrow["queries"]) if qrow else 0,
                "hit_count": int(qrow["hits"]) if qrow else 0,
                "source_count": int(qrow["sources"]) if qrow else 0,
                "invalidated_entries": inv_by_pair.get(pair, 0),
                "evicted_entries": evi_by_pair.get(pair, 0),
            })
        return {
            "cache_entries": count(
                "SELECT COUNT(*) FROM cache_entries WHERE status='active'"
            ),
            "document_count": count("SELECT COUNT(*) FROM documents"),
            "index_version": self.current_index_version(""),
            "query_log_rows": count("SELECT COUNT(*) FROM query_log"),
            "invalidation_rows": count("SELECT COUNT(*) FROM invalidation_log"),
            "eviction_rows": count("SELECT COUNT(*) FROM eviction_log"),
            "dep_doc_rows": count("SELECT COUNT(*) FROM dep_key_doc"),
            "dep_index_rows": count("SELECT COUNT(*) FROM dep_key_index"),
            "per_pair": per_pair,
        }
