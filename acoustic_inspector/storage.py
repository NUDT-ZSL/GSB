"""SQLite persistence for detection and matching results (req 7).

Stores detection boxes, match pairs, cause rankings and retest
suggestions per room and measurement batch.  Readback compares the
plan version recorded at judgement time with the room's current plan
version; stale matches are flagged needs_review instead of being
silently reused.
"""

import sqlite3
import time

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    room_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    plan_version TEXT NOT NULL,
    scenario TEXT,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS detections (
    run_id INTEGER NOT NULL,
    region_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    x0 REAL, y0 REAL, x1 REAL, y1 REAL,
    center_x REAL, center_y REAL,
    peak_band_hz INTEGER,
    strength REAL
);
CREATE TABLE IF NOT EXISTS matches (
    run_id INTEGER NOT NULL,
    region_id TEXT NOT NULL,
    component_id TEXT NOT NULL,
    distance_m REAL,
    geo_score REAL,
    spectral_similarity REAL,
    score REAL,
    boundary_uncertain INTEGER
);
CREATE TABLE IF NOT EXISTS causes (
    run_id INTEGER NOT NULL,
    region_id TEXT NOT NULL,
    cause TEXT NOT NULL,
    component_id TEXT,
    score REAL,
    rank INTEGER,
    deciding_feature TEXT,
    summary TEXT
);
CREATE TABLE IF NOT EXISTS retests (
    run_id INTEGER NOT NULL,
    region_id TEXT NOT NULL,
    reason TEXT,
    suggestion TEXT
);
CREATE TABLE IF NOT EXISTS plan_versions (
    room_id TEXT PRIMARY KEY,
    plan_version TEXT NOT NULL,
    updated_at REAL NOT NULL
);
"""


def init_db(path):
    conn = sqlite3.connect(path)
    conn.executescript(_SCHEMA)
    return conn


def set_plan_version(conn, room_id, plan_version):
    conn.execute(
        "INSERT INTO plan_versions (room_id, plan_version, updated_at) VALUES (?, ?, ?) "
        "ON CONFLICT(room_id) DO UPDATE SET plan_version=excluded.plan_version, "
        "updated_at=excluded.updated_at",
        (room_id, plan_version, time.time()),
    )
    conn.commit()


def save_run(conn, survey, regions, matches, rankings, retests):
    cur = conn.execute(
        "INSERT INTO runs (room_id, batch_id, plan_version, scenario, created_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            survey["room_id"],
            survey["batch_id"],
            survey["plan_version"],
            survey.get("scenario"),
            time.time(),
        ),
    )
    run_id = cur.lastrowid
    for region in regions:
        conn.execute(
            "INSERT INTO detections VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                region["region_id"],
                region["kind"],
                *region["box"],
                region["center"][0],
                region["center"][1],
                region["peak_band_hz"],
                region["strength"],
            ),
        )
    for match in matches:
        conn.execute(
            "INSERT INTO matches VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                match["region_id"],
                match["component_id"],
                match["distance_m"],
                match["geo_score"],
                match["spectral_similarity"],
                match["score"],
                int(match["boundary_uncertain"]),
            ),
        )
    for ranking in rankings:
        for candidate in ranking["candidates"]:
            conn.execute(
                "INSERT INTO causes VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    ranking["region_id"],
                    candidate["cause"],
                    candidate["component_id"],
                    candidate["score"],
                    candidate["rank"],
                    ranking["deciding_feature"],
                    ranking["summary"],
                ),
            )
    for retest in retests:
        conn.execute(
            "INSERT INTO retests VALUES (?, ?, ?, ?)",
            (run_id, retest["region_id"], retest["reason"], retest["suggestion"]),
        )
    conn.commit()
    return run_id


def _rows(conn, query, args):
    cursor = conn.execute(query, args)
    names = [d[0] for d in cursor.description]
    return [dict(zip(names, row)) for row in cursor.fetchall()]


def load_run(conn, room_id, batch_id):
    """Read back the latest run for a room/batch with plan-version check."""
    runs = _rows(
        conn,
        "SELECT * FROM runs WHERE room_id=? AND batch_id=? ORDER BY run_id DESC",
        (room_id, batch_id),
    )
    if not runs:
        return None
    run = runs[0]
    run_id = run["run_id"]
    current = _rows(conn, "SELECT plan_version FROM plan_versions WHERE room_id=?", (room_id,))
    current_version = current[0]["plan_version"] if current else run["plan_version"]
    needs_review = current_version != run["plan_version"]

    detections = _rows(conn, "SELECT * FROM detections WHERE run_id=?", (run_id,))
    matches = _rows(conn, "SELECT * FROM matches WHERE run_id=?", (run_id,))
    causes = _rows(conn, "SELECT * FROM causes WHERE run_id=? ORDER BY region_id, rank", (run_id,))
    retests = _rows(conn, "SELECT * FROM retests WHERE run_id=?", (run_id,))
    for match in matches:
        match["boundary_uncertain"] = bool(match["boundary_uncertain"])
        match["needs_review"] = needs_review
    return {
        "run": run,
        "plan_version_at_judgement": run["plan_version"],
        "current_plan_version": current_version,
        "needs_review": needs_review,
        "detections": detections,
        "matches": matches,
        "causes": causes,
        "retests": retests,
    }
