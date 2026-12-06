"""SQLite 持久化：录音、配置、运行、和弦段、复核清单、已确认标签。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS recordings (
    id INTEGER PRIMARY KEY,
    path TEXT NOT NULL,
    sha1 TEXT NOT NULL UNIQUE,
    sample_rate INTEGER NOT NULL,
    n_samples INTEGER NOT NULL,
    duration_sec REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS configs (
    id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL UNIQUE,
    json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY,
    recording_id INTEGER NOT NULL,
    config_id INTEGER NOT NULL,
    code TEXT NOT NULL,
    rms REAL,
    peak REAL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS segments (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    label TEXT NOT NULL,
    confidence REAL NOT NULL,
    status TEXT NOT NULL,
    alternatives TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY,
    run_id INTEGER NOT NULL,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    label TEXT NOT NULL,
    confidence REAL NOT NULL,
    reason TEXT NOT NULL,
    alternatives TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS confirmed (
    id INTEGER PRIMARY KEY,
    recording_id INTEGER NOT NULL,
    config_id INTEGER NOT NULL,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    label TEXT NOT NULL,
    UNIQUE (recording_id, config_id, start_sec, end_sec)
);
CREATE TABLE IF NOT EXISTS frames (
    run_id INTEGER NOT NULL,
    idx INTEGER NOT NULL,
    start_sample INTEGER NOT NULL,
    end_sample INTEGER NOT NULL,
    complete INTEGER NOT NULL,
    energy REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS annotations (
    run_id INTEGER NOT NULL,
    start_sec REAL NOT NULL,
    end_sec REAL NOT NULL,
    note TEXT NOT NULL
);
"""


def config_hash(config: dict) -> str:
    blob = json.dumps(config, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha1(blob).hexdigest()


def file_sha1(path: str) -> str:
    digest = hashlib.sha1()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


class Store:
    def __init__(self, db_path: str):
        self.conn = sqlite3.connect(db_path)
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def upsert_recording(self, path, sha1, sample_rate, n_samples):
        cur = self.conn.execute("SELECT id FROM recordings WHERE sha1 = ?", (sha1,))
        row = cur.fetchone()
        if row:
            return row[0]
        cur = self.conn.execute(
            "INSERT INTO recordings(path, sha1, sample_rate, n_samples, duration_sec)"
            " VALUES (?,?,?,?,?)",
            (path, sha1, sample_rate, n_samples, n_samples / sample_rate))
        self.conn.commit()
        return cur.lastrowid

    def upsert_config(self, config: dict):
        hash_ = config_hash(config)
        cur = self.conn.execute("SELECT id FROM configs WHERE hash = ?", (hash_,))
        row = cur.fetchone()
        if row:
            return row[0]
        cur = self.conn.execute(
            "INSERT INTO configs(hash, json) VALUES (?,?)",
            (hash_, json.dumps(config, sort_keys=True, ensure_ascii=False)))
        self.conn.commit()
        return cur.lastrowid

    def confirmed_entries(self, recording_id, config_id):
        cur = self.conn.execute(
            "SELECT start_sec, end_sec, label FROM confirmed"
            " WHERE recording_id = ? AND config_id = ? ORDER BY start_sec",
            (recording_id, config_id))
        return [{"start_sec": r[0], "end_sec": r[1], "label": r[2]} for r in cur]

    def add_confirmed(self, recording_id, config_id, start_sec, end_sec, label):
        self.conn.execute(
            "INSERT OR REPLACE INTO confirmed"
            " (recording_id, config_id, start_sec, end_sec, label)"
            " VALUES (?,?,?,?,?)",
            (recording_id, config_id, start_sec, end_sec, label))
        self.conn.commit()

    def create_run(self, recording_id, config_id, code, rms=None, peak=None):
        """同一录音同一配置的旧运行结果先清除，保证重跑逐字段一致。"""
        cur = self.conn.execute(
            "SELECT id FROM runs WHERE recording_id = ? AND config_id = ?",
            (recording_id, config_id))
        old_ids = [r[0] for r in cur]
        for run_id in old_ids:
            for table in ("segments", "reviews", "frames", "annotations"):
                self.conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
        self.conn.execute(
            "DELETE FROM runs WHERE recording_id = ? AND config_id = ?",
            (recording_id, config_id))
        cur = self.conn.execute(
            "INSERT INTO runs(recording_id, config_id, code, rms, peak, created_at)"
            " VALUES (?,?,?,?,?,?)",
            (recording_id, config_id, code, rms, peak,
             datetime.now(timezone.utc).isoformat()))
        self.conn.commit()
        return cur.lastrowid

    def save_frames(self, run_id, frame_metas, energies):
        self.conn.executemany(
            "INSERT INTO frames(run_id, idx, start_sample, end_sample, complete, energy)"
            " VALUES (?,?,?,?,?,?)",
            [(run_id, m["index"], m["start_sample"], m["end_sample"],
              1 if m["complete"] else 0, float(e))
             for m, e in zip(frame_metas, energies)])
        self.conn.commit()

    def save_annotations(self, run_id, annotations):
        self.conn.executemany(
            "INSERT INTO annotations(run_id, start_sec, end_sec, note) VALUES (?,?,?,?)",
            [(run_id, a["start_sec"], a["end_sec"], a.get("note", ""))
             for a in annotations])
        self.conn.commit()

    def save_segments(self, run_id, segments):
        self.conn.executemany(
            "INSERT INTO segments(run_id, idx, start_sec, end_sec, label,"
            " confidence, status, alternatives) VALUES (?,?,?,?,?,?,?,?)",
            [(run_id, i, s["start_sec"], s["end_sec"], s["label"],
              s["confidence"], s.get("status", "pending"),
              json.dumps(s.get("alternatives", []), ensure_ascii=False))
             for i, s in enumerate(segments)])
        self.conn.commit()

    def save_reviews(self, run_id, reviews):
        self.conn.executemany(
            "INSERT INTO reviews(run_id, start_sec, end_sec, label, confidence,"
            " reason, alternatives) VALUES (?,?,?,?,?,?,?)",
            [(run_id, r["start_sec"], r["end_sec"], r["label"], r["confidence"],
              r["reason"], json.dumps(r.get("alternatives", []), ensure_ascii=False))
             for r in reviews])
        self.conn.commit()

    def latest_run(self, recording_id, config_id=None):
        if config_id is None:
            cur = self.conn.execute(
                "SELECT id, code FROM runs WHERE recording_id = ?"
                " ORDER BY id DESC LIMIT 1", (recording_id,))
        else:
            cur = self.conn.execute(
                "SELECT id, code FROM runs WHERE recording_id = ? AND config_id = ?"
                " ORDER BY id DESC LIMIT 1", (recording_id, config_id))
        return cur.fetchone()

    def recording_by_path_or_id(self, key):
        try:
            rec_id = int(key)
        except (TypeError, ValueError):
            rec_id = None
        if rec_id is not None:
            cur = self.conn.execute("SELECT id FROM recordings WHERE id = ?", (rec_id,))
            row = cur.fetchone()
            if row:
                return row[0]
        cur = self.conn.execute("SELECT id FROM recordings WHERE path = ?", (key,))
        row = cur.fetchone()
        if row:
            return row[0]
        cur = self.conn.execute("SELECT id, path FROM recordings")
        for rid, path in cur:
            if str(key) in path:
                return rid
        raise KeyError(f"找不到录音: {key}")

    def fetch_segments(self, run_id):
        cur = self.conn.execute(
            "SELECT idx, start_sec, end_sec, label, confidence, status, alternatives"
            " FROM segments WHERE run_id = ? ORDER BY idx", (run_id,))
        return cur.fetchall()

    def fetch_reviews(self, run_id):
        cur = self.conn.execute(
            "SELECT start_sec, end_sec, label, confidence, reason, alternatives"
            " FROM reviews WHERE run_id = ? ORDER BY start_sec", (run_id,))
        return cur.fetchall()
