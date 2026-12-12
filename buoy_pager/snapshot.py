from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

from .contract import MISSING, OVER_LIMIT, QueryRequest, Threshold
from .inputs import canonical_source_path, iter_normalized_observations


@dataclass(frozen=True)
class ShardPlan:
    request_id: str
    hit_count: int
    page_size: int
    total_shards: int


def classify_record(record: dict[str, Any], thresholds: dict[tuple[str, str], Threshold]) -> tuple[str, str, float | None, str] | None:
    missing_reasons: list[str] = []
    if record.get("reading") is None or record.get("reading_text") is None:
        missing_reasons.append("reading_empty")
    if record.get("validity") is None or record.get("validity_text") is None:
        missing_reasons.append("validity_empty")
    if missing_reasons:
        return MISSING, ";".join(missing_reasons), None, ""

    threshold = thresholds.get((record["station_id"], record["channel"]))
    if threshold is None:
        threshold = thresholds.get(("*", record["channel"]))
    if threshold is not None and record.get("reading") is not None and threshold.matches(float(record["reading"])):
        direction = "above" if threshold.operator in {">", ">=", "gt", "gte", "high", "upper", "above"} else "below"
        return OVER_LIMIT, f"reading_{direction}_threshold", float(threshold.limit), threshold.operator
    return None


SCHEMA = """
PRAGMA journal_mode=DELETE;
PRAGMA synchronous=OFF;
PRAGMA temp_store=MEMORY;
PRAGMA cache_size=-24576;
CREATE TABLE observations (
    record_id TEXT PRIMARY KEY,
    station_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    observed_ts INTEGER NOT NULL,
    reading REAL,
    reading_text TEXT,
    validity TEXT,
    validity_text TEXT,
    validity_state TEXT,
    source_file TEXT,
    source_line INTEGER,
    source_order INTEGER
);
CREATE TABLE hits (
    record_id TEXT NOT NULL,
    station_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    observed_ts INTEGER NOT NULL,
    reading REAL,
    reading_text TEXT,
    validity TEXT,
    validity_text TEXT,
    validity_state TEXT,
    source_file TEXT,
    source_line INTEGER,
    detail_category TEXT NOT NULL,
    detail_reason TEXT NOT NULL,
    threshold_value REAL,
    operator TEXT
);
CREATE TABLE snapshot_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


def build_snapshot(
    observation_paths: Iterable[Path],
    db_path: str | Path,
    thresholds: dict[tuple[str, str], Threshold],
    *,
    source_root: str | Path = "",
    rebuild: bool = True,
) -> Path:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if rebuild and db_path.exists():
        db_path.unlink()
    for suffix in ("-wal", "-shm"):
        sidecar = Path(str(db_path) + suffix)
        if sidecar.exists():
            sidecar.unlink()

    connection = sqlite3.connect(str(db_path))
    try:
        connection.executescript(SCHEMA)
        observation_batch: list[tuple[Any, ...]] = []
        hit_batch: list[tuple[Any, ...]] = []
        total_records = 0
        total_hits = 0
        batch_size = 5000

        def flush() -> None:
            nonlocal observation_batch, hit_batch
            if observation_batch:
                connection.executemany(
                    "INSERT OR REPLACE INTO observations VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    observation_batch,
                )
            if hit_batch:
                connection.executemany(
                    "INSERT INTO hits VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    hit_batch,
                )
            connection.commit()
            observation_batch.clear()
            hit_batch.clear()

        for record in iter_normalized_observations(list(observation_paths)):
            total_records += 1
            if source_root:
                record["source_file"] = canonical_source_path(record.get("source_file", ""), source_root)
            observation_batch.append((
                record["record_id"], record["station_id"], record["channel"], record["observed_at"],
                record["observed_ts"], record["reading"], record["reading_text"], record["validity"],
                record["validity_text"], record["validity_state"], record["source_file"],
                record["source_line"], record.get("_source_order", total_records),
            ))
            classification = classify_record(record, thresholds)
            if classification is not None:
                category, reason, threshold_value, operator = classification
                total_hits += 1
                hit_batch.append((
                    record["record_id"], record["station_id"], record["channel"], record["observed_at"],
                    record["observed_ts"], record["reading"], record["reading_text"], record["validity"],
                    record["validity_text"], record["validity_state"], record["source_file"],
                    record["source_line"], category, reason, threshold_value, operator,
                ))
            if total_records % batch_size == 0:
                flush()
        flush()

        connection.execute("CREATE INDEX idx_obs_scope_order ON observations(station_id, observed_ts, channel, record_id)")
        connection.execute("CREATE INDEX idx_hit_order ON hits(detail_category, observed_ts, station_id, channel, record_id)")
        connection.execute("CREATE INDEX idx_hit_scope ON hits(station_id, observed_ts, channel, record_id)")
        connection.execute("CREATE INDEX idx_hit_channel ON hits(channel, observed_ts)")
        connection.execute("CREATE INDEX idx_hit_record_id ON hits(record_id)")
        connection.execute("INSERT OR REPLACE INTO snapshot_meta VALUES ('record_count', ?)", (str(total_records),))
        connection.execute("INSERT OR REPLACE INTO snapshot_meta VALUES ('hit_count', ?)", (str(total_hits),))
        connection.execute("INSERT OR REPLACE INTO snapshot_meta VALUES ('source_root', ?)", (str(source_root),))
        connection.commit()
        connection.execute("PRAGMA analysis_limit=400")
        connection.execute("ANALYZE")
        connection.commit()
        return db_path
    finally:
        connection.close()


def ensure_snapshot_indexes(db_path: str | Path) -> None:
    """Add indexes needed by request-sequence shard lookups to older snapshots."""
    connection = sqlite3.connect(str(db_path))
    try:
        connection.execute("CREATE INDEX IF NOT EXISTS idx_hit_record_id ON hits(record_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_hit_order ON hits(detail_category, observed_ts, station_id, channel, record_id)")
        connection.execute("CREATE INDEX IF NOT EXISTS idx_hit_scope ON hits(station_id, observed_ts, channel, record_id)")
        connection.commit()
    finally:
        connection.close()


class SnapshotStore:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        if not self.db_path.exists():
            raise FileNotFoundError(f"snapshot database missing: {self.db_path}")
        self.connection = sqlite3.connect(f"file:{self.db_path.as_posix()}?mode=ro", uri=True, check_same_thread=False)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA query_only=ON")
        self.connection.execute("PRAGMA cache_size=-24576")
        self.connection.execute("PRAGMA mmap_size=0")

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SnapshotStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def meta(self, key: str, default: str = "") -> str:
        row = self.connection.execute("SELECT value FROM snapshot_meta WHERE key=?", (key,)).fetchone()
        return str(row["value"]) if row else default

    def _scope(self, request: QueryRequest) -> tuple[str, list[Any]]:
        clauses = ["observed_ts >= ?", "observed_ts < ?", "detail_category IN ({})".format(",".join("?" for _ in request.kinds))]
        params: list[Any] = [request.start_ts, request.end_ts, *request.kinds]
        if request.station_ids is not None:
            clauses.append("station_id IN ({})".format(",".join("?" for _ in request.station_ids)))
            params.extend(request.station_ids)
        if request.channels is not None:
            clauses.append("channel IN ({})".format(",".join("?" for _ in request.channels)))
            params.extend(request.channels)
        return " AND ".join(clauses), params

    def plan(self, request: QueryRequest) -> ShardPlan:
        where, params = self._scope(request)
        row = self.connection.execute(f"SELECT COUNT(*) AS count FROM hits WHERE {where}", params).fetchone()
        hit_count = int(row["count"])
        page_size = max(1, request.page_size)
        return ShardPlan(request.request_id, hit_count, page_size, (hit_count + page_size - 1) // page_size)

    def fetch_shard_rows(self, request: QueryRequest, shard_index: int, plan: ShardPlan | None = None) -> list[sqlite3.Row]:
        plan = plan or self.plan(request)
        if shard_index < 0 or shard_index >= plan.total_shards:
            raise IndexError(f"shard {shard_index} out of range for {request.request_id} total={plan.total_shards}")
        where, params = self._scope(request)
        offset = shard_index * plan.page_size
        sql = f"""
        SELECT record_id, station_id, channel, observed_at, reading, reading_text,
               validity, validity_text, validity_state, source_file, source_line,
               detail_category, detail_reason, threshold_value, operator
        FROM hits WHERE {where}
        ORDER BY observed_ts ASC, station_id ASC, channel ASC, record_id ASC
        LIMIT ? OFFSET ?
        """
        return list(self.connection.execute(sql, [*params, plan.page_size, offset]).fetchall())

    @staticmethod
    def row_to_record(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "record_id": row["record_id"],
            "station_id": row["station_id"],
            "channel": row["channel"],
            "observed_at": row["observed_at"],
            "reading": row["reading"],
            "reading_text": row["reading_text"],
            "validity": row["validity"],
            "validity_state": row["validity_state"],
            "source_file": row["source_file"],
            "source_line": row["source_line"],
            "detail_category": row["detail_category"],
            "detail_reason": row["detail_reason"],
            "threshold": row["threshold_value"],
            "operator": row["operator"],
        }

    def fetch_shard(self, request: QueryRequest, shard_index: int, plan: ShardPlan | None = None) -> list[dict[str, Any]]:
        return [self.row_to_record(row) for row in self.fetch_shard_rows(request, shard_index, plan)]

    def fetch_keyset_page(
        self,
        request: QueryRequest,
        last_key: tuple[Any, ...] | None,
        page_size: int | None = None,
    ) -> tuple[list[dict[str, Any]], tuple[Any, ...] | None]:
        where, params = self._scope(request)
        page_size = max(1, page_size or request.page_size)
        select_columns = """
        SELECT record_id, station_id, channel, observed_at, reading, reading_text,
               validity, validity_text, validity_state, source_file, source_line,
               detail_category, detail_reason, threshold_value, operator,
               observed_ts
        """
        order = "ORDER BY observed_ts ASC, station_id ASC, channel ASC, record_id ASC"
        if last_key is None:
            sql = f"{select_columns} FROM hits WHERE {where} {order} LIMIT ?"
            rows = list(self.connection.execute(sql, [*params, page_size]).fetchall())
        else:
            observed_ts, station_id, channel, record_id = last_key
            cursor_clause = """
            AND (
                observed_ts > ?
                OR (observed_ts = ? AND station_id > ?)
                OR (observed_ts = ? AND station_id = ? AND channel > ?)
                OR (observed_ts = ? AND station_id = ? AND channel = ? AND record_id > ?)
            )
            """
            cursor_params = [
                observed_ts,
                observed_ts, station_id,
                observed_ts, station_id, channel,
                observed_ts, station_id, channel, record_id,
            ]
            sql = f"{select_columns} FROM hits WHERE {where} {cursor_clause} {order} LIMIT ?"
            rows = list(self.connection.execute(sql, [*params, *cursor_params, page_size]).fetchall())
        records = [self.row_to_record(row) for row in rows]
        next_key = None
        if rows:
            last_row = rows[-1]
            next_key = (
                int(last_row["observed_ts"]),
                str(last_row["station_id"]),
                str(last_row["channel"]),
                str(last_row["record_id"]),
            )
        return records, next_key

    def iter_keyset_shards(self, request: QueryRequest) -> Any:
        last_key: tuple[Any, ...] | None = None
        shard_index = 0
        while True:
            records, last_key = self.fetch_keyset_page(request, last_key)
            if not records:
                break
            yield shard_index, records
            shard_index += 1
            if len(records) < request.page_size:
                break

    def iter_expected_records(self, request: QueryRequest) -> Iterable[dict[str, Any]]:
        where, params = self._scope(request)
        sql = f"""
        SELECT record_id, station_id, channel, observed_at, reading, reading_text,
               validity, validity_text, validity_state, source_file, source_line,
               detail_category, detail_reason, threshold_value, operator
        FROM hits WHERE {where}
        ORDER BY observed_ts ASC, station_id ASC, channel ASC, record_id ASC
        """
        for row in self.connection.execute(sql, params):
            yield self.row_to_record(row)
