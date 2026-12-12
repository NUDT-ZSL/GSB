from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .contract import QueryRequest
from .snapshot import SnapshotStore


HIT_COLUMNS = """
SELECT record_id, station_id, channel, observed_at, reading, reading_text,
       validity, validity_text, validity_state, source_file, source_line,
       detail_category, detail_reason, threshold_value, operator
"""


class RequestSequenceIndex:
    """Per-request immutable ordered record-id sequence used by stable shard cursors."""

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.db_path))
        self.connection.execute("PRAGMA synchronous=OFF")
        self.connection.execute("PRAGMA temp_store=MEMORY")
        self.connection.execute("""
        CREATE TABLE IF NOT EXISTS request_seq (
            request_id TEXT NOT NULL,
            seq INTEGER NOT NULL,
            record_id TEXT NOT NULL,
            PRIMARY KEY (request_id, seq)
        ) WITHOUT ROWID
        """)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "RequestSequenceIndex":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def ensure_request(self, request: QueryRequest, store: SnapshotStore) -> int:
        self.connection.execute("DELETE FROM request_seq WHERE request_id=?", (request.request_id,))
        where, params = store._scope(request)
        sql = f"""
        SELECT record_id FROM hits WHERE {where}
        ORDER BY observed_ts ASC, station_id ASC, channel ASC, record_id ASC
        """
        cursor = store.connection.execute(sql, params)
        batch: list[tuple[str, int, str]] = []
        count = 0
        while True:
            rows = cursor.fetchmany(5000)
            if not rows:
                break
            for row in rows:
                batch.append((request.request_id, count, str(row["record_id"])))
                count += 1
            self.connection.executemany("INSERT INTO request_seq VALUES (?, ?, ?)", batch)
            self.connection.commit()
            batch.clear()
        self.connection.commit()
        return count

    def record_ids(self, request: QueryRequest, shard_index: int) -> list[str]:
        start = max(0, shard_index * request.page_size)
        rows = self.connection.execute(
            "SELECT record_id FROM request_seq WHERE request_id=? AND seq >= ? ORDER BY seq LIMIT ?",
            (request.request_id, start, request.page_size),
        ).fetchall()
        return [str(row[0]) for row in rows]

    def fetch_shard_records(self, request: QueryRequest, shard_index: int, store: SnapshotStore) -> list[dict[str, Any]]:
        record_ids = self.record_ids(request, shard_index)
        if not record_ids:
            return []
        placeholders = ",".join("?" for _ in record_ids)
        rows = store.connection.execute(
            f"{HIT_COLUMNS} FROM hits WHERE record_id IN ({placeholders})",
            record_ids,
        ).fetchall()
        by_id = {str(row["record_id"]): row for row in rows}
        return [store.row_to_record(by_id[record_id]) for record_id in record_ids if record_id in by_id]
