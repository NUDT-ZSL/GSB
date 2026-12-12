from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .textutil import date_key, normalize_key


DDL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS athletes (
    athlete_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    seat TEXT,
    seat_id TEXT,
    aliases_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS records (
    record_id TEXT PRIMARY KEY,
    sequence_id TEXT NOT NULL,
    date TEXT NOT NULL,
    mode TEXT NOT NULL,
    content_id TEXT,
    text TEXT NOT NULL,
    order_no INTEGER NOT NULL,
    parse_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_records_date_seq ON records(date, sequence_id);
CREATE TABLE IF NOT EXISTS record_mentions (
    record_id TEXT NOT NULL,
    athlete_id TEXT NOT NULL,
    source TEXT NOT NULL,
    surface TEXT,
    char_start INTEGER,
    char_end INTEGER,
    PRIMARY KEY (record_id, athlete_id, source)
);
CREATE INDEX IF NOT EXISTS idx_mentions_athlete ON record_mentions(athlete_id);
CREATE TABLE IF NOT EXISTS events (
    event_id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL,
    sequence_id TEXT NOT NULL,
    date TEXT NOT NULL,
    mode TEXT NOT NULL,
    content_id TEXT,
    athlete_id TEXT,
    athlete_name TEXT,
    seat TEXT,
    seat_id TEXT,
    action_type TEXT NOT NULL,
    action_code TEXT NOT NULL,
    rate_level TEXT,
    rate_value INTEGER,
    rate_state TEXT,
    rate_key TEXT,
    time_window TEXT,
    time_key TEXT,
    speed_response TEXT,
    complete INTEGER NOT NULL,
    chain_id TEXT,
    predicate_start INTEGER,
    predicate_end INTEGER,
    evidence_ok INTEGER NOT NULL,
    event_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_athlete_date ON events(athlete_id, date);
CREATE INDEX IF NOT EXISTS idx_events_record ON events(record_id);
CREATE INDEX IF NOT EXISTS idx_events_chain ON events(chain_id);
CREATE TABLE IF NOT EXISTS unbound (
    event_id TEXT PRIMARY KEY,
    record_id TEXT NOT NULL,
    athlete_id TEXT,
    missing_arguments TEXT NOT NULL,
    predicate_start INTEGER,
    predicate_end INTEGER,
    source_text TEXT NOT NULL,
    unbound_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS chains (
    chain_id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    sequence_id TEXT NOT NULL,
    athlete_id TEXT NOT NULL,
    athlete_name TEXT,
    status TEXT NOT NULL,
    event_count INTEGER NOT NULL,
    bound_count INTEGER NOT NULL,
    pending_count INTEGER NOT NULL,
    chain_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chains_athlete_date ON chains(athlete_id, date);
CREATE TABLE IF NOT EXISTS athlete_day (
    athlete_id TEXT NOT NULL,
    date TEXT NOT NULL,
    status TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    bound_count INTEGER NOT NULL,
    pending_count INTEGER NOT NULL,
    view_json TEXT NOT NULL,
    PRIMARY KEY (athlete_id, date)
);
CREATE TABLE IF NOT EXISTS run_meta (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);
"""


def connect(path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    conn.execute("PRAGMA cache_size=-32768")
    return conn


def initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(DDL)
    conn.commit()


def _j(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def write_athletes(conn: sqlite3.Connection, athletes: Iterable[Any]) -> None:
    rows = []
    for athlete in athletes:
        rows.append(
            (
                athlete.athlete_id,
                athlete.name,
                athlete.seat,
                athlete.seat_id,
                _j({"aliases": athlete.aliases, "seat_aliases": athlete.seat_aliases}),
            )
        )
    conn.executemany(
        "INSERT OR REPLACE INTO athletes(athlete_id,name,seat,seat_id,aliases_json) VALUES(?,?,?,?,?)",
        rows,
    )


def write_records(conn: sqlite3.Connection, records: Iterable[Any], parse_path: Path | None) -> None:
    def base_rows() -> Iterable[tuple[Any, ...]]:
        for record in records:
            yield (
                record.record_id,
                record.sequence_id,
                record.date,
                record.mode,
                record.content_id,
                record.text,
                record.order,
                _j({"record_id": record.record_id, "text": record.text}),
            )
    conn.executemany(
        "INSERT OR REPLACE INTO records(record_id,sequence_id,date,mode,content_id,text,order_no,parse_json) VALUES(?,?,?,?,?,?,?,?)",
        base_rows(),
    )
    if not parse_path or not parse_path.exists():
        return
    batch: list[tuple[str, str]] = []
    with parse_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if not line.strip():
                continue
            obj = json.loads(line)
            batch.append((line.strip(), obj["record_id"]))
            if len(batch) >= 300:
                conn.executemany("UPDATE records SET parse_json=? WHERE record_id=?", batch)
                batch.clear()
    if batch:
        conn.executemany("UPDATE records SET parse_json=? WHERE record_id=?", batch)


def write_mentions(conn: sqlite3.Connection, mentions: Iterable[dict[str, Any]]) -> None:
    rows = []
    for mention in mentions:
        rows.append(
            (
                mention["record_id"],
                mention["athlete_id"],
                mention.get("source", "text"),
                mention.get("surface"),
                mention.get("start"),
                mention.get("end"),
            )
        )
    conn.executemany(
        "INSERT OR REPLACE INTO record_mentions(record_id,athlete_id,source,surface,char_start,char_end) VALUES(?,?,?,?,?,?)",
        rows,
    )


def write_events(conn: sqlite3.Connection, events: Iterable[dict[str, Any]]) -> None:
    def rows() -> Iterable[tuple[Any, ...]]:
        for event in events:
            yield (
                event["event_id"],
                event["record_id"],
                event.get("sequence_id"),
                event.get("date"),
                event.get("mode"),
                event.get("content_id"),
                event.get("athlete_id"),
                event.get("athlete_name"),
                event.get("seat"),
                event.get("seat_id"),
                event.get("action_type"),
                event.get("action_code"),
                event.get("rate_level"),
                event.get("rate_value"),
                event.get("rate_state"),
                event.get("rate_key"),
                event.get("time_window"),
                event.get("time_key"),
                event.get("speed_response"),
                1 if event.get("complete") else 0,
                event.get("chain_id"),
                event.get("predicate_start"),
                event.get("predicate_end"),
                1 if event.get("evidence_ok") else 0,
                _j(event),
            )
    conn.executemany(
        """
        INSERT OR REPLACE INTO events(
            event_id,record_id,sequence_id,date,mode,content_id,athlete_id,athlete_name,
            seat,seat_id,action_type,action_code,rate_level,rate_value,rate_state,rate_key,
            time_window,time_key,speed_response,complete,chain_id,predicate_start,predicate_end,
            evidence_ok,event_json
        ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """,
        rows(),
    )


def write_unbound(conn: sqlite3.Connection, unbound: Iterable[dict[str, Any]]) -> None:
    def rows() -> Iterable[tuple[Any, ...]]:
        for event in unbound:
            yield (
                event["event_id"],
                event["record_id"],
                event.get("athlete_id"),
                _j(event.get("missing_arguments", [])),
                event.get("predicate_start"),
                event.get("predicate_end"),
                event.get("source_text", ""),
                _j(event),
            )
    conn.executemany(
        """
        INSERT OR REPLACE INTO unbound(
            event_id,record_id,athlete_id,missing_arguments,predicate_start,predicate_end,source_text,unbound_json
        ) VALUES(?,?,?,?,?,?,?,?)
        """,
        rows(),
    )


def write_chains(conn: sqlite3.Connection, chains: Iterable[dict[str, Any]]) -> None:
    def rows() -> Iterable[tuple[Any, ...]]:
        for chain in chains:
            yield (
                chain["chain_id"],
                chain["date"],
                chain["sequence_id"],
                chain["athlete_id"],
                chain.get("athlete_name"),
                chain.get("status"),
                chain.get("event_count", 0),
                chain.get("bound_count", 0),
                chain.get("pending_count", 0),
                _j(chain),
            )
    conn.executemany(
        """
        INSERT OR REPLACE INTO chains(
            chain_id,date,sequence_id,athlete_id,athlete_name,status,event_count,bound_count,pending_count,chain_json
        ) VALUES(?,?,?,?,?,?,?,?,?,?)
        """,
        rows(),
    )


def write_athlete_day(conn: sqlite3.Connection, views: Iterable[dict[str, Any]]) -> None:
    def rows() -> Iterable[tuple[Any, ...]]:
        for view in views:
            yield (
                view["athlete_id"],
                view["date"],
                view["status"],
                view.get("record_count", 0),
                view.get("bound_count", 0),
                view.get("pending_count", 0),
                _j(view),
            )
    conn.executemany(
        """
        INSERT OR REPLACE INTO athlete_day(athlete_id,date,status,record_count,bound_count,pending_count,view_json)
        VALUES(?,?,?,?,?,?,?)
        """,
        rows(),
    )


def write_meta(conn: sqlite3.Connection, values: dict[str, Any]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO run_meta(key,value_json) VALUES(?,?)",
        [(key, _j(value)) for key, value in values.items()],
    )


def resolve_athlete(conn: sqlite3.Connection, label: str) -> list[sqlite3.Row]:
    key = normalize_key(label)
    rows = conn.execute("SELECT * FROM athletes").fetchall()
    matches: list[sqlite3.Row] = []
    for row in rows:
        aliases = json.loads(row["aliases_json"] or "{}")
        candidates = [row["athlete_id"], row["name"], row["seat"], row["seat_id"]]
        candidates.extend(aliases.get("aliases", []))
        candidates.extend(aliases.get("seat_aliases", []))
        if any(normalize_key(x) == key for x in candidates if x):
            matches.append(row)
    return matches


def query_athlete_day(db_path: str | Path, athlete: str, date: str) -> dict[str, Any]:
    date = date_key(date)
    conn = connect(db_path)
    matches = resolve_athlete(conn, athlete)
    if not matches:
        conn.close()
        return {
            "query": {"athlete": athlete, "date": date},
            "status": "UNKNOWN_ATHLETE",
            "message": "该称谓不在名册中，未做猜测绑定。",
            "rows": [],
        }
    ids = [row["athlete_id"] for row in matches]
    rows = conn.execute(
        "SELECT * FROM athlete_day WHERE date=? AND athlete_id IN (%s)" % ",".join("?" * len(ids)),
        [date, *ids],
    ).fetchall()
    conn.close()
    if not rows:
        return {
            "query": {"athlete": athlete, "date": date},
            "status": "NO_RECORD",
            "message": "该队员在指定日期没有训练记录。",
            "rows": [],
        }
    views = [json.loads(row["view_json"]) for row in rows]
    return {
        "query": {"athlete": athlete, "date": date},
        "status": views[0]["status"] if len(views) == 1 else "MULTIPLE",
        "rows": views,
    }
