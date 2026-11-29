"""SQLite 存储层：工单表、设施表、缓存表、依赖索引与统计表。"""

import json
import os
import sqlite3

RESULT_COLUMNS = [
    "ticket_id",
    "building",
    "room",
    "facility_type",
    "report_time",
    "status",
    "worker_id",
    "facility_id",
    "ledger_version",
]


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS facility (
    facility_id   TEXT PRIMARY KEY,
    building      TEXT NOT NULL,
    room          TEXT NOT NULL,
    facility_type TEXT NOT NULL,
    ledger_version INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS ticket (
    ticket_id      TEXT PRIMARY KEY,
    building       TEXT NOT NULL,
    room           TEXT NOT NULL,
    facility_type  TEXT NOT NULL,
    report_time    INTEGER NOT NULL,
    status         TEXT NOT NULL,
    worker_id      TEXT NOT NULL,
    facility_id    TEXT NOT NULL,
    ledger_version INTEGER NOT NULL,
    FOREIGN KEY (facility_id) REFERENCES facility(facility_id)
);
CREATE INDEX IF NOT EXISTS idx_ticket_query
    ON ticket(building, facility_type, report_time);

CREATE TABLE IF NOT EXISTS cache_entry (
    cache_key       TEXT PRIMARY KEY,
    building        TEXT NOT NULL,
    facility_type   TEXT NOT NULL,
    time_start      INTEGER NOT NULL,
    time_end        INTEGER NOT NULL,
    result_json     TEXT NOT NULL,
    access_count    INTEGER NOT NULL DEFAULT 0,
    created_at      INTEGER NOT NULL,
    last_access_at  INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS cache_dep_ticket (
    cache_key TEXT NOT NULL,
    ticket_id TEXT NOT NULL,
    PRIMARY KEY (cache_key, ticket_id),
    FOREIGN KEY (cache_key) REFERENCES cache_entry(cache_key) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_dep_ticket_reverse
    ON cache_dep_ticket(ticket_id, cache_key);

CREATE TABLE IF NOT EXISTS cache_dep_facility (
    cache_key       TEXT NOT NULL,
    facility_id     TEXT NOT NULL,
    ledger_version  INTEGER NOT NULL,
    PRIMARY KEY (cache_key, facility_id, ledger_version),
    FOREIGN KEY (cache_key) REFERENCES cache_entry(cache_key) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_dep_facility_reverse
    ON cache_dep_facility(facility_id, ledger_version, cache_key);

CREATE TABLE IF NOT EXISTS query_stat (
    building      TEXT NOT NULL,
    facility_type TEXT NOT NULL,
    source        TEXT NOT NULL,
    request_count INTEGER NOT NULL,
    PRIMARY KEY (building, facility_type, source)
);

CREATE TABLE IF NOT EXISTS invalidation_log (
    log_id         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id       TEXT NOT NULL,
    reason         TEXT NOT NULL,
    cache_key      TEXT NOT NULL,
    ref_value      TEXT,
    event_time     INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS eviction_log (
    log_id        INTEGER PRIMARY KEY AUTOINCREMENT,
    cache_key     TEXT NOT NULL,
    access_count  INTEGER NOT NULL,
    last_access_at INTEGER NOT NULL,
    evicted_at    INTEGER NOT NULL
);
"""


def connect(db_path):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn):
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def reset_database(db_path):
    if os.path.exists(db_path):
        os.remove(db_path)


def load_jsonl(path):
    rows = []
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line:
                rows.append(json.loads(line))
    return rows


def bulk_load(conn, facilities, tickets):
    conn.executemany(
        """INSERT INTO facility(facility_id, building, room, facility_type, ledger_version)
           VALUES(:facility_id, :building, :room, :facility_type, :ledger_version)""",
        facilities,
    )
    conn.executemany(
        """INSERT INTO ticket(ticket_id, building, room, facility_type, report_time,
                              status, worker_id, facility_id, ledger_version)
           VALUES(:ticket_id, :building, :room, :facility_type, :report_time,
                  :status, :worker_id, :facility_id, :ledger_version)""",
        tickets,
    )
    conn.commit()


def building_counts(conn):
    rows = conn.execute(
        """SELECT building, COUNT(*) AS cnt
           FROM ticket GROUP BY building ORDER BY building"""
    ).fetchall()
    return {row["building"]: row["cnt"] for row in rows}


def apply_status_event(conn, event):
    cur = conn.execute(
        "UPDATE ticket SET status = ? WHERE ticket_id = ?",
        (event["new_status"], event["ticket_id"]),
    )
    conn.commit()
    if cur.rowcount != 1:
        raise ValueError(f"状态回填事件未命中工单: {event['event_id']}")


def apply_facility_event(conn, event):
    facility_id = event["facility_id"]
    current = conn.execute(
        "SELECT ledger_version FROM facility WHERE facility_id = ?",
        (facility_id,),
    ).fetchone()
    if current is None:
        raise ValueError(f"台账事件未命中设施: {event['event_id']}")
    if current["ledger_version"] != event["old_version"]:
        raise ValueError(
            f"台账旧版本不匹配: {event['event_id']} "
            f"期望 {event['old_version']} 实际 {current['ledger_version']}"
        )
    conn.execute(
        "UPDATE facility SET ledger_version = ? WHERE facility_id = ?",
        (event["new_version"], facility_id),
    )
    conn.execute(
        "UPDATE ticket SET ledger_version = ? WHERE facility_id = ?",
        (event["new_version"], facility_id),
    )
    conn.commit()


def source_query(conn, building, facility_type, time_start, time_end):
    columns = ", ".join(RESULT_COLUMNS)
    sql = f"""
        SELECT {columns}
        FROM ticket
        WHERE building = :building
          AND facility_type = :facility_type
          AND report_time >= :time_start
          AND report_time <= :time_end
        ORDER BY report_time, ticket_id
    """
    params = {
        "building": building,
        "facility_type": facility_type,
        "time_start": time_start,
        "time_end": time_end,
    }
    return [dict(row) for row in conn.execute(sql, params).fetchall()]
