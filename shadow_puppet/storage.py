from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def compute_digest(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


class VersionError(RuntimeError):
    def __init__(self, version: int, message: str):
        self.version = version
        self.code = "E_VERSION"
        self.detail = message
        super().__init__(f"E_VERSION: version {version}: {message}")

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": False,
            "code": "E_VERSION",
            "version": self.version,
            "message": self.detail,
        }


@dataclass
class StoredVersion:
    production: str
    version: int
    parent_version: int | None
    kind: str
    scene_seed: int | None
    digest: str
    payload: dict[str, Any]
    created_at: str


class VersionStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self._initialize()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "VersionStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def _initialize(self) -> None:
        self.connection.executescript(
            """
            PRAGMA foreign_keys = ON;
            CREATE TABLE IF NOT EXISTS solve_versions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                production TEXT NOT NULL,
                version INTEGER NOT NULL,
                parent_version INTEGER,
                kind TEXT NOT NULL,
                scene_seed INTEGER,
                digest TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                UNIQUE(production, version)
            );
            CREATE TABLE IF NOT EXISTS joint_states (
                production TEXT NOT NULL,
                version INTEGER NOT NULL,
                target_id TEXT NOT NULL,
                bone TEXT NOT NULL,
                angle_rad REAL NOT NULL,
                PRIMARY KEY (production, version, target_id, bone),
                FOREIGN KEY (production, version)
                    REFERENCES solve_versions(production, version) ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS out_of_bounds (
                production TEXT NOT NULL,
                version INTEGER NOT NULL,
                target_id TEXT NOT NULL,
                joint TEXT NOT NULL,
                bound_type TEXT NOT NULL,
                boundary_angle_rad REAL NOT NULL,
                final_angle_rad REAL NOT NULL,
                total_attempted_excess_rad REAL NOT NULL,
                max_attempted_excess_rad REAL NOT NULL,
                clamp_count INTEGER NOT NULL,
                PRIMARY KEY (production, version, target_id, joint, bound_type),
                FOREIGN KEY (production, version)
                    REFERENCES solve_versions(production, version) ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS solve_versions_production_version
                ON solve_versions(production, version);
            """
        )
        self.connection.commit()

    def next_version(self, production: str) -> int:
        row = self.connection.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 AS next_version "
            "FROM solve_versions WHERE production = ?",
            (production,),
        ).fetchone()
        return int(row["next_version"])

    def save(
        self,
        *,
        production: str,
        payload: dict[str, Any],
        kind: str = "full",
        parent_version: int | None = None,
        scene_seed: int | None = None,
        version: int | None = None,
    ) -> dict[str, Any]:
        expected_version = self.next_version(production)
        selected_version = expected_version if version is None else int(version)
        if selected_version != expected_version:
            raise ValueError(
                f"version must increase monotonically: expected {expected_version}, got {selected_version}"
            )

        envelope = {
            "production": production,
            "version": selected_version,
            "parent_version": parent_version,
            "kind": kind,
            "scene_seed": scene_seed,
            "payload": payload,
        }
        digest = compute_digest(envelope)
        payload_json = canonical_json(envelope)
        created_at = datetime.now(timezone.utc).isoformat()

        with self.connection:
            self.connection.execute(
                "INSERT INTO solve_versions("
                "production, version, parent_version, kind, scene_seed, "
                "digest, payload_json, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    production,
                    selected_version,
                    parent_version,
                    kind,
                    scene_seed,
                    digest,
                    payload_json,
                    created_at,
                ),
            )
            for row in _extract_joint_rows(payload):
                self.connection.execute(
                    "INSERT INTO joint_states("
                    "production, version, target_id, bone, angle_rad"
                    ") VALUES (?, ?, ?, ?, ?)",
                    (production, selected_version, *row),
                )
            for row in _extract_boundary_rows(payload):
                self.connection.execute(
                    "INSERT INTO out_of_bounds("
                    "production, version, target_id, joint, bound_type, "
                    "boundary_angle_rad, final_angle_rad, "
                    "total_attempted_excess_rad, max_attempted_excess_rad, clamp_count"
                    ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (production, selected_version, *row),
                )

        return {
            "production": production,
            "version": selected_version,
            "parent_version": parent_version,
            "kind": kind,
            "digest": digest,
            "created_at": created_at,
        }

    def load(self, production: str, version: int) -> StoredVersion:
        row = self.connection.execute(
            "SELECT * FROM solve_versions WHERE production = ? AND version = ?",
            (production, int(version)),
        ).fetchone()
        if row is None:
            raise VersionError(int(version), "version does not exist")
        try:
            parsed = json.loads(row["payload_json"])
        except (TypeError, json.JSONDecodeError) as error:
            raise VersionError(
                int(version), f"stored payload is not valid JSON: {error}"
            ) from error
        if not isinstance(parsed, dict):
            raise VersionError(int(version), "stored payload envelope is not an object")
        recomputed_digest = compute_digest(parsed)
        if recomputed_digest != row["digest"]:
            raise VersionError(int(version), "stored digest does not match recomputed digest")
        envelope_matches = (
            parsed.get("production") == row["production"]
            and parsed.get("version") == int(row["version"])
            and parsed.get("parent_version") == row["parent_version"]
            and parsed.get("kind") == row["kind"]
            and parsed.get("scene_seed") == row["scene_seed"]
        )
        if not envelope_matches:
            raise VersionError(int(version), "stored metadata does not match payload envelope")
        if not isinstance(parsed.get("payload"), dict):
            raise VersionError(int(version), "stored payload envelope has no result payload")

        stored_joint_rows = [
            (
                stored["target_id"],
                stored["bone"],
                float(stored["angle_rad"]),
            )
            for stored in self.connection.execute(
                "SELECT target_id, bone, angle_rad FROM joint_states "
                "WHERE production = ? AND version = ? "
                "ORDER BY target_id, bone",
                (production, int(version)),
            )
        ]
        expected_joint_rows = sorted(
            _extract_joint_rows(parsed["payload"]), key=lambda item: (item[0], item[1])
        )
        if stored_joint_rows != expected_joint_rows:
            raise VersionError(int(version), "joint-state table does not match payload")

        stored_boundary_rows = [
            tuple(stored)
            for stored in self.connection.execute(
                "SELECT target_id, joint, bound_type, boundary_angle_rad, "
                "final_angle_rad, total_attempted_excess_rad, "
                "max_attempted_excess_rad, clamp_count "
                "FROM out_of_bounds WHERE production = ? AND version = ? "
                "ORDER BY target_id, joint, bound_type",
                (production, int(version)),
            )
        ]
        expected_boundary_rows = sorted(
            _extract_boundary_rows(parsed["payload"]),
            key=lambda item: (item[0], item[1], item[2]),
        )
        if stored_boundary_rows != expected_boundary_rows:
            raise VersionError(int(version), "out-of-bounds table does not match payload")

        return StoredVersion(
            production=row["production"],
            version=int(row["version"]),
            parent_version=row["parent_version"],
            kind=row["kind"],
            scene_seed=row["scene_seed"],
            digest=row["digest"],
            payload=parsed["payload"],
            created_at=row["created_at"],
        )

    def latest_version(self, production: str) -> int | None:
        row = self.connection.execute(
            "SELECT MAX(version) AS version FROM solve_versions WHERE production = ?",
            (production,),
        ).fetchone()
        return int(row["version"]) if row["version"] is not None else None

    def list_versions(self, production: str) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT version, parent_version, kind, digest, created_at "
            "FROM solve_versions WHERE production = ? ORDER BY version",
            (production,),
        )
        return [dict(row) for row in rows]

    def target_angles(
        self,
        production: str,
        version: int,
        target_id: str | None = None,
    ) -> dict[str, float]:
        stored = self.load(production, version)
        targets = stored.payload.get("targets", [])
        selected = None
        if target_id is not None:
            for target in targets:
                if target.get("target_id") == target_id:
                    selected = target
                    break
            if selected is None:
                raise VersionError(int(version), f"target {target_id!r} is not stored")
        elif targets:
            selected = targets[0]
        if selected is None:
            raise VersionError(int(version), "no target solution is stored")
        angles = selected.get("final_angles_rad")
        if not isinstance(angles, dict):
            raise VersionError(int(version), "stored target has no final angles")
        return {str(name): float(value) for name, value in angles.items()}


def _extract_joint_rows(payload: dict[str, Any]) -> list[tuple[str, str, float]]:
    rows: list[tuple[str, str, float]] = []
    for target in payload.get("targets", []):
        target_id = str(target.get("target_id", ""))
        angles = target.get("final_angles_rad", {})
        if not isinstance(angles, dict):
            continue
        for bone, angle in angles.items():
            rows.append((target_id, str(bone), float(angle)))
    return rows


def _extract_boundary_rows(payload: dict[str, Any]) -> list[tuple[Any, ...]]:
    rows: list[tuple[Any, ...]] = []
    for target in payload.get("targets", []):
        target_id = str(target.get("target_id", ""))
        for entry in target.get("out_of_bounds", []):
            required = (
                "boundary_angle_rad",
                "final_angle_rad",
                "total_attempted_excess_rad",
                "max_attempted_excess_rad",
                "clamp_count",
            )
            if not all(field in entry for field in required):
                continue
            rows.append(
                (
                    target_id,
                    str(entry["joint"]),
                    str(entry["bound_type"]),
                    float(entry["boundary_angle_rad"]),
                    float(entry["final_angle_rad"]),
                    float(entry["total_attempted_excess_rad"]),
                    float(entry["max_attempted_excess_rad"]),
                    int(entry["clamp_count"]),
                )
            )
    return rows
