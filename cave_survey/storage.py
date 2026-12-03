"""SQLite persistence for committed station survey results.

The database is created inside the repository on first use (no external
service).  Each ``(station_id, view)`` row stores the AO maps, contact mask,
boundary label/source maps, noise map, the affected-pixel range and the full
diagnostic report as JSON.  Committed versions are immutable: a second commit
for the same key raises ``E_STATION_COMMITTED``.  Stations must be committed in
advance order (``seq`` contiguous); an out-of-order write raises
``E_STATION_ORDER`` and rolls back without touching existing results.
"""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from typing import Any

import numpy as np

from .config import DEFAULT_DB_PATH


class StoreError(Exception):
    code = "E_STORE"


class CommittedVersionError(StoreError):
    code = "E_STATION_COMMITTED"


class StationOrderError(StoreError):
    code = "E_STATION_ORDER"


SCHEMA = """
CREATE TABLE IF NOT EXISTS stations (
    station_id          TEXT PRIMARY KEY,
    seq                 INTEGER NOT NULL UNIQUE,
    direction           TEXT NOT NULL,
    section_orientation TEXT NOT NULL,
    splice_plane        TEXT NOT NULL,
    seed                INTEGER,
    created_at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS station_results (
    station_id      TEXT NOT NULL,
    view            TEXT NOT NULL,
    width           INTEGER NOT NULL,
    height          INTEGER NOT NULL,
    shape           TEXT NOT NULL,
    ao_raw          BLOB NOT NULL,
    ao_denoised     BLOB NOT NULL,
    noise_std       BLOB NOT NULL,
    contact_mask    BLOB NOT NULL,
    boundary_label  BLOB NOT NULL,
    boundary_source BLOB NOT NULL,
    meta_json       TEXT NOT NULL,
    affected_json   TEXT,
    committed_at    TEXT NOT NULL,
    PRIMARY KEY (station_id, view),
    FOREIGN KEY (station_id) REFERENCES stations(station_id)
);

CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    station_id TEXT,
    view TEXT,
    action TEXT,
    detail TEXT,
    at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _json_default(obj: Any) -> Any:
    if isinstance(obj, np.generic):
        return obj.item()
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    return str(obj)


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=_json_default)


def _f32_bytes(array: np.ndarray) -> bytes:
    return np.asarray(array, dtype="<f4").tobytes()


def _u8_bytes(array: np.ndarray) -> bytes:
    return np.asarray(array, dtype=np.uint8).tobytes()


def _i32_bytes(array: np.ndarray) -> bytes:
    return np.asarray(array, dtype="<i4").tobytes()


class StationStore:
    def __init__(self, db_path: str = DEFAULT_DB_PATH):
        self.db_path = db_path
        parent = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(parent, exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "StationStore":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    def list_stations(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM stations ORDER BY seq ASC"
        ).fetchall()
        return [dict(r) for r in rows]

    def list_results(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT station_id, view, width, height, committed_at, length(ao_raw) AS ao_bytes "
            "FROM station_results ORDER BY station_id"
        ).fetchall()
        return [dict(r) for r in rows]

    def has_result(self, station_id: str, view: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM station_results WHERE station_id=? AND view=?",
            (station_id, view),
        ).fetchone()
        return row is not None

    def _next_seq(self) -> int:
        row = self.conn.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM stations").fetchone()
        return int(row["m"]) + 1

    def commit_result(
        self,
        *,
        station_id: str,
        view: str,
        seq: int,
        direction: str,
        section_orientation: str,
        splice_plane: dict[str, Any],
        seed: int,
        maps: dict[str, np.ndarray],
        meta: dict[str, Any],
        affected: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Commit one immutable station result.

        Raises ``CommittedVersionError`` if ``(station_id, view)`` exists and
        ``StationOrderError`` if the station sequence is not the next one.
        """
        h, w = maps["ao_raw"].shape
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            existing_result = self.conn.execute(
                "SELECT 1 FROM station_results WHERE station_id=? AND view=?",
                (station_id, view),
            ).fetchone()
            if existing_result is not None:
                raise CommittedVersionError(
                    f"E_STATION_COMMITTED: {station_id}/{view} is already committed; "
                    "overwriting committed survey results is refused"
                )

            existing_station = self.conn.execute(
                "SELECT seq FROM stations WHERE station_id=?", (station_id,)
            ).fetchone()
            if existing_station is None:
                expected = self._next_seq()
                if int(seq) != expected:
                    raise StationOrderError(
                        f"E_STATION_ORDER: station {station_id} reports seq={seq} but the "
                        f"next contiguous station seq is {expected}; existing results unchanged"
                    )
                self.conn.execute(
                    "INSERT INTO stations(station_id, seq, direction, section_orientation, "
                    "splice_plane, seed, created_at) VALUES (?,?,?,?,?,?,?)",
                    (
                        station_id, int(seq), direction, section_orientation,
                        _dumps(splice_plane),
                        int(seed), _now(),
                    ),
                )
            elif int(existing_station["seq"]) != int(seq):
                raise StationOrderError(
                    f"E_STATION_ORDER: station {station_id} already recorded with "
                    f"seq={existing_station['seq']}, cannot re-register as seq={seq}"
                )

            self.conn.execute(
                "INSERT INTO station_results(station_id, view, width, height, shape, "
                "ao_raw, ao_denoised, noise_std, contact_mask, boundary_label, "
                "boundary_source, meta_json, affected_json, committed_at) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    station_id, view, int(w), int(h), json.dumps([h, w]),
                    _f32_bytes(maps["ao_raw"]),
                    _f32_bytes(maps["ao_denoised"]),
                    _f32_bytes(maps["noise_std"]),
                    _u8_bytes(maps["contact"]),
                    _i32_bytes(maps["boundary_label"]),
                    _u8_bytes(maps["boundary_source"]),
                    _dumps(meta),
                    _dumps(affected or {}),
                    _now(),
                ),
            )
            self.conn.execute(
                "INSERT INTO audit_log(station_id, view, action, detail, at) VALUES (?,?,?,?,?)",
                (station_id, view, "COMMIT", f"maps={sorted(maps.keys())}", _now()),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise
        return {"station_id": station_id, "view": view, "seq": int(seq), "committed": True}

    def read_result(self, station_id: str, view: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM station_results WHERE station_id=? AND view=?",
            (station_id, view),
        ).fetchone()
        if row is None:
            return None
        shape = json.loads(row["shape"])
        h, w = shape
        return {
            "station_id": row["station_id"],
            "view": row["view"],
            "width": row["width"],
            "height": row["height"],
            "committed_at": row["committed_at"],
            "ao_raw": np.frombuffer(row["ao_raw"], dtype="<f4").reshape(h, w).astype(np.float64),
            "ao_denoised": np.frombuffer(row["ao_denoised"], dtype="<f4").reshape(h, w).astype(np.float64),
            "noise_std": np.frombuffer(row["noise_std"], dtype="<f4").reshape(h, w).astype(np.float64),
            "contact": np.frombuffer(row["contact_mask"], dtype=np.uint8).reshape(h, w).astype(bool),
            "boundary_label": np.frombuffer(row["boundary_label"], dtype="<i4").reshape(h, w),
            "boundary_source": np.frombuffer(row["boundary_source"], dtype=np.uint8).reshape(h, w),
            "meta": json.loads(row["meta_json"]),
            "affected": json.loads(row["affected_json"] or "{}"),
        }

    def load_chain(self) -> list[dict[str, Any]]:
        """Return stations in advance order and validate sequence continuity."""
        stations = self.list_stations()
        for index, station in enumerate(stations, start=1):
            if int(station["seq"]) != index:
                raise StationOrderError(
                    f"E_STATION_ORDER: station chain is not contiguous at position {index}: "
                    f"found seq={station['seq']} ({station['station_id']})"
                )
            plane = json.loads(station["splice_plane"])
            normal = np.asarray(plane.get("normal", [0, 0, 0]), dtype=float)
            if float(np.linalg.norm(normal)) < 1e-9:
                raise StationOrderError(
                    f"E_STATION_ORDER: splice plane for {station['station_id']} has no orientation"
                )
        return stations

    def read_for_continuation(self, station_id: str, expected_previous: str | None = None) -> dict[str, Any]:
        """Read the committed result for continuation, validating order."""
        chain = self.load_chain()
        ids = [s["station_id"] for s in chain]
        if station_id not in ids:
            raise StationOrderError(f"E_STATION_ORDER: unknown station {station_id}")
        idx = ids.index(station_id)
        if expected_previous is not None and idx > 0 and ids[idx - 1] != expected_previous:
            raise StationOrderError(
                f"E_STATION_ORDER: expected previous station {expected_previous}, "
                f"but chain predecessor of {station_id} is {ids[idx - 1]}"
            )
        results = self.list_results()
        mine = [r for r in results if r["station_id"] == station_id]
        if not mine:
            raise StoreError(f"no committed result for station {station_id}")
        return {"station": chain[idx], "results": mine, "chain": ids}

    def db_fingerprint(self) -> dict[str, int]:
        """Row counts used by the order-refusal test to prove nothing changed."""
        return {
            "stations": int(self.conn.execute("SELECT COUNT(*) FROM stations").fetchone()[0]),
            "results": int(self.conn.execute("SELECT COUNT(*) FROM station_results").fetchone()[0]),
            "audit": int(self.conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]),
        }
