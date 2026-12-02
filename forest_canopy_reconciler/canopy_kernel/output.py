"""JSON 报告与 SQLite 持久化输出。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .errors import OutputWriteError
from .parser import LogEntry
from .schema import canonical_json

JSON_OUTPUTS = {
    "merged_records.json": "merged_records",
    "field_conflicts.json": "field_conflicts",
    "manual_confirmation.json": "manual_confirmations",
    "value_sources.json": "value_sources",
    "replay_decisions.json": "replay_decisions",
    "duplicate_deliveries.json": "duplicate_deliveries",
    "object_audits.json": "object_audits",
}


def write_json_file(path: Path, payload: Any) -> None:
    try:
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )
    except OSError as exc:
        raise OutputWriteError(
            f"无法写入 JSON 输出: {path}", details={"path": str(path), "error": exc.strerror or str(exc)}
        ) from exc


def write_json_outputs(output_dir: str | Path, result: dict[str, Any]) -> dict[str, Path]:
    directory = Path(output_dir)
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise OutputWriteError(
            f"无法创建输出目录: {directory}",
            details={"path": str(directory), "error": exc.strerror or str(exc)},
        ) from exc

    paths: dict[str, Path] = {}
    for filename, result_key in JSON_OUTPUTS.items():
        path = directory / filename
        write_json_file(path, result.get(result_key, []))
        paths[filename] = path

    report = {
        "schema_version": result.get("schema_version", "1.0"),
        "engine": result.get("engine", "canopy_kernel"),
        "counts": result.get("counts", {}),
        "output_files": list(JSON_OUTPUTS.keys()),
        "sqlite_database": "canopy_reconciliation.db",
    }
    report_path = directory / "reconciliation_report.json"
    write_json_file(report_path, report)
    paths["reconciliation_report.json"] = report_path
    return paths


def _json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _scalar_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS run_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS merged_records (
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    object_key TEXT PRIMARY KEY,
    status TEXT NOT NULL,
    values_json TEXT NOT NULL,
    field_status_json TEXT NOT NULL,
    version_vector_json TEXT NOT NULL,
    baseline_version_vector_json TEXT NOT NULL,
    unique_entry_count INTEGER NOT NULL,
    duplicate_extra_deliveries INTEGER NOT NULL,
    adopted_field_count INTEGER NOT NULL,
    conflict_field_count INTEGER NOT NULL,
    pending_source_field_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS merged_fields (
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    object_key TEXT NOT NULL,
    field_name TEXT NOT NULL,
    field_label TEXT,
    resolution_status TEXT NOT NULL,
    value_json TEXT,
    value_type TEXT,
    conflict_id TEXT,
    source_id TEXT,
    source_kind TEXT,
    site_id TEXT,
    entry_id TEXT,
    logical_time TEXT,
    version_vector_json TEXT,
    relation TEXT,
    compared_state_version_vector_json TEXT,
    resolution_basis TEXT,
    trace_status TEXT,
    review_reason TEXT,
    delivery_count INTEGER,
    PRIMARY KEY (plot_id, species_id, field_name)
);

CREATE TABLE IF NOT EXISTS value_sources (
    source_id TEXT PRIMARY KEY,
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    object_key TEXT NOT NULL,
    field_name TEXT NOT NULL,
    field_label TEXT,
    adopted_value_json TEXT,
    resolution_status TEXT,
    source_kind TEXT,
    site_id TEXT,
    source_site_id TEXT,
    entry_id TEXT,
    logical_time TEXT,
    version_vector_json TEXT,
    version_vector_relation TEXT,
    compared_state_version_vector_json TEXT,
    resolution_basis TEXT,
    trace_status TEXT NOT NULL,
    review_reason TEXT,
    delivery_count INTEGER,
    entry_id_generated INTEGER
);

CREATE TABLE IF NOT EXISTS field_conflicts (
    conflict_id TEXT PRIMARY KEY,
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    object_key TEXT NOT NULL,
    field_name TEXT NOT NULL,
    field_label TEXT,
    conflict_type TEXT NOT NULL,
    conflict_relation TEXT,
    status TEXT NOT NULL,
    candidate_count INTEGER NOT NULL,
    candidates_json TEXT NOT NULL,
    participating_version_vectors_json TEXT NOT NULL,
    reason TEXT
);

CREATE TABLE IF NOT EXISTS conflict_candidates (
    conflict_id TEXT NOT NULL,
    candidate_index INTEGER NOT NULL,
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    field_name TEXT NOT NULL,
    value_json TEXT,
    site_id TEXT,
    entry_id TEXT,
    logical_time TEXT,
    version_vector_json TEXT,
    replay_relation TEXT,
    compared_state_version_vector_json TEXT,
    source_kind TEXT,
    delivery_count INTEGER,
    PRIMARY KEY (conflict_id, candidate_index)
);

CREATE TABLE IF NOT EXISTS manual_confirmations (
    confirmation_id TEXT PRIMARY KEY,
    conflict_id TEXT NOT NULL,
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    object_key TEXT NOT NULL,
    field_name TEXT NOT NULL,
    field_label TEXT,
    status TEXT NOT NULL,
    payload_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS replay_decisions (
    decision_id TEXT PRIMARY KEY,
    decision_sequence INTEGER NOT NULL,
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    object_key TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    logical_time TEXT,
    relation TEXT NOT NULL,
    candidate_version_vector_json TEXT NOT NULL,
    current_version_vector_before_json TEXT NOT NULL,
    merged_version_vector_after_json TEXT NOT NULL,
    field_updates_json TEXT NOT NULL,
    delivery_count INTEGER
);

CREATE TABLE IF NOT EXISTS duplicate_deliveries (
    duplicate_key_json TEXT PRIMARY KEY,
    representative_entry_id TEXT NOT NULL,
    raw_delivery_count INTEGER NOT NULL,
    duplicate_entry_ids_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parsed_log_entries (
    source_index INTEGER PRIMARY KEY,
    entry_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    plot_id TEXT NOT NULL,
    species_id TEXT NOT NULL,
    logical_time TEXT,
    version_vector_json TEXT NOT NULL,
    changes_json TEXT NOT NULL,
    version_vector_source TEXT,
    entry_id_generated INTEGER,
    observed_at TEXT,
    delivery_count INTEGER
);

CREATE INDEX IF NOT EXISTS idx_merged_fields_object ON merged_fields(plot_id, species_id);
CREATE INDEX IF NOT EXISTS idx_value_sources_object_field ON value_sources(plot_id, species_id, field_name);
CREATE INDEX IF NOT EXISTS idx_conflicts_object ON field_conflicts(plot_id, species_id, field_name);
CREATE INDEX IF NOT EXISTS idx_manual_object ON manual_confirmations(plot_id, species_id, field_name);
CREATE INDEX IF NOT EXISTS idx_decisions_object ON replay_decisions(plot_id, species_id);
"""


def write_sqlite_database(
    output_dir: str | Path,
    result: dict[str, Any],
    *,
    db_filename: str = "canopy_reconciliation.db",
    metadata: dict[str, Any] | None = None,
    entries: list[LogEntry] | None = None,
) -> Path:
    directory = Path(output_dir)
    directory.mkdir(parents=True, exist_ok=True)
    db_path = directory / db_filename
    try:
        db_path.unlink(missing_ok=True)
    except OSError as exc:
        raise OutputWriteError(
            f"无法重建 SQLite 数据库: {db_path}", details={"path": str(db_path), "error": exc.strerror or str(exc)}
        ) from exc

    try:
        conn = sqlite3.connect(db_path)
    except sqlite3.Error as exc:
        raise OutputWriteError(
            f"无法打开 SQLite 数据库: {db_path}", details={"path": str(db_path), "error": str(exc)}
        ) from exc

    try:
        conn.executescript(SCHEMA_SQL)

        meta = dict(metadata or {})
        meta["schema_version"] = result.get("schema_version", "1.0")
        meta["engine"] = result.get("engine", "canopy_kernel")
        meta["counts"] = result.get("counts", {})
        conn.executemany(
            "INSERT INTO run_meta(key, value) VALUES (?, ?)",
            [(str(key), _json_text(value) if not isinstance(value, str) else value) for key, value in meta.items()],
        )

        for record in result["merged_records"]:
            conn.execute(
                """
                INSERT INTO merged_records(
                    plot_id, species_id, object_key, status, values_json, field_status_json,
                    version_vector_json, baseline_version_vector_json, unique_entry_count,
                    duplicate_extra_deliveries, adopted_field_count, conflict_field_count,
                    pending_source_field_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["plot_id"],
                    record["species_id"],
                    record["object_key"],
                    record["status"],
                    _json_text(record["values"]),
                    _json_text(record["field_status"]),
                    _json_text(record["version_vector"]),
                    _json_text(record["baseline_version_vector"]),
                    int(record["unique_entry_count"]),
                    int(record["duplicate_extra_deliveries"]),
                    len(record["adopted_fields"]),
                    len(record["conflict_fields"]),
                    len(record["pending_source_fields"]),
                ),
            )
            for resolution in record["field_resolutions"]:
                source = resolution.get("source") or {}
                conn.execute(
                    """
                    INSERT INTO merged_fields(
                        plot_id, species_id, object_key, field_name, field_label,
                        resolution_status, value_json, value_type, conflict_id, source_id,
                        source_kind, site_id, entry_id, logical_time, version_vector_json,
                        relation, compared_state_version_vector_json, resolution_basis,
                        trace_status, review_reason, delivery_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        record["plot_id"],
                        record["species_id"],
                        record["object_key"],
                        resolution["field_name"],
                        resolution.get("field_label"),
                        resolution["status"],
                        _json_text(resolution.get("value")),
                        _scalar_type(resolution.get("value")),
                        resolution.get("conflict_id"),
                        source.get("source_id"),
                        source.get("source_kind"),
                        source.get("site_id"),
                        source.get("entry_id"),
                        None if source.get("logical_time") is None else str(source.get("logical_time")),
                        _json_text(source.get("version_vector") or {}),
                        source.get("version_vector_relation"),
                        _json_text(source.get("compared_state_version_vector") or {}),
                        source.get("resolution_basis"),
                        source.get("trace_status") or ("conflict_candidate" if resolution["status"] == "conflict" else None),
                        source.get("review_reason"),
                        source.get("delivery_count"),
                    ),
                )

        for source in result["value_sources"]:
            conn.execute(
                """
                INSERT INTO value_sources(
                    source_id, plot_id, species_id, object_key, field_name, field_label,
                    adopted_value_json, resolution_status, source_kind, site_id, source_site_id,
                    entry_id, logical_time, version_vector_json, version_vector_relation,
                    compared_state_version_vector_json, resolution_basis, trace_status,
                    review_reason, delivery_count, entry_id_generated
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source["source_id"],
                    source["plot_id"],
                    source["species_id"],
                    source["object_key"],
                    source["field_name"],
                    source.get("field_label"),
                    _json_text(source["adopted_value"]),
                    source.get("resolution_status"),
                    source.get("source_kind"),
                    source.get("site_id"),
                    source.get("source_site_id"),
                    source.get("entry_id"),
                    None if source.get("logical_time") is None else str(source.get("logical_time")),
                    _json_text(source.get("version_vector") or {}),
                    source.get("version_vector_relation"),
                    _json_text(source.get("compared_state_version_vector") or {}),
                    source.get("resolution_basis"),
                    source["trace_status"],
                    source.get("review_reason"),
                    source.get("delivery_count"),
                    1 if source.get("entry_id_generated") else 0,
                ),
            )

        for conflict in result["field_conflicts"]:
            conn.execute(
                """
                INSERT INTO field_conflicts(
                    conflict_id, plot_id, species_id, object_key, field_name, field_label,
                    conflict_type, conflict_relation, status, candidate_count,
                    candidates_json, participating_version_vectors_json, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conflict["conflict_id"],
                    conflict["plot_id"],
                    conflict["species_id"],
                    conflict["object_key"],
                    conflict["field_name"],
                    conflict.get("field_label"),
                    conflict["conflict_type"],
                    conflict.get("conflict_relation"),
                    conflict["status"],
                    int(conflict["candidate_count"]),
                    _json_text(conflict["candidates"]),
                    _json_text(conflict["participating_version_vectors"]),
                    conflict.get("reason"),
                ),
            )
            for candidate in conflict["candidates"]:
                conn.execute(
                    """
                    INSERT INTO conflict_candidates(
                        conflict_id, candidate_index, plot_id, species_id, field_name,
                        value_json, site_id, entry_id, logical_time, version_vector_json,
                        replay_relation, compared_state_version_vector_json, source_kind,
                        delivery_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        conflict["conflict_id"],
                        int(candidate["candidate_index"]),
                        conflict["plot_id"],
                        conflict["species_id"],
                        conflict["field_name"],
                        _json_text(candidate["value"]),
                        candidate.get("site_id"),
                        candidate.get("entry_id"),
                        None if candidate.get("logical_time") is None else str(candidate.get("logical_time")),
                        _json_text(candidate.get("version_vector") or {}),
                        candidate.get("replay_relation"),
                        _json_text(candidate.get("compared_state_version_vector") or {}),
                        candidate.get("source_kind"),
                        candidate.get("delivery_count"),
                    ),
                )

        for item in result["manual_confirmations"]:
            conn.execute(
                """
                INSERT INTO manual_confirmations(
                    confirmation_id, conflict_id, plot_id, species_id, object_key,
                    field_name, field_label, status, payload_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    item["confirmation_id"],
                    item["conflict_id"],
                    item["plot_id"],
                    item["species_id"],
                    item["object_key"],
                    item["field_name"],
                    item.get("field_label"),
                    item["status"],
                    _json_text(item),
                ),
            )

        for decision in result["replay_decisions"]:
            conn.execute(
                """
                INSERT INTO replay_decisions(
                    decision_id, decision_sequence, plot_id, species_id, object_key,
                    entry_id, site_id, logical_time, relation,
                    candidate_version_vector_json, current_version_vector_before_json,
                    merged_version_vector_after_json, field_updates_json, delivery_count
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision["decision_id"],
                    int(decision["decision_sequence"]),
                    decision["plot_id"],
                    decision["species_id"],
                    decision["object_key"],
                    decision["entry_id"],
                    decision["site_id"],
                    None if decision.get("logical_time") is None else str(decision.get("logical_time")),
                    decision["relation"],
                    _json_text(decision["candidate_version_vector"]),
                    _json_text(decision["current_version_vector_before"]),
                    _json_text(decision["merged_version_vector_after"]),
                    _json_text(decision["field_updates"]),
                    decision.get("delivery_count"),
                ),
            )

        for report in result["duplicate_deliveries"]:
            conn.execute(
                """
                INSERT INTO duplicate_deliveries(
                    duplicate_key_json, representative_entry_id, raw_delivery_count,
                    duplicate_entry_ids_json
                ) VALUES (?, ?, ?, ?)
                """,
                (
                    canonical_json(report["duplicate_key"]),
                    report["representative_entry_id"],
                    int(report["raw_delivery_count"]),
                    _json_text(report["duplicate_entry_ids"]),
                ),
            )

        if entries:
            for entry in entries:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO parsed_log_entries(
                        source_index, entry_id, site_id, plot_id, species_id, logical_time,
                        version_vector_json, changes_json, version_vector_source,
                        entry_id_generated, observed_at, delivery_count
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.source_index,
                        entry.entry_id,
                        entry.site_id,
                        entry.plot_id,
                        entry.species_id,
                        None if entry.logical_time is None else str(entry.logical_time),
                        _json_text(entry.version_vector),
                        _json_text(entry.changes),
                        entry.version_vector_source,
                        1 if entry.entry_id_generated else 0,
                        entry.observed_at,
                        entry.delivery_count,
                    ),
                )

        conn.commit()
    except sqlite3.Error as exc:
        conn.rollback()
        raise OutputWriteError(
            f"写入 SQLite 失败: {db_path}", details={"path": str(db_path), "error": str(exc)}
        ) from exc
    finally:
        conn.close()

    return db_path


def write_all_outputs(
    output_dir: str | Path,
    result: dict[str, Any],
    *,
    metadata: dict[str, Any] | None = None,
    entries: list[LogEntry] | None = None,
    db_filename: str = "canopy_reconciliation.db",
) -> dict[str, Path]:
    json_paths = write_json_outputs(output_dir, result)
    db_path = write_sqlite_database(
        output_dir,
        result,
        db_filename=db_filename,
        metadata=metadata,
        entries=entries,
    )
    json_paths["sqlite_database"] = db_path
    return json_paths
