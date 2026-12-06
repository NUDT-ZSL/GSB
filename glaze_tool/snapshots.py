"""SQLite snapshot storage and exact rerun verification."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError, E_SNAPSHOT_CORRUPT, E_SNAPSHOT_NOT_FOUND
from .generation import generate_surface
from .shape import build_mesh, load_shape_params
from .validation import build_violation_report

SCHEMA_VERSION = "glaze-snapshot/v1"


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS snapshots (
            version TEXT PRIMARY KEY,
            schema_version TEXT NOT NULL,
            created_at TEXT NOT NULL,
            config_hash TEXT NOT NULL,
            payload_hash TEXT NOT NULL,
            seed INTEGER NOT NULL,
            steps INTEGER NOT NULL,
            condition_json TEXT NOT NULL,
            shape_json TEXT NOT NULL,
            colors_json TEXT NOT NULL,
            violations_json TEXT NOT NULL,
            mesh_json TEXT NOT NULL,
            params_json TEXT NOT NULL,
            logs_json TEXT NOT NULL,
            run_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS snapshot_events (
            event_id INTEGER PRIMARY KEY AUTOINCREMENT,
            version TEXT NOT NULL,
            action TEXT NOT NULL,
            created_at TEXT NOT NULL,
            previous_config_hash TEXT,
            previous_payload_hash TEXT,
            current_config_hash TEXT NOT NULL,
            current_payload_hash TEXT NOT NULL,
            version_changed INTEGER NOT NULL
        );
        """
    )
    return connection


def save_snapshot(
    db_path: str | Path,
    version: str,
    condition: dict[str, Any],
    shape_field: dict[str, Any],
    colors: list[list[int]] | np.ndarray,
    violations: dict[str, Any],
    mesh_payload: dict[str, Any],
    params_payload: dict[str, Any],
    logs: list[dict[str, Any]],
    run_metadata: dict[str, Any],
    seed: int,
    steps: int,
) -> dict[str, Any]:
    version = str(version).strip()
    if not version:
        raise BusinessError(E_SNAPSHOT_CORRUPT, "Snapshot version cannot be empty")
    color_records = (
        colors.tolist() if isinstance(colors, np.ndarray) else colors
    )
    config = {
        "condition": condition,
        "mesh": mesh_payload,
        "params": params_payload,
        "seed": int(seed),
        "steps": int(steps),
    }
    config_hash = _hash(config)
    payload = {
        "condition": condition,
        "shape": shape_field,
        "colors": color_records,
        "violations": violations,
        "logs": logs,
        "run": run_metadata,
    }
    payload_hash = _hash(payload)
    now = datetime.now(timezone.utc).isoformat()

    connection = _connect(db_path)
    try:
        with connection:
            previous = connection.execute(
                "SELECT config_hash, payload_hash FROM snapshots WHERE version = ?",
                (version,),
            ).fetchone()
            previous_config_hash = previous[0] if previous else None
            previous_payload_hash = previous[1] if previous else None
            if previous and previous[0] == config_hash and previous[1] == payload_hash:
                action = "unchanged"
            elif previous:
                action = "replace"
            else:
                action = "insert"

            if action != "unchanged":
                connection.execute(
                    """
                    INSERT INTO snapshots (
                        version, schema_version, created_at, config_hash, payload_hash,
                        seed, steps, condition_json, shape_json, colors_json,
                        violations_json, mesh_json, params_json, logs_json, run_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(version) DO UPDATE SET
                        schema_version=excluded.schema_version,
                        created_at=excluded.created_at,
                        config_hash=excluded.config_hash,
                        payload_hash=excluded.payload_hash,
                        seed=excluded.seed,
                        steps=excluded.steps,
                        condition_json=excluded.condition_json,
                        shape_json=excluded.shape_json,
                        colors_json=excluded.colors_json,
                        violations_json=excluded.violations_json,
                        mesh_json=excluded.mesh_json,
                        params_json=excluded.params_json,
                        logs_json=excluded.logs_json,
                        run_json=excluded.run_json
                    """,
                    (
                        version,
                        SCHEMA_VERSION,
                        now,
                        config_hash,
                        payload_hash,
                        int(seed),
                        int(steps),
                        _canonical_json(condition),
                        _canonical_json(shape_field),
                        _canonical_json(color_records),
                        _canonical_json(violations),
                        _canonical_json(mesh_payload),
                        _canonical_json(params_payload),
                        _canonical_json(logs),
                        _canonical_json(run_metadata),
                    ),
                )
            version_changed = previous is not None and (
                previous_config_hash != config_hash or previous_payload_hash != payload_hash
            )
            connection.execute(
                """
                INSERT INTO snapshot_events (
                    version, action, created_at, previous_config_hash, previous_payload_hash,
                    current_config_hash, current_payload_hash, version_changed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    action,
                    now,
                    previous_config_hash,
                    previous_payload_hash,
                    config_hash,
                    payload_hash,
                    int(version_changed or previous is None),
                ),
            )
    finally:
        connection.close()

    return {
        "schema": SCHEMA_VERSION,
        "db": str(db_path),
        "version": version,
        "action": action,
        "version_changed": bool(version_changed or previous is None),
        "config_hash": config_hash,
        "payload_hash": payload_hash,
        "previous_config_hash": previous_config_hash,
        "previous_payload_hash": previous_payload_hash,
        "created_at": now,
    }


def query_snapshot(db_path: str | Path, version: str) -> dict[str, Any]:
    connection = _connect(db_path)
    try:
        row = connection.execute(
            """
            SELECT version, schema_version, created_at, config_hash, payload_hash,
                   seed, steps, condition_json, shape_json, colors_json,
                   violations_json, mesh_json, params_json, logs_json, run_json
            FROM snapshots WHERE version = ?
            """,
            (str(version),),
        ).fetchone()
        if row is None:
            raise BusinessError(
                E_SNAPSHOT_NOT_FOUND,
                f"Snapshot version not found: {version}",
                {"version": str(version), "db": str(db_path)},
            )
        events = connection.execute(
            """
            SELECT action, created_at, previous_config_hash, previous_payload_hash,
                   current_config_hash, current_payload_hash, version_changed
            FROM snapshot_events WHERE version = ? ORDER BY event_id
            """,
            (str(version),),
        ).fetchall()
    finally:
        connection.close()

    try:
        result = {
            "schema": row[1],
            "version": row[0],
            "created_at": row[2],
            "config_hash": row[3],
            "payload_hash": row[4],
            "seed": int(row[5]),
            "steps": int(row[6]),
            "condition": json.loads(row[7]),
            "shape": json.loads(row[8]),
            "colors": json.loads(row[9]),
            "violations": json.loads(row[10]),
            "mesh": json.loads(row[11]),
            "params": json.loads(row[12]),
            "logs": json.loads(row[13]),
            "run": json.loads(row[14]),
            "event_history": [
                {
                    "action": event[0],
                    "created_at": event[1],
                    "previous_config_hash": event[2],
                    "previous_payload_hash": event[3],
                    "current_config_hash": event[4],
                    "current_payload_hash": event[5],
                    "version_changed": bool(event[6]),
                }
                for event in events
            ],
        }
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise BusinessError(
            E_SNAPSHOT_CORRUPT,
            "Snapshot payload cannot be decoded",
            {"version": str(version), "why": str(exc)},
        ) from exc
    return result


def rerun_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    mesh = build_mesh(snapshot["mesh"])
    params = load_shape_params(snapshot["params"], mesh.vertex_count)
    result = generate_surface(
        snapshot["condition"],
        mesh,
        snapshot["params"],
        snapshot["seed"],
        snapshot["steps"],
    )
    violations = build_violation_report(
        mesh, result["colors"], result["shape_field"], snapshot["params"]
    )
    stored_colors = np.asarray(snapshot["colors"], dtype=np.int64)
    colors_equal = bool(stored_colors.shape == result["colors"].shape and np.array_equal(stored_colors, result["colors"]))
    violations_equal = _canonical_json(snapshot["violations"]) == _canonical_json(violations)
    color_mismatches = (
        np.flatnonzero(np.any(stored_colors != result["colors"], axis=1)).tolist()
        if stored_colors.shape == result["colors"].shape
        else list(range(mesh.vertex_count))
    )
    return {
        "version": snapshot["version"],
        "seed": snapshot["seed"],
        "steps": snapshot["steps"],
        "colors_equal": colors_equal,
        "violations_equal": violations_equal,
        "color_mismatch_vertices": color_mismatches,
        "reloaded_colors": result["colors"].tolist(),
        "recomputed_violations": violations,
        "reloaded_generation": {
            "palette_interval": result["palette_interval"],
            "logs": result["logs"],
        },
    }

