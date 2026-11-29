"""SQLite persistence for normalized models and incremental archive state."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .models import (
    MaterialState,
    NormalizedMaterial,
    SourceRef,
    TypeConclusion,
    canonical_formed_at,
)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS kernel_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS materials (
    material_id TEXT PRIMARY KEY,
    case_no TEXT NOT NULL,
    trial_stage TEXT NOT NULL,
    material_type TEXT NOT NULL,
    security_level TEXT NOT NULL,
    security_rank INTEGER NOT NULL,
    formed_at TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    content_digest TEXT NOT NULL,
    parties_json TEXT NOT NULL,
    source_schema_version TEXT NOT NULL,
    source_ref_json TEXT NOT NULL,
    declared_predecessor_id TEXT
);

CREATE TABLE IF NOT EXISTS material_states (
    material_id TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    archived_at TEXT,
    predecessor_id TEXT,
    replaced_by TEXT,
    withdrawn_at TEXT,
    conflict_reason TEXT,
    updated_by_event_id TEXT
);

CREATE TABLE IF NOT EXISTS effective_versions (
    case_no TEXT NOT NULL,
    trial_stage TEXT NOT NULL,
    material_type TEXT NOT NULL,
    material_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    source_schema_version TEXT NOT NULL,
    content_digest TEXT NOT NULL,
    trace_json TEXT NOT NULL,
    origin_id TEXT,
    PRIMARY KEY (case_no, trial_stage, material_type)
);

CREATE TABLE IF NOT EXISTS version_chains (
    material_id TEXT PRIMARY KEY,
    valid INTEGER NOT NULL,
    trace_json TEXT NOT NULL,
    origin_id TEXT,
    error_code TEXT,
    message TEXT
);

CREATE TABLE IF NOT EXISTS type_conclusions (
    case_no TEXT NOT NULL,
    trial_stage TEXT NOT NULL,
    material_type TEXT NOT NULL,
    required INTEGER NOT NULL,
    state TEXT NOT NULL,
    complete INTEGER NOT NULL,
    missing INTEGER NOT NULL,
    blocked INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    revision INTEGER NOT NULL,
    updated_event_id TEXT,
    PRIMARY KEY (case_no, trial_stage, material_type)
);

CREATE TABLE IF NOT EXISTS case_conclusions (
    case_no TEXT NOT NULL,
    trial_stage TEXT NOT NULL,
    complete INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    revision INTEGER NOT NULL,
    updated_event_id TEXT,
    PRIMARY KEY (case_no, trial_stage)
);

CREATE TABLE IF NOT EXISTS processed_events (
    event_id TEXT PRIMARY KEY,
    event_hash TEXT NOT NULL,
    logical_time TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    sort_key_json TEXT NOT NULL,
    status TEXT NOT NULL,
    errors_json TEXT NOT NULL,
    result_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recompute_log (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    case_no TEXT NOT NULL,
    trial_stage TEXT NOT NULL,
    material_type TEXT NOT NULL,
    revision_after INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS normalization_rejections (
    entry_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT,
    payload_json TEXT NOT NULL
);

CREATE VIEW IF NOT EXISTS material_version_keys AS
SELECT
    m.material_id,
    m.case_no || '|' || m.trial_stage AS partition_key,
    m.material_type || ':v' || m.version_no AS version_key,
    m.material_type,
    m.version_no,
    m.formed_at,
    s.status
FROM materials AS m
LEFT JOIN material_states AS s ON s.material_id = m.material_id;
"""


class SQLiteStore:
    def __init__(self, path: str | Path):
        raw_path = str(path)
        self.path = (
            ":memory:"
            if raw_path == ":memory:"
            else str(Path(raw_path).expanduser())
        )
        if self.path != ":memory:":
            Path(self.path).resolve().parent.mkdir(
                parents=True, exist_ok=True
            )
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.initialize()

    def initialize(self) -> None:
        self.connection.executescript(_SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    def reset(self) -> None:
        with self.connection:
            for table in (
                "normalization_rejections",
                "recompute_log",
                "processed_events",
                "case_conclusions",
                "type_conclusions",
                "version_chains",
                "effective_versions",
                "material_states",
                "materials",
                "kernel_meta",
            ):
                self.connection.execute(f"DELETE FROM {table}")
        self.initialize()

    def load_meta_value(self, key: str) -> str | None:
        row = self.connection.execute(
            "SELECT value FROM kernel_meta WHERE key = ?", (key,)
        ).fetchone()
        return None if row is None else str(row["value"])

    def set_meta_value(self, key: str, value: str) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO kernel_meta(key, value) VALUES(?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def has_snapshot(self) -> bool:
        row = self.connection.execute(
            "SELECT COUNT(*) AS count FROM materials"
        ).fetchone()
        return bool(row and row["count"])

    def load_material_snapshot(
        self,
    ) -> tuple[dict[str, NormalizedMaterial], dict[str, MaterialState]]:
        material_rows = self.connection.execute(
            "SELECT * FROM materials ORDER BY material_id"
        ).fetchall()
        state_rows = self.connection.execute(
            "SELECT * FROM material_states ORDER BY material_id"
        ).fetchall()
        materials: dict[str, NormalizedMaterial] = {}
        for row in material_rows:
            source_ref_value = json.loads(row["source_ref_json"])
            material = NormalizedMaterial(
                material_id=str(row["material_id"]),
                case_no=str(row["case_no"]),
                trial_stage=str(row["trial_stage"]),
                material_type=str(row["material_type"]),
                security_level=str(row["security_level"]),
                formed_at=str(row["formed_at"]),
                version_no=int(row["version_no"]),
                content_digest=str(row["content_digest"]),
                parties=tuple(json.loads(row["parties_json"])),
                source_schema_version=str(row["source_schema_version"]),
                source_ref=SourceRef.from_dict(source_ref_value),
                declared_predecessor_id=row["declared_predecessor_id"],
            )
            materials[material.material_id] = material
        states: dict[str, MaterialState] = {}
        for row in state_rows:
            state = MaterialState(
                material_id=str(row["material_id"]),
                status=str(row["status"]),
                archived_at=row["archived_at"],
                predecessor_id=row["predecessor_id"],
                replaced_by=row["replaced_by"],
                withdrawn_at=row["withdrawn_at"],
                conflict_reason=row["conflict_reason"],
                updated_by_event_id=row["updated_by_event_id"],
            )
            states[state.material_id] = state
        return materials, states

    def load_type_conclusions(
        self,
    ) -> dict[tuple[str, str, str], TypeConclusion]:
        rows = self.connection.execute(
            "SELECT * FROM type_conclusions"
        ).fetchall()
        results: dict[tuple[str, str, str], TypeConclusion] = {}
        for row in rows:
            conclusion = TypeConclusion.from_dict(
                json.loads(row["payload_json"])
            )
            key = (
                conclusion.case_no,
                conclusion.trial_stage,
                conclusion.material_type,
            )
            results[key] = conclusion
        return results

    def load_case_results(self) -> dict[tuple[str, str], dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM case_conclusions"
        ).fetchall()
        results: dict[tuple[str, str], dict[str, Any]] = {}
        for row in rows:
            payload = json.loads(row["payload_json"])
            results[(str(row["case_no"]), str(row["trial_stage"]))] = payload
        return results

    def load_processed_events(self) -> dict[str, dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT * FROM processed_events"
        ).fetchall()
        results: dict[str, dict[str, Any]] = {}
        for row in rows:
            event_id = str(row["event_id"])
            results[event_id] = {
                "event_id": event_id,
                "event_hash": str(row["event_hash"]),
                "logical_time": str(row["logical_time"]),
                "sequence": int(row["sequence"]),
                "sort_key": json.loads(row["sort_key_json"]),
                "status": str(row["status"]),
                "errors": json.loads(row["errors_json"]),
                "result": json.loads(row["result_json"]),
            }
        return results

    def load_recompute_log(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT event_id, case_no, trial_stage, material_type, revision_after
            FROM recompute_log ORDER BY entry_id
            """
        ).fetchall()
        return [
            {
                "event_id": str(row["event_id"]),
                "case_no": str(row["case_no"]),
                "trial_stage": str(row["trial_stage"]),
                "material_type": str(row["material_type"]),
                "revision_after": int(row["revision_after"]),
            }
            for row in rows
        ]

    def load_normalization_rejections(self) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            "SELECT payload_json FROM normalization_rejections ORDER BY entry_id"
        ).fetchall()
        return [json.loads(row["payload_json"]) for row in rows]

    def persist_kernel(self, kernel: Any) -> None:
        with self.connection:
            for table in (
                "normalization_rejections",
                "recompute_log",
                "processed_events",
                "case_conclusions",
                "type_conclusions",
                "version_chains",
                "effective_versions",
                "material_states",
                "materials",
            ):
                self.connection.execute(f"DELETE FROM {table}")

            for material in kernel.materials.values():
                self.connection.execute(
                    """
                    INSERT INTO materials(
                        material_id, case_no, trial_stage, material_type,
                        security_level, security_rank, formed_at, version_no,
                        content_digest, parties_json, source_schema_version,
                        source_ref_json, declared_predecessor_id
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        material.material_id,
                        material.case_no,
                        material.trial_stage,
                        material.material_type,
                        material.security_level,
                        material.security_rank,
                        material.formed_at,
                        material.version_no,
                        material.content_digest,
                        json.dumps(
                            list(material.parties),
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        material.source_schema_version,
                        json.dumps(
                            material.source_ref.to_dict(),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        material.declared_predecessor_id,
                    ),
                )

            for state in kernel.states.values():
                self.connection.execute(
                    """
                    INSERT INTO material_states(
                        material_id, status, archived_at, predecessor_id,
                        replaced_by, withdrawn_at, conflict_reason,
                        updated_by_event_id
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        state.material_id,
                        state.status,
                        state.archived_at,
                        state.predecessor_id,
                        state.replaced_by,
                        state.withdrawn_at,
                        state.conflict_reason,
                        state.updated_by_event_id,
                    ),
                )

            for item in kernel.effective_versions():
                self.connection.execute(
                    """
                    INSERT INTO effective_versions(
                        case_no, trial_stage, material_type, material_id,
                        version_no, source_schema_version, content_digest,
                        trace_json, origin_id
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item["case_no"],
                        item["trial_stage"],
                        item["material_type"],
                        item["material_id"],
                        item["version_no"],
                        item["source_schema_version"],
                        item["content_digest"],
                        json.dumps(item["trace_chain"], separators=(",", ":")),
                        item["origin_id"],
                    ),
                )

            for info in kernel.chain_snapshot():
                self.connection.execute(
                    """
                    INSERT INTO version_chains(
                        material_id, valid, trace_json, origin_id,
                        error_code, message
                    ) VALUES(?, ?, ?, ?, ?, ?)
                    """,
                    (
                        info["material_id"],
                        1 if info["valid"] else 0,
                        json.dumps(
                            info["trace_chain"], separators=(",", ":")
                        ),
                        info["origin_id"],
                        info["error_code"],
                        info["message"],
                    ),
                )

            for conclusion in kernel.type_results.values():
                payload = conclusion.to_dict()
                self.connection.execute(
                    """
                    INSERT INTO type_conclusions(
                        case_no, trial_stage, material_type, required, state,
                        complete, missing, blocked, payload_json, revision,
                        updated_event_id
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conclusion.case_no,
                        conclusion.trial_stage,
                        conclusion.material_type,
                        1 if conclusion.required else 0,
                        conclusion.state,
                        1 if conclusion.complete else 0,
                        1 if conclusion.missing else 0,
                        1 if conclusion.blocked else 0,
                        json.dumps(
                            payload,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        conclusion.revision,
                        conclusion.updated_by_event_id,
                    ),
                )

            for case_result in kernel.case_results.values():
                self.connection.execute(
                    """
                    INSERT INTO case_conclusions(
                        case_no, trial_stage, complete, payload_json,
                        revision, updated_event_id
                    ) VALUES(?, ?, ?, ?, ?, ?)
                    """,
                    (
                        case_result["case_no"],
                        case_result["trial_stage"],
                        1 if case_result["complete"] else 0,
                        json.dumps(
                            case_result,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                        int(case_result["revision"]),
                        case_result["updated_by_event_id"],
                    ),
                )

            for event in kernel.processed_events.values():
                self.connection.execute(
                    """
                    INSERT INTO processed_events(
                        event_id, event_hash, logical_time, sequence,
                        sort_key_json, status, errors_json, result_json
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event["event_id"],
                        event["event_hash"],
                        event["logical_time"],
                        int(event["sequence"]),
                        json.dumps(event["sort_key"], separators=(",", ":")),
                        event["status"],
                        json.dumps(
                            event.get("errors", []),
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        json.dumps(
                            event.get("result", {}),
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    ),
                )

            for item in kernel.recompute_log:
                self.connection.execute(
                    """
                    INSERT INTO recompute_log(
                        event_id, case_no, trial_stage, material_type,
                        revision_after
                    ) VALUES(?, ?, ?, ?, ?)
                    """,
                    (
                        item["event_id"],
                        item["case_no"],
                        item["trial_stage"],
                        item["material_type"],
                        int(item["revision_after"]),
                    ),
                )

            for rejection in kernel.normalization_rejections:
                self.connection.execute(
                    """
                    INSERT INTO normalization_rejections(code, payload_json)
                    VALUES(?, ?)
                    """,
                    (
                        rejection.get("code"),
                        json.dumps(
                            rejection,
                            ensure_ascii=False,
                            sort_keys=True,
                            separators=(",", ":"),
                        ),
                    ),
                )

            self.connection.execute(
                """
                INSERT INTO kernel_meta(key, value) VALUES('clearance', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (kernel.clearance,),
            )
            if kernel.last_cursor is not None:
                cursor_time = kernel.last_cursor[0]
                if hasattr(cursor_time, "isoformat"):
                    cursor_time = canonical_formed_at(
                        cursor_time.isoformat()
                    )
                cursor = [
                    cursor_time,
                    kernel.last_cursor[1],
                    kernel.last_cursor[2],
                ]
            else:
                cursor = None
            self.connection.execute(
                """
                INSERT INTO kernel_meta(key, value) VALUES('last_cursor', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (
                    json.dumps(cursor, separators=(",", ":")),
                ),
            )

