"""SQLite persistence: batches, events, chains, gaps, reviews, snapshots."""

import json
import os
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id INTEGER PRIMARY KEY,
    run_at TEXT NOT NULL,
    directory_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    batch_id INTEGER NOT NULL,
    event_id TEXT NOT NULL,
    entity_id TEXT,
    old_name TEXT, new_name TEXT, time TEXT, cause TEXT,
    participants TEXT, confidence REAL, downgrades TEXT,
    stale_directory INTEGER DEFAULT 0,
    json TEXT NOT NULL,
    PRIMARY KEY (batch_id, event_id)
);
CREATE TABLE IF NOT EXISTS chains (
    batch_id INTEGER NOT NULL,
    entity_id TEXT NOT NULL,
    canonical_name TEXT, chain TEXT, breaks TEXT, confidence REAL,
    stale_directory INTEGER DEFAULT 0,
    json TEXT NOT NULL,
    PRIMARY KEY (batch_id, entity_id)
);
CREATE TABLE IF NOT EXISTS gaps (
    batch_id INTEGER NOT NULL,
    gap_type TEXT NOT NULL,
    event_id TEXT,
    description TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    batch_id INTEGER NOT NULL,
    review_type TEXT NOT NULL,
    description TEXT NOT NULL,
    json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dir_snapshot (
    batch_id INTEGER NOT NULL,
    place_id TEXT NOT NULL,
    json TEXT NOT NULL,
    PRIMARY KEY (batch_id, place_id)
);
CREATE TABLE IF NOT EXISTS archives (
    batch_id INTEGER NOT NULL,
    entity_id TEXT NOT NULL,
    json TEXT NOT NULL,
    PRIMARY KEY (batch_id, entity_id)
);
"""


def connect(db_path):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA)
    return conn


def next_batch_id(conn):
    row = conn.execute("SELECT MAX(batch_id) FROM batches").fetchone()
    return (row[0] or 0) + 1


def save_batch(conn, batch_id, run_at, directory_hash, events, chains,
               gaps, reviews, directory_places, archives):
    with conn:
        conn.execute(
            "INSERT INTO batches VALUES (?,?,?)",
            (batch_id, run_at, directory_hash))
        for ev in events:
            conn.execute(
                "INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (batch_id, ev["event_id"], ev.get("entity_id"),
                 ev.get("old_name"), ev.get("new_name"), ev.get("time"),
                 ev.get("cause"), json.dumps(ev.get("participants", []),
                                             ensure_ascii=False),
                 ev.get("confidence", 0),
                 json.dumps(ev.get("downgrades", []), ensure_ascii=False),
                 1 if ev.get("stale_directory") else 0,
                 json.dumps(ev, ensure_ascii=False, sort_keys=True)))
        for ch in chains:
            conn.execute(
                "INSERT INTO chains VALUES (?,?,?,?,?,?,?,?)",
                (batch_id, ch["entity_id"], ch.get("canonical_name"),
                 json.dumps(ch["chain"], ensure_ascii=False),
                 json.dumps(ch["breaks"], ensure_ascii=False),
                 ch.get("confidence", 0),
                 1 if ch.get("stale_directory") else 0,
                 json.dumps(ch, ensure_ascii=False, sort_keys=True)))
        for g in gaps:
            conn.execute(
                "INSERT INTO gaps VALUES (?,?,?,?)",
                (batch_id, g["type"], g.get("event_id"), g["description"]))
        for r in reviews:
            conn.execute(
                "INSERT INTO reviews VALUES (?,?,?,?)",
                (batch_id, r["type"], r["description"],
                 json.dumps(r, ensure_ascii=False, sort_keys=True)))
        for p in directory_places:
            conn.execute(
                "INSERT INTO dir_snapshot VALUES (?,?,?)",
                (batch_id, p["place_id"],
                 json.dumps(p, ensure_ascii=False, sort_keys=True)))
        for a in archives:
            conn.execute(
                "INSERT INTO archives VALUES (?,?,?)",
                (batch_id, a["entity_id"],
                 json.dumps(a, ensure_ascii=False, sort_keys=True)))


def latest_batch_id(conn):
    row = conn.execute("SELECT MAX(batch_id) FROM batches").fetchone()
    return row[0]


def load_directory_snapshot(conn, batch_id):
    rows = conn.execute(
        "SELECT place_id, json FROM dir_snapshot WHERE batch_id=?",
        (batch_id,)).fetchall()
    return {pid: json.loads(j) for pid, j in rows}


def load_archives(conn, batch_id):
    rows = conn.execute(
        "SELECT entity_id, json FROM archives WHERE batch_id=?",
        (batch_id,)).fetchall()
    return [json.loads(j) for _, j in rows]


def diff_directory(old_snapshot, new_places):
    """比较上一批次目录快照与当前目录，返回发生变化的地点及字段。"""
    changes = []
    new_by_id = {p["place_id"]: p for p in new_places}
    for place_id, old in old_snapshot.items():
        new = new_by_id.get(place_id)
        if new is None:
            changes.append({"place_id": place_id, "field": "place",
                            "old": old.get("current_name"), "new": None})
            continue
        for field in ("current_name", "historical_names", "aliases",
                      "block"):
            if old.get(field) != new.get(field):
                changes.append({"place_id": place_id, "field": field,
                                "old": old.get(field),
                                "new": new.get(field)})
    for place_id in new_by_id:
        if place_id not in old_snapshot:
            changes.append({"place_id": place_id, "field": "place",
                            "old": None,
                            "new": new_by_id[place_id].get("current_name")})
    return changes
