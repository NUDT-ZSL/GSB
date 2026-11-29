"""Deterministic four-table log generator and local SQLite data access."""

from __future__ import annotations

import hashlib
import json
import os
import random
import sqlite3
from datetime import datetime, timedelta

from .errors import QueryError

SCHEMA_VERSION = "logs-v1"
DEFAULT_SEED = 20261129
DATA_DB = "data.db"
QUERY_FILE = "queries.json"

TABLES = {
    "meeting_sessions": [
        ("session_id", "INTEGER PRIMARY KEY"),
        ("meeting_id", "TEXT NOT NULL"),
        ("room_id", "TEXT"),
        ("host_id", "TEXT NOT NULL"),
        ("start_time", "TEXT NOT NULL"),
        ("duration_sec", "INTEGER"),
        ("region", "TEXT"),
    ],
    "attendee_details": [
        ("detail_id", "INTEGER PRIMARY KEY"),
        ("session_id", "INTEGER NOT NULL"),
        ("meeting_id", "TEXT NOT NULL"),
        ("user_id", "TEXT NOT NULL"),
        ("joined_at", "TEXT"),
        ("left_at", "TEXT"),
        ("device", "TEXT"),
        ("duration_sec", "INTEGER"),
    ],
    "call_records": [
        ("call_id", "INTEGER PRIMARY KEY"),
        ("session_id", "INTEGER NOT NULL"),
        ("meeting_id", "TEXT NOT NULL"),
        ("room_id", "TEXT"),
        ("user_id", "TEXT"),
        ("started_at", "TEXT"),
        ("duration_sec", "INTEGER"),
        ("call_result", "TEXT"),
        ("quality_score", "INTEGER"),
    ],
    "message_deliveries": [
        ("delivery_id", "INTEGER PRIMARY KEY"),
        ("session_id", "INTEGER NOT NULL"),
        ("meeting_id", "TEXT NOT NULL"),
        ("room_id", "TEXT"),
        ("user_id", "TEXT"),
        ("sent_at", "TEXT"),
        ("status", "TEXT"),
        ("retry_count", "INTEGER"),
        ("latency_ms", "INTEGER"),
    ],
}

TABLE_ORDER = ("meeting_sessions", "attendee_details", "call_records", "message_deliveries")


def table_columns(table):
    return [name for name, _ in TABLES[table]]


def ddl_statements():
    statements = []
    for table in TABLE_ORDER:
        cols = ", ".join("%s %s" % (name, decl) for name, decl in TABLES[table])
        statements.append("CREATE TABLE IF NOT EXISTS %s (%s)" % (table, cols))
    statements.extend(
        [
            "CREATE INDEX IF NOT EXISTS ix_sessions_meeting ON meeting_sessions(meeting_id)",
            "CREATE INDEX IF NOT EXISTS ix_attendee_session ON attendee_details(session_id)",
            "CREATE INDEX IF NOT EXISTS ix_calls_session ON call_records(session_id)",
            "CREATE INDEX IF NOT EXISTS ix_messages_session ON message_deliveries(session_id)",
        ]
    )
    return statements


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S")


def generate_rows(seed=DEFAULT_SEED):
    rng = random.Random(seed)
    base = datetime(2026, 11, 10, 8, 30, 0)
    meetings = ["m%03d" % i for i in range(1, 15)]
    rooms = ["room-%02d" % i for i in range(1, 7)]
    regions = ["cn-east", "cn-west", "eu-central", "us-west", None]
    users = ["u%03d" % i for i in range(1, 65)]
    devices = ["desktop", "mobile", "room-system", None]
    statuses = ["delivered", "delivered", "delivered", "failed", "pending", None]
    call_results = ["connected", "connected", "connected", "no_answer", "failed", None]

    sessions = []
    attendees = []
    calls = []
    messages = []
    session_meta = {}
    detail_id = 1
    call_id = 1
    delivery_id = 1

    for index in range(1, 91):
        meeting_id = meetings[(index - 1) % len(meetings)]
        room_id = None if index % 19 == 0 else rooms[(index * 3) % len(rooms)]
        start = base + timedelta(minutes=rng.randrange(0, 3 * 24 * 60))
        duration_sec = rng.choice([0, 45, 120, 300, 600, 900, 1800, 2400, None])
        actual_duration = duration_sec if duration_sec is not None else 600
        end = start + timedelta(seconds=actual_duration)
        region = regions[index % len(regions)]
        host = users[(index * 7) % len(users)]
        sessions.append((index, meeting_id, room_id, host, _iso(start), duration_sec, region))
        session_meta[index] = (meeting_id, room_id, start, actual_duration, host)

        attendee_count = rng.randint(2, 10)
        selected = rng.sample(users, attendee_count)
        for offset, user_id in enumerate(selected):
            joined = start + timedelta(seconds=rng.randrange(0, 240))
            left = joined + timedelta(seconds=rng.randrange(90, actual_duration + 1800))
            duration = rng.choice([None, 0, rng.randrange(60, 2600)])
            attendees.append(
                (
                    detail_id,
                    index,
                    meeting_id,
                    user_id,
                    _iso(joined),
                    _iso(left),
                    devices[(offset + index) % len(devices)],
                    duration,
                )
            )
            detail_id += 1

        for call_index in range(rng.randint(0, 4)):
            user_id = selected[call_index % len(selected)]
            started = start + timedelta(seconds=rng.randrange(0, actual_duration + 120))
            call_duration = rng.choice([0, 15, 60, 120, 240, 600, 1200, None])
            result = call_results[(index + call_index) % len(call_results)]
            calls.append(
                (
                    call_id,
                    index,
                    meeting_id,
                    room_id,
                    user_id,
                    _iso(started),
                    call_duration,
                    result,
                    rng.choice([None, 1, 2, 3, 4, 5]),
                )
            )
            call_id += 1

        message_count = rng.randint(3, 14)
        for message_index in range(message_count):
            user_id = selected[message_index % len(selected)]
            sent = start + timedelta(seconds=rng.randrange(0, actual_duration + 600))
            status = statuses[(index + message_index) % len(statuses)]
            messages.append(
                (
                    delivery_id,
                    index,
                    meeting_id,
                    room_id,
                    user_id,
                    _iso(sent),
                    status,
                    rng.randrange(0, 5),
                    rng.choice([None, rng.randrange(20, 2500)]),
                )
            )
            delivery_id += 1

    return {
        "meeting_sessions": sessions,
        "attendee_details": attendees,
        "call_records": calls,
        "message_deliveries": messages,
    }


def create_database(path, seed=DEFAULT_SEED):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    rows = generate_rows(seed)
    conn = sqlite3.connect(path)
    try:
        for statement in ddl_statements():
            conn.execute(statement)
        for table in TABLE_ORDER:
            column_count = len(TABLES[table])
            placeholders = ",".join("?" for _ in range(column_count))
            conn.executemany(
                "INSERT INTO %s VALUES (%s)" % (table, placeholders),
                rows[table],
            )
        conn.commit()
    finally:
        conn.close()
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "tables": {table: len(rows[table]) for table in TABLE_ORDER},
    }
    with open(os.path.join(os.path.dirname(os.path.abspath(path)), "manifest.json"), "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2, sort_keys=True)
        handle.write("\n")
    return manifest


def ensure_data(data_dir, *, seed=DEFAULT_SEED, regenerate=False):
    os.makedirs(data_dir, exist_ok=True)
    db_path = os.path.join(data_dir, DATA_DB)
    if regenerate or not os.path.exists(db_path):
        create_database(db_path, seed=seed)
    return db_path


def open_data(data_dir):
    path = os.path.join(os.path.abspath(data_dir), DATA_DB)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def data_version(data_dir):
    """Hash schema and all table rows so content changes invalidate cached reports."""
    conn = open_data(data_dir)
    digest = hashlib.sha256()
    try:
        for table in TABLE_ORDER:
            digest.update(table.encode("utf-8"))
            schema_rows = conn.execute("PRAGMA table_info(%s)" % table).fetchall()
            for row in schema_rows:
                digest.update(json.dumps(list(row), ensure_ascii=False, default=str).encode("utf-8"))
            for row in conn.execute("SELECT * FROM %s ORDER BY 1" % table):
                digest.update(json.dumps(list(row), ensure_ascii=False, default=str).encode("utf-8"))
    finally:
        conn.close()
    return digest.hexdigest()


def validate_with_sqlite(data_dir, sql):
    """Use sqlite3's parser/planner as the first syntax and identifier check."""
    conn = open_data(data_dir)
    try:
        conn.execute("EXPLAIN QUERY PLAN " + sql.strip()).fetchall()
    except sqlite3.Error as exc:
        message = str(exc)
        lowered = message.lower()
        if "no such table" in lowered:
            raise QueryError("E_UNKNOWN_TABLE", message) from exc
        if "no such column" in lowered:
            raise QueryError("E_UNKNOWN_COLUMN", message) from exc
        if "syntax error" in lowered or "incomplete input" in lowered:
            raise QueryError("E_PARSE", message) from exc
        raise QueryError("E_PARSE", message) from exc
    finally:
        conn.close()


def default_queries():
    return [
        {
            "id": "Q001",
            "description": "meeting room count, call duration and message delivery rate",
            "sql": """SELECT s.meeting_id AS meeting_id,
       COUNT(DISTINCT s.room_id) AS room_count,
       COALESCE(SUM(c.duration_sec), 0) AS total_call_sec,
       ROUND((100.0 * (60 - 59)) * SUM(CASE WHEN m.status = 'delivered' THEN 1 ELSE 0 END) / COUNT(m.delivery_id), 2) AS delivery_rate_pct
FROM meeting_sessions AS s
JOIN call_records AS c ON c.session_id = s.session_id
JOIN message_deliveries AS m ON m.session_id = s.session_id
WHERE s.start_time >= '2026-11-10T09:00:00'
  AND s.start_time < '2026-11-13T00:00:00'
  AND m.sent_at >= '2026-11-10T00:00:00'
GROUP BY s.meeting_id
ORDER BY s.meeting_id""",
        },
        {
            "id": "Q002",
            "description": "attendee aggregation with HAVING",
            "sql": """SELECT s.meeting_id AS meeting_id,
       COUNT(DISTINCT a.user_id) AS attendee_count,
       SUM(a.duration_sec) AS attendee_sec
FROM attendee_details AS a
JOIN meeting_sessions AS s ON a.session_id = s.session_id
WHERE a.joined_at >= '2026-11-10T00:00:00'
  AND s.region = 'cn-east'
GROUP BY s.meeting_id
HAVING COUNT(DISTINCT a.user_id) >= 3
ORDER BY s.meeting_id""",
        },
        {
            "id": "Q003",
            "description": "correlated EXISTS subquery and decorrelation",
            "sql": """SELECT s.meeting_id AS meeting_id,
       s.session_id AS session_id,
       s.duration_sec AS duration_sec
FROM meeting_sessions AS s
WHERE s.start_time >= '2026-11-10T00:00:00'
  AND EXISTS (
      SELECT c.call_id
      FROM call_records AS c
      WHERE c.session_id = s.session_id
        AND c.duration_sec >= 120
  )
ORDER BY s.session_id""",
        },
        {
            "id": "Q004",
            "description": "left join with NULL group and an unsafe null-side push",
            "sql": """SELECT s.room_id AS room_id,
       COUNT(s.session_id) AS sessions,
       SUM(c.duration_sec) AS call_sec
FROM meeting_sessions AS s
LEFT JOIN call_records AS c
  ON c.session_id = s.session_id
 AND c.call_result = 'connected'
WHERE s.start_time >= '2026-11-10T00:00:00'
  AND c.duration_sec > 0
GROUP BY s.room_id
ORDER BY s.room_id""",
        },
        {
            "id": "Q005",
            "description": "empty result with aggregate",
            "sql": """SELECT m.status AS status,
       COUNT(m.delivery_id) AS deliveries,
       AVG(m.latency_ms) AS avg_latency
FROM message_deliveries AS m
WHERE m.sent_at >= '2030-01-01T00:00:00'
GROUP BY m.status
ORDER BY m.status""",
        },
        {
            "id": "Q006",
            "description": "NULL groups and duplicate logical message keys",
            "sql": """SELECT m.status AS status,
       m.retry_count AS retry_count,
       COUNT(*) AS deliveries
FROM message_deliveries AS m
WHERE m.sent_at >= '2026-11-10T00:00:00'
  AND m.sent_at < '2026-11-13T00:00:00'
GROUP BY m.status, m.retry_count
ORDER BY m.status, m.retry_count""",
        },
        {
            "id": "Q007",
            "description": "derived subquery joined with delivery log",
            "sql": """SELECT d.meeting_id AS meeting_id,
       d.call_count AS call_count,
       COUNT(m.delivery_id) AS deliveries
FROM (
    SELECT s.meeting_id AS meeting_id,
           COUNT(c.call_id) AS call_count
    FROM meeting_sessions AS s
    LEFT JOIN call_records AS c ON c.session_id = s.session_id
    WHERE s.start_time >= '2026-11-10T00:00:00'
      AND s.start_time < '2026-11-13T00:00:00'
    GROUP BY s.meeting_id
) AS d
JOIN message_deliveries AS m ON m.meeting_id = d.meeting_id
WHERE m.status = 'delivered'
GROUP BY d.meeting_id, d.call_count
ORDER BY d.meeting_id""",
        },
        {
            "id": "Q008",
            "description": "four-table projection pruning and join reorder",
            "sql": """SELECT s.meeting_id AS meeting_id,
       COUNT(DISTINCT a.user_id) AS attendees,
       SUM(c.duration_sec) AS call_sec,
       SUM(CASE WHEN m.status = 'delivered' THEN 1 ELSE 0 END) AS delivered
FROM meeting_sessions AS s
JOIN attendee_details AS a ON a.session_id = s.session_id
JOIN call_records AS c ON c.session_id = s.session_id
JOIN message_deliveries AS m ON m.session_id = s.session_id
WHERE s.start_time >= '2026-11-10T09:00:00'
  AND a.device = 'desktop'
  AND c.call_result = 'connected'
GROUP BY s.meeting_id
ORDER BY s.meeting_id""",
        },
    ]


def write_default_queries(path, seed=DEFAULT_SEED):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    payload = {"seed": seed, "queries": default_queries()}
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return payload


def ensure_assets(data_dir, *, seed=DEFAULT_SEED, regenerate=False):
    ensure_data(data_dir, seed=seed, regenerate=regenerate)
    query_path = os.path.join(data_dir, QUERY_FILE)
    if regenerate or not os.path.exists(query_path):
        write_default_queries(query_path, seed=seed)
    return os.path.join(data_dir, DATA_DB), query_path

