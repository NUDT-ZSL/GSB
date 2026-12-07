"""SQLite persistence and read-back of segments and attribution evidence."""

from __future__ import annotations

import json
import sqlite3
import hashlib
import numpy as np
from datetime import datetime, timezone


SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    seed INTEGER,
    created_at TEXT NOT NULL,
    config_json TEXT NOT NULL,
    start_month INTEGER NOT NULL,
    end_month INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS caliber_versions (
    batch_id TEXT NOT NULL,
    station TEXT NOT NULL,
    effective_month INTEGER NOT NULL,
    version TEXT NOT NULL,
    inflow_shift REAL NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (batch_id, station, effective_month)
);
CREATE TABLE IF NOT EXISTS segments (
    batch_id TEXT NOT NULL,
    station TEXT NOT NULL,
    direction TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    start_month INTEGER NOT NULL,
    end_month INTEGER NOT NULL,
    length INTEGER NOT NULL,
    mean_z REAL,
    sd_z REAL,
    slope_z REAL,
    category TEXT NOT NULL,
    anomaly_score REAL NOT NULL,
    classification_evidence_json TEXT NOT NULL,
    caliber_matches_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, station, direction, segment_index)
);
CREATE TABLE IF NOT EXISTS ingestion_log (
    batch_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    station TEXT NOT NULL,
    direction TEXT,
    month INTEGER,
    detail_json TEXT NOT NULL
    ,
    UNIQUE (batch_id, kind, station, direction, month)
);
CREATE TABLE IF NOT EXISTS sensitivity_runs (
    batch_id TEXT NOT NULL,
    station TEXT NOT NULL,
    direction TEXT NOT NULL,
    preset TEXT NOT NULL,
    segment_count INTEGER NOT NULL,
    boundary_months_json TEXT NOT NULL,
    categories_json TEXT NOT NULL,
    recommended TEXT NOT NULL,
    PRIMARY KEY (batch_id, station, direction, preset)
);
CREATE TABLE IF NOT EXISTS bursts (
    batch_id TEXT NOT NULL,
    station TEXT NOT NULL,
    direction TEXT NOT NULL,
    start_month INTEGER NOT NULL,
    end_month INTEGER NOT NULL,
    peak_month INTEGER NOT NULL,
    length INTEGER NOT NULL,
    peak_z REAL NOT NULL,
    mean_abs_z REAL NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, station, direction, peak_month)
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def save_batch(conn, batch_id: str, sample: dict, config,
               normalized_report, per_series: dict,
               sensitivity: dict) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO batches VALUES (?, ?, ?, ?, ?, ?)",
        (batch_id, sample["seed"], _now(),
         json.dumps(config.to_dict(), sort_keys=True),
         sample["start_month"], sample["end_month"]))

    for row in sample["caliber"]:
        digest = _caliber_digest(row)
        conn.execute(
            "INSERT OR REPLACE INTO caliber_versions VALUES (?, ?, ?, ?, ?, ?)",
            (batch_id, row["station"], row["effective_month"],
             row["version"], row["inflow_shift"], digest))

    for dup in normalized_report.duplicates:
        conn.execute(
            "INSERT OR REPLACE INTO ingestion_log VALUES (?, ?, ?, ?, ?, ?)",
            (batch_id, "duplicate", dup["station"], dup["direction"],
             dup["month"], json.dumps(dup, sort_keys=True)))
    for miss in normalized_report.missing_stats:
        conn.execute(
            "INSERT OR REPLACE INTO ingestion_log VALUES (?, ?, ?, ?, ?, ?)",
            (batch_id, "missing", miss["station"], miss["direction"],
             None, json.dumps(miss, sort_keys=True)))

    for (station, direction), payload in per_series.items():
        for seg in payload["segments"]:
            conn.execute(
                "INSERT OR REPLACE INTO segments VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (batch_id, station, direction, seg["segment_index"],
                 seg["start_month"], seg["end_month"], seg["length"],
                 seg["mean_z"], seg["sd_z"], seg["slope_z"],
                 seg["category"], seg["anomaly_score"],
                 json.dumps(_to_native(seg["classification_evidence"]),
                            sort_keys=True),
                 json.dumps(_to_native(seg["caliber_matches"]),
                            sort_keys=True)))
        for burst in payload.get("bursts", []):
            conn.execute(
                "INSERT OR REPLACE INTO bursts VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (batch_id, station, direction, burst["start_month"],
                 burst["end_month"], burst["peak_month"], burst["length"],
                 burst["peak_z"], burst["mean_abs_z"],
                 json.dumps(_to_native(burst["evidence"]),
                            sort_keys=True)))

    for key, comp in sensitivity.items():
        station, direction = key
        for preset, payload in comp["presets"].items():
            conn.execute(
                "INSERT OR REPLACE INTO sensitivity_runs VALUES "
                "(?, ?, ?, ?, ?, ?, ?, ?)",
                (batch_id, station, direction, preset,
                 payload["segment_count"],
                 json.dumps(_to_native(payload["boundary_months"])),
                 json.dumps(_to_native(payload["categories"])),
                 comp["recommended"]))
    conn.commit()


def read_back(conn, batch_id: str,
              current_caliber: list[dict] | None = None,
              station: str | None = None) -> dict:
    """Return segments plus a staleness flag against the current caliber table.

    If ``current_caliber`` is provided, every segment whose station's caliber
    digest changed after the batch was written is marked ``needs_recheck``.
    """
    sql = ("SELECT * FROM segments WHERE batch_id = ?"
           + (" AND station = ?" if station else "")
           + " ORDER BY station, direction, segment_index")
    params = (batch_id, station) if station else (batch_id,)
    segments = [_coerce_row(dict(row))
                for row in conn.execute(sql, params)]
    for row in segments:
        row["classification_evidence"] = json.loads(
            row.pop("classification_evidence_json"))
        row["caliber_matches"] = json.loads(row.pop("caliber_matches_json"))

    stored = {}
    for r in conn.execute(
            "SELECT * FROM caliber_versions WHERE batch_id = ?",
            (batch_id,)):
        stored.setdefault(r["station"], {})[r["effective_month"]] = \
            r["digest"]

    current = {}
    if current_caliber:
        for row in current_caliber:
            normalized = dict(row)
            normalized["effective_month"] = int(row["effective_month"])
            normalized["inflow_shift"] = float(row["inflow_shift"])
            current.setdefault(normalized["station"], {})[
                normalized["effective_month"]] = _caliber_digest(normalized)

    stale_stations = set()
    for st, months_map in current.items():
        if months_map != stored.get(st, {}):
            stale_stations.add(st)

    for row in segments:
        row["needs_recheck"] = row["station"] in stale_stations
        row["staleness_reason"] = (
            "caliber table changed after batch was written"
            if row["needs_recheck"] else "caliber table unchanged")

    return {
        "batch_id": batch_id,
        "stale_stations": sorted(stale_stations),
        "segments": segments,
    }


def list_batches(conn) -> list[dict]:
    return [_coerce_row(dict(row)) for row in conn.execute(
        "SELECT batch_id, seed, created_at, start_month, end_month "
        "FROM batches ORDER BY created_at")]


def _coerce_row(row: dict) -> dict:
    cleaned = {}
    for key, value in row.items():
        if isinstance(value, (bytes, bytearray)):
            cleaned[key] = value.decode("utf-8", errors="replace")
        elif isinstance(value, np.generic):
            cleaned[key] = value.item()
        else:
            cleaned[key] = value
    return cleaned


def _caliber_digest(row: dict) -> str:
    payload = f"{row['station']}|{row['effective_month']}|{row['version']}|" \
              f"{row['inflow_shift']}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _to_native(obj):
    """Recursively convert NumPy scalars/arrays to JSON-native types."""
    if isinstance(obj, dict):
        return {key: _to_native(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_to_native(value) for value in obj]
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return obj
