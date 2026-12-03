"""Deterministic construction of the sample bridge-monitoring database."""

from __future__ import annotations

import os
import random
import sqlite3
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from .errors import GenerationError
from .schema import SCHEMA

COMPONENT_ROWS = 180
POINTS_PER_COMPONENT = 4
EVENT_DAYS = 30

_BRIDGES = ("JZ-01", "JZ-02", "JZ-03", "JZ-04", "JZ-05", "JZ-06")
_COMPONENT_TYPES = ("girder", "pier", "deck", "bearing", "cable", "expansion_joint")
_MATERIALS = ("concrete", "steel", "composite")
_SENSOR_TYPES = ("vibration", "strain", "acceleration", "temperature")


@dataclass(frozen=True)
class GeneratedDatabase:
    path: Path
    seed: int
    table_rows: dict[str, int]


def _iso_hour(day_offset: int, hour: int) -> str:
    start = datetime(2026, 1, 1)
    stamp = start + timedelta(days=day_offset, hours=hour)
    return stamp.strftime("%Y-%m-%dT%H:00:00")


def _observed_at(event_hour: str, minute: int) -> str:
    return event_hour[:14] + f"{minute:02d}:00"


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        PRAGMA journal_mode = DELETE;
        PRAGMA synchronous = OFF;
        CREATE TABLE components (
            component_id INTEGER PRIMARY KEY,
            bridge_id TEXT NOT NULL,
            component_type TEXT NOT NULL,
            span_m INTEGER NOT NULL,
            material TEXT NOT NULL,
            commission_year INTEGER NOT NULL,
            load_rating REAL,
            inspection_note TEXT
        );
        CREATE TABLE measurement_points (
            point_id INTEGER PRIMARY KEY,
            component_id INTEGER NOT NULL,
            sensor_code TEXT NOT NULL,
            sensor_type TEXT NOT NULL,
            channel_no INTEGER NOT NULL,
            install_date TEXT NOT NULL,
            active INTEGER NOT NULL,
            description TEXT
        );
        CREATE TABLE sensor_events (
            event_id INTEGER PRIMARY KEY,
            point_id INTEGER NOT NULL,
            event_hour TEXT NOT NULL,
            value REAL,
            quality INTEGER,
            observed_at TEXT NOT NULL,
            raw_payload TEXT
        );
        CREATE INDEX idx_components_bridge ON components(bridge_id);
        CREATE INDEX idx_points_component ON measurement_points(component_id);
        CREATE INDEX idx_events_point_hour ON sensor_events(point_id, event_hour);
        """
    )


def generate_sample_database(
    workdir: str | Path,
    seed: int = 20260101,
    filename: str = "sample.db",
) -> GeneratedDatabase:
    """Generate tables from a fixed seed and atomically replace the sample DB."""

    rng = random.Random(seed)
    directory = Path(workdir)
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / filename
    temporary = directory / f".{filename}.tmp"
    if temporary.exists():
        temporary.unlink()

    conn = sqlite3.connect(temporary)
    try:
        _create_schema(conn)

        component_values: list[tuple[object, ...]] = []
        for component_id in range(1, COMPONENT_ROWS + 1):
            bridge_id = _BRIDGES[(component_id - 1) % len(_BRIDGES)]
            component_type = rng.choice(_COMPONENT_TYPES)
            span_m = rng.choice((18, 24, 30, 36, 42, 48, 60))
            material = rng.choice(_MATERIALS)
            commission_year = rng.randint(1998, 2022)
            load_rating = rng.randint(35, 95)
            note = None if rng.random() < 0.14 else f"巡检记录-{component_id:04d}"
            component_values.append(
                (
                    component_id,
                    bridge_id,
                    component_type,
                    span_m,
                    material,
                    commission_year,
                    load_rating,
                    note,
                )
            )
        conn.executemany(
            "INSERT INTO components VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            component_values,
        )

        point_values: list[tuple[object, ...]] = []
        event_rows: list[tuple[object, ...]] = []
        point_id = 0
        event_id = 0
        for component_id in range(1, COMPONENT_ROWS + 1):
            for slot in range(POINTS_PER_COMPONENT):
                point_id += 1
                sensor_type = _SENSOR_TYPES[(component_id + slot) % len(_SENSOR_TYPES)]
                sensor_code = f"SP-{point_id:04d}"
                channel_no = slot + 1
                install_date = f"{(2018 + component_id % 6):04d}-0{1 + slot}-01"
                active = 0 if rng.random() < 0.12 else 1
                description = None if rng.random() < 0.18 else f"{sensor_type}-{point_id:04d}"
                point_values.append(
                    (
                        point_id,
                        component_id,
                        sensor_code,
                        sensor_type,
                        channel_no,
                        install_date,
                        active,
                        description,
                    )
                )

                event_count = rng.randint(10, 14)
                for _ in range(event_count):
                    event_id += 1
                    day_offset = rng.randrange(EVENT_DAYS)
                    hour = rng.randrange(24)
                    event_hour = _iso_hour(day_offset, hour)
                    value: int | None
                    if rng.random() < 0.03:
                        value = None
                    else:
                        value = rng.randint(8, 560)
                    quality = None if rng.random() < 0.11 else rng.randint(0, 5)
                    observed_at = _observed_at(event_hour, rng.choice((5, 15, 25, 35, 45)))
                    raw_payload = f"frame:{event_id:06d}:{rng.randrange(0, 16):x}"
                    event_rows.append(
                        (
                            event_id,
                            point_id,
                            event_hour,
                            value,
                            quality,
                            observed_at,
                            raw_payload,
                        )
                    )

        conn.executemany(
            "INSERT INTO measurement_points VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            point_values,
        )
        conn.executemany(
            "INSERT INTO sensor_events VALUES (?, ?, ?, ?, ?, ?, ?)",
            event_rows,
        )
        conn.commit()
        table_rows = {
            "components": conn.execute("SELECT COUNT(*) FROM components").fetchone()[0],
            "measurement_points": conn.execute(
                "SELECT COUNT(*) FROM measurement_points"
            ).fetchone()[0],
            "sensor_events": conn.execute("SELECT COUNT(*) FROM sensor_events").fetchone()[0],
        }
    finally:
        conn.close()

    try:
        os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink()
        except OSError:
            pass
        raise GenerationError(f"cannot publish sample database: {exc}") from exc

    for table in SCHEMA.tables:
        if table.name not in table_rows:
            raise GenerationError(f"missing generated table: {table.name}")
    return GeneratedDatabase(path=target, seed=seed, table_rows=table_rows)


def connect_readonly(path: str | Path) -> sqlite3.Connection:
    """Open the generated sample database without permitting accidental writes."""

    uri = Path(path).resolve().as_uri() + "?mode=ro"
    return sqlite3.connect(uri, uri=True)


def database_digest(conn: sqlite3.Connection) -> str:
    """Hash every generated row in primary-key order for reproducibility checks."""

    hasher = hashlib.sha256()
    for table in SCHEMA.tables:
        primary_key = table.columns[0].name
        statement = f'SELECT * FROM "{table.name}" ORDER BY "{primary_key}"'
        for row in conn.execute(statement):
            payload = json.dumps(
                row,
                ensure_ascii=False,
                separators=(",", ":"),
            )
            hasher.update(table.name.encode("utf-8"))
            hasher.update(b"\n")
            hasher.update(payload.encode("utf-8"))
            hasher.update(b"\n")
    return hasher.hexdigest()
