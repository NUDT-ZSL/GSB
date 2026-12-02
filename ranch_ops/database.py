"""Deterministic SQLite snapshot builder."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .config import (
    ANALYSIS_PARAMETERS,
    DEFAULT_SEED,
    GENERATOR_VERSION,
    SCHEMA_VERSION,
)
from .util import json_array, sha256_file, stable_json


APPLICATION_ID = 0x52414E43  # "RANC"
USER_VERSION = 1000

SCHEMA_SQL = """
CREATE TABLE metadata (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE source_files (
    source_file TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    sha256 TEXT NOT NULL
);

CREATE TABLE barns (
    row_pk INTEGER PRIMARY KEY,
    barn_id TEXT,
    name TEXT,
    zone TEXT,
    source_locator TEXT NOT NULL,
    usable INTEGER NOT NULL,
    conflict_codes_json TEXT NOT NULL
);

CREATE TABLE devices (
    row_pk INTEGER PRIMARY KEY,
    device_id TEXT,
    device_type TEXT,
    barn_id TEXT,
    link_id TEXT,
    status TEXT,
    source_locator TEXT NOT NULL,
    usable INTEGER NOT NULL,
    conflict_codes_json TEXT NOT NULL
);

CREATE TABLE links (
    row_pk INTEGER PRIMARY KEY,
    link_id TEXT,
    barn_id TEXT,
    upstream_device_id TEXT,
    downstream_device_id TEXT,
    capacity_mbps REAL,
    source_locator TEXT NOT NULL,
    usable INTEGER NOT NULL,
    conflict_codes_json TEXT NOT NULL
);

CREATE TABLE individuals (
    row_pk INTEGER PRIMARY KEY,
    individual_id TEXT,
    barn_id TEXT,
    reader_device_id TEXT,
    feeder_device_id TEXT,
    link_id TEXT,
    feed_batch_id TEXT,
    source_locator TEXT NOT NULL,
    usable INTEGER NOT NULL,
    conflict_codes_json TEXT NOT NULL
);

CREATE TABLE feed_batches (
    row_pk INTEGER PRIMARY KEY,
    batch_id TEXT,
    barn_id TEXT,
    scheduled_start INTEGER,
    individual_ids_json TEXT NOT NULL,
    source_locator TEXT NOT NULL,
    usable INTEGER NOT NULL,
    conflict_codes_json TEXT NOT NULL
);

CREATE TABLE validation_issues (
    issue_id TEXT PRIMARY KEY,
    severity TEXT NOT NULL,
    error_code TEXT NOT NULL,
    source_file TEXT NOT NULL,
    source_locator TEXT NOT NULL,
    source_line INTEGER,
    record_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    field TEXT NOT NULL,
    detail TEXT NOT NULL,
    related_record TEXT NOT NULL,
    handled INTEGER NOT NULL
);

CREATE TABLE identity_records (
    record_pk INTEGER PRIMARY KEY,
    record_id TEXT,
    individual_id TEXT,
    barn_id TEXT,
    recognized_at INTEGER,
    reader_device_id TEXT,
    feed_batch_id TEXT,
    confidence REAL,
    source TEXT,
    source_line INTEGER NOT NULL,
    processable INTEGER NOT NULL,
    issue_codes_json TEXT NOT NULL
);

CREATE TABLE feeding_events (
    record_pk INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL,
    source_event_id TEXT NOT NULL,
    record_seq INTEGER,
    individual_id TEXT,
    barn_id TEXT,
    feed_batch_id TEXT,
    planned_at INTEGER,
    started_at INTEGER,
    ended_at INTEGER,
    reader_device_id TEXT,
    feeder_device_id TEXT,
    link_id TEXT,
    event_status TEXT,
    source_line INTEGER NOT NULL,
    processable INTEGER NOT NULL,
    processing_status TEXT NOT NULL,
    issue_codes_json TEXT NOT NULL
);

CREATE TABLE probe_samples (
    record_pk INTEGER PRIMARY KEY,
    sample_id TEXT,
    link_id TEXT,
    logical_time INTEGER,
    rtt_ms REAL,
    packet_loss_pct REAL,
    bandwidth_mbps REAL,
    success INTEGER,
    source_line INTEGER NOT NULL,
    valid INTEGER NOT NULL,
    issue_codes_json TEXT NOT NULL
);

CREATE TABLE device_heartbeats (
    record_pk INTEGER PRIMARY KEY,
    heartbeat_id TEXT,
    device_id TEXT,
    logical_time INTEGER,
    status TEXT,
    source_line INTEGER NOT NULL,
    valid INTEGER NOT NULL,
    issue_codes_json TEXT NOT NULL
);

CREATE TABLE event_chains (
    chain_id TEXT PRIMARY KEY,
    individual_id TEXT NOT NULL,
    barn_id TEXT NOT NULL,
    event_count INTEGER NOT NULL,
    first_tick INTEGER NOT NULL,
    last_tick INTEGER NOT NULL,
    event_ids_json TEXT NOT NULL
);

CREATE TABLE event_chain_events (
    chain_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    started_at INTEGER NOT NULL,
    PRIMARY KEY (chain_id, event_id)
);

CREATE TABLE event_measurements (
    event_id TEXT PRIMARY KEY,
    measurement_status TEXT NOT NULL,
    window_start INTEGER,
    window_end INTEGER,
    sample_count INTEGER NOT NULL,
    successful_samples INTEGER NOT NULL,
    failed_samples INTEGER NOT NULL,
    sample_ids_json TEXT NOT NULL,
    loss_pct REAL,
    latency_p95_ms REAL,
    bandwidth_p05_mbps REAL,
    identity_record_id TEXT,
    identity_delay_ms INTEGER,
    end_to_end_latency_ms REAL,
    link_state TEXT NOT NULL,
    state_window_start INTEGER,
    state_window_end INTEGER,
    state_sample_count INTEGER NOT NULL,
    state_trigger_sample_id TEXT,
    state_trigger_reason TEXT,
    identity_complete INTEGER NOT NULL,
    event_issue_codes_json TEXT NOT NULL
);

CREATE TABLE link_states (
    link_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    sample_count INTEGER NOT NULL,
    bucket_sample_count INTEGER NOT NULL,
    successful_samples INTEGER NOT NULL,
    failed_samples INTEGER NOT NULL,
    sample_ids_json TEXT NOT NULL,
    current_sample_ids_json TEXT NOT NULL,
    loss_pct REAL,
    latency_p95_ms REAL,
    bandwidth_p05_mbps REAL,
    consecutive_failures INTEGER NOT NULL,
    state TEXT NOT NULL,
    trigger_sample_id TEXT NOT NULL,
    trigger_samples_json TEXT NOT NULL,
    trigger_reason TEXT NOT NULL,
    PRIMARY KEY (link_id, logical_time)
);

CREATE TABLE link_transitions (
    transition_id TEXT PRIMARY KEY,
    link_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    from_state TEXT NOT NULL,
    to_state TEXT NOT NULL,
    trigger_sample_id TEXT NOT NULL,
    trigger_samples_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    sample_count INTEGER NOT NULL,
    loss_pct REAL,
    latency_p95_ms REAL,
    bandwidth_p05_mbps REAL,
    consecutive_failures INTEGER NOT NULL
);

CREATE TABLE event_attributions (
    event_id TEXT PRIMARY KEY,
    is_abnormal INTEGER NOT NULL,
    fault_type TEXT NOT NULL,
    fault_label TEXT NOT NULL,
    confidence REAL NOT NULL,
    network_score REAL NOT NULL,
    device_score REAL NOT NULL,
    data_score REAL NOT NULL,
    primary_cause TEXT NOT NULL,
    basis TEXT NOT NULL,
    reader_heartbeat_gap_ticks INTEGER,
    feeder_heartbeat_gap_ticks INTEGER,
    missing_heartbeat_devices_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL
);

CREATE TABLE event_affected_entities (
    event_id TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    barn_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    primary_flag INTEGER NOT NULL,
    PRIMARY KEY (event_id, entity_type, entity_id)
);

CREATE TABLE recovery_recommendations (
    recommendation_id TEXT PRIMARY KEY,
    rank INTEGER NOT NULL UNIQUE,
    event_id TEXT NOT NULL UNIQUE,
    priority_score INTEGER NOT NULL,
    urgency INTEGER NOT NULL,
    action_code TEXT NOT NULL,
    action TEXT NOT NULL,
    rationale TEXT NOT NULL,
    affected_barn_count INTEGER NOT NULL,
    affected_individual_count INTEGER NOT NULL,
    affected_batch_count INTEGER NOT NULL
);

CREATE TABLE summary_metrics (
    metric TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE INDEX idx_feeding_events_event_id
    ON feeding_events(event_id);
CREATE INDEX idx_feeding_events_source_event_id
    ON feeding_events(source_event_id);
CREATE INDEX idx_feeding_events_barn
    ON feeding_events(barn_id, started_at);
CREATE INDEX idx_identity_individual
    ON identity_records(individual_id, recognized_at);
CREATE INDEX idx_probe_link_time
    ON probe_samples(link_id, logical_time, sample_id);
CREATE INDEX idx_heartbeat_device_time
    ON device_heartbeats(device_id, logical_time);
CREATE INDEX idx_issues_code
    ON validation_issues(error_code);
CREATE INDEX idx_attribution_fault
    ON event_attributions(fault_type, is_abnormal);
CREATE INDEX idx_impact_barn
    ON event_affected_entities(barn_id, event_id);
CREATE INDEX idx_impact_entity
    ON event_affected_entities(entity_type, entity_id);
CREATE INDEX idx_recovery_rank
    ON recovery_recommendations(rank);
CREATE INDEX idx_barns_id ON barns(barn_id);
CREATE INDEX idx_devices_id ON devices(device_id);
CREATE INDEX idx_links_id ON links(link_id);
CREATE INDEX idx_individuals_id ON individuals(individual_id);
CREATE INDEX idx_feed_batches_id ON feed_batches(batch_id);

CREATE VIEW v_event_report AS
SELECT
    e.event_id,
    e.source_event_id,
    e.individual_id,
    e.barn_id,
    e.feed_batch_id,
    e.started_at,
    e.processing_status,
    m.window_start,
    m.window_end,
    m.sample_count,
    m.loss_pct,
    m.latency_p95_ms,
    m.bandwidth_p05_mbps,
    m.end_to_end_latency_ms,
    m.link_state,
    m.state_window_start,
    m.state_window_end,
    m.state_sample_count,
    a.is_abnormal,
    a.fault_type,
    a.fault_label,
    a.confidence,
    a.primary_cause,
    e.source_line
FROM feeding_events AS e
LEFT JOIN event_measurements AS m ON m.event_id = e.event_id
LEFT JOIN event_attributions AS a ON a.event_id = e.event_id;

CREATE VIEW v_barn_backtrace AS
SELECT DISTINCT
    i.barn_id,
    i.event_id,
    e.individual_id,
    e.feed_batch_id,
    e.started_at,
    a.fault_type,
    a.confidence,
    i.entity_type,
    i.entity_id,
    i.reason
FROM event_affected_entities AS i
JOIN feeding_events AS e ON e.event_id = i.event_id
JOIN event_attributions AS a ON a.event_id = i.event_id
WHERE i.entity_type = 'barn';

CREATE VIEW v_barn_affected_individuals AS
SELECT DISTINCT
    i.barn_id,
    i.event_id,
    i.entity_id AS individual_id,
    e.feed_batch_id,
    a.fault_type
FROM event_affected_entities AS i
JOIN feeding_events AS e ON e.event_id = i.event_id
JOIN event_attributions AS a ON a.event_id = i.event_id
WHERE i.entity_type = 'individual';

CREATE VIEW v_event_affected_barns AS
SELECT event_id, entity_id AS barn_id, reason, primary_flag
FROM event_affected_entities
WHERE entity_type = 'barn';

CREATE VIEW v_event_affected_individuals AS
SELECT event_id, entity_id AS individual_id, barn_id, reason, primary_flag
FROM event_affected_entities
WHERE entity_type = 'individual';

CREATE VIEW v_event_affected_batches AS
SELECT event_id, entity_id AS batch_id, barn_id, reason, primary_flag
FROM event_affected_entities
WHERE entity_type = 'feed_batch';

CREATE VIEW v_recovery_queue AS
SELECT
    r.rank,
    r.recommendation_id,
    r.event_id,
    e.barn_id,
    e.started_at,
    r.urgency,
    r.priority_score,
    r.action_code,
    r.action,
    r.affected_barn_count,
    r.affected_individual_count,
    r.affected_batch_count
FROM recovery_recommendations AS r
LEFT JOIN feeding_events AS e ON e.event_id = r.event_id
ORDER BY r.rank;

CREATE VIEW v_topology_conflicts AS
SELECT
    issue_id,
    severity,
    error_code,
    source_file,
    source_locator,
    record_id,
    entity_type,
    field,
    detail,
    related_record
FROM validation_issues
WHERE source_locator LIKE '$.%'
ORDER BY issue_id;
"""


def _insert_rows(
    connection: sqlite3.Connection,
    table: str,
    columns: tuple[str, ...],
    rows: Iterable[tuple[Any, ...]],
) -> int:
    placeholders = ",".join("?" for _ in columns)
    sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
    values = list(rows)
    connection.executemany(sql, values)
    return len(values)


def _file_sha(path: Path) -> str:
    return sha256_file(path) if path.exists() else ""


def build_snapshot(
    result: dict[str, Any],
    output_path: str | Path,
    *,
    topology_path: str | Path,
    samples_dir: str | Path,
    seed: int = DEFAULT_SEED,
) -> str:
    """Write a snapshot atomically and return its SHA-256 digest."""
    output_path = Path(output_path)
    topology_path = Path(topology_path)
    samples_dir = Path(samples_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = output_path.with_name(f".{output_path.name}.tmp")
    for suffix in ("", "-journal", "-wal", "-shm"):
        try:
            Path(str(temporary) + suffix).unlink()
        except FileNotFoundError:
            pass

    connection = sqlite3.connect(str(temporary))
    try:
        connection.execute("PRAGMA page_size=4096")
        connection.execute("PRAGMA journal_mode=DELETE")
        connection.execute("PRAGMA synchronous=OFF")
        connection.execute("PRAGMA auto_vacuum=NONE")
        connection.execute("PRAGMA encoding='UTF-8'")
        connection.execute(f"PRAGMA application_id={APPLICATION_ID}")
        connection.execute(f"PRAGMA user_version={USER_VERSION}")
        connection.executescript(SCHEMA_SQL)
        connection.execute("BEGIN IMMEDIATE")

        metadata_map = dict(ANALYSIS_PARAMETERS)
        metadata_map.update(
            {
                "seed": str(seed),
                "generator_version": GENERATOR_VERSION,
                "schema_version": SCHEMA_VERSION,
                "result_summary_json": stable_json(result["summary"]),
            }
        )
        _insert_rows(
            connection,
            "metadata",
            ("key", "value"),
            sorted(metadata_map.items()),
        )

        source_rows = [
            (
                topology_path.name,
                "topology",
                1 if topology_path.exists() else 0,
                _file_sha(topology_path),
            )
        ]
        for name in (
            "identity_records",
            "feeding_events",
            "probe_samples",
            "device_heartbeats",
        ):
            path = samples_dir / f"{name}.jsonl"
            count = 0
            if path.exists():
                with open(path, "rb") as handle:
                    count = sum(1 for _ in handle)
            source_rows.append((path.name, name, count, _file_sha(path)))
        _insert_rows(
            connection,
            "source_files",
            ("source_file", "role", "record_count", "sha256"),
            sorted(source_rows),
        )

        registry_tables = (
            ("barns", "barns"),
            ("devices", "devices"),
            ("links", "links"),
            ("individuals", "individuals"),
            ("feed_batches", "feed_batches"),
        )
        for key, table in registry_tables:
            rows = result["topology"]["registries"][key]
            if key == "barns":
                columns = (
                    "row_pk",
                    "barn_id",
                    "name",
                    "zone",
                    "source_locator",
                    "usable",
                    "conflict_codes_json",
                )
                values = [
                    (
                        row_pk,
                        row.get("barn_id"),
                        row.get("name"),
                        row.get("zone"),
                        row["_source_locator"],
                        int(row["_usable"]),
                        json_array(row["_issue_codes"]),
                    )
                    for row_pk, row in enumerate(rows, start=1)
                ]
            elif key == "devices":
                columns = (
                    "row_pk",
                    "device_id",
                    "device_type",
                    "barn_id",
                    "link_id",
                    "status",
                    "source_locator",
                    "usable",
                    "conflict_codes_json",
                )
                values = [
                    (
                        row_pk,
                        row.get("device_id"),
                        row.get("device_type"),
                        row.get("barn_id"),
                        row.get("link_id"),
                        row.get("status"),
                        row["_source_locator"],
                        int(row["_usable"]),
                        json_array(row["_issue_codes"]),
                    )
                    for row_pk, row in enumerate(rows, start=1)
                ]
            elif key == "links":
                columns = (
                    "row_pk",
                    "link_id",
                    "barn_id",
                    "upstream_device_id",
                    "downstream_device_id",
                    "capacity_mbps",
                    "source_locator",
                    "usable",
                    "conflict_codes_json",
                )
                values = [
                    (
                        row_pk,
                        row.get("link_id"),
                        row.get("barn_id"),
                        row.get("upstream_device_id"),
                        row.get("downstream_device_id"),
                        row.get("capacity_mbps"),
                        row["_source_locator"],
                        int(row["_usable"]),
                        json_array(row["_issue_codes"]),
                    )
                    for row_pk, row in enumerate(rows, start=1)
                ]
            elif key == "individuals":
                columns = (
                    "row_pk",
                    "individual_id",
                    "barn_id",
                    "reader_device_id",
                    "feeder_device_id",
                    "link_id",
                    "feed_batch_id",
                    "source_locator",
                    "usable",
                    "conflict_codes_json",
                )
                values = [
                    (
                        row_pk,
                        row.get("individual_id"),
                        row.get("barn_id"),
                        row.get("reader_device_id"),
                        row.get("feeder_device_id"),
                        row.get("link_id"),
                        row.get("feed_batch_id"),
                        row["_source_locator"],
                        int(row["_usable"]),
                        json_array(row["_issue_codes"]),
                    )
                    for row_pk, row in enumerate(rows, start=1)
                ]
            else:
                columns = (
                    "row_pk",
                    "batch_id",
                    "barn_id",
                    "scheduled_start",
                    "individual_ids_json",
                    "source_locator",
                    "usable",
                    "conflict_codes_json",
                )
                values = [
                    (
                        row_pk,
                        row.get("batch_id"),
                        row.get("barn_id"),
                        row.get("scheduled_start"),
                        json_array(row.get("individual_ids") or []),
                        row["_source_locator"],
                        int(row["_usable"]),
                        json_array(row["_issue_codes"]),
                    )
                    for row_pk, row in enumerate(rows, start=1)
                ]
            _insert_rows(connection, table, columns, values)

        _insert_rows(
            connection,
            "validation_issues",
            (
                "issue_id",
                "severity",
                "error_code",
                "source_file",
                "source_locator",
                "source_line",
                "record_id",
                "entity_type",
                "field",
                "detail",
                "related_record",
                "handled",
            ),
            [
                (
                    row["issue_id"],
                    row["severity"],
                    row["error_code"],
                    row["source_file"],
                    row["source_locator"],
                    row["source_line"],
                    row["record_id"],
                    row["entity_type"],
                    row["field"],
                    row["detail"],
                    row["related_record"],
                    row["handled"],
                )
                for row in result["issues"]
            ],
        )

        _insert_rows(
            connection,
            "identity_records",
            (
                "record_pk",
                "record_id",
                "individual_id",
                "barn_id",
                "recognized_at",
                "reader_device_id",
                "feed_batch_id",
                "confidence",
                "source",
                "source_line",
                "processable",
                "issue_codes_json",
            ),
            [
                (
                    index,
                    row.get("record_id"),
                    row.get("individual_id"),
                    row.get("barn_id"),
                    row.get("recognized_at"),
                    row.get("reader_device_id"),
                    row.get("feed_batch_id"),
                    row.get("confidence"),
                    row.get("source"),
                    row["_source_line"],
                    int(row["_processable"]),
                    json_array(row["_issue_codes"]),
                )
                for index, row in enumerate(result["identities"], start=1)
            ],
        )

        _insert_rows(
            connection,
            "feeding_events",
            (
                "record_pk",
                "event_id",
                "source_event_id",
                "record_seq",
                "individual_id",
                "barn_id",
                "feed_batch_id",
                "planned_at",
                "started_at",
                "ended_at",
                "reader_device_id",
                "feeder_device_id",
                "link_id",
                "event_status",
                "source_line",
                "processable",
                "processing_status",
                "issue_codes_json",
            ),
            [
                (
                    index,
                    row["event_id"],
                    row.get("source_event_id", row["event_id"]),
                    row.get("record_seq"),
                    row.get("individual_id"),
                    row.get("barn_id"),
                    row.get("feed_batch_id"),
                    row.get("planned_at"),
                    row.get("started_at"),
                    row.get("ended_at"),
                    row.get("reader_device_id"),
                    row.get("feeder_device_id"),
                    row.get("link_id"),
                    row.get("event_status"),
                    row["_source_line"],
                    int(row["_processable"]),
                    row["_processing_status"],
                    json_array(row["_issue_codes"]),
                )
                for index, row in enumerate(result["events"], start=1)
            ],
        )

        _insert_rows(
            connection,
            "probe_samples",
            (
                "record_pk",
                "sample_id",
                "link_id",
                "logical_time",
                "rtt_ms",
                "packet_loss_pct",
                "bandwidth_mbps",
                "success",
                "source_line",
                "valid",
                "issue_codes_json",
            ),
            [
                (
                    index,
                    row["sample_id"],
                    row.get("link_id"),
                    row.get("logical_time"),
                    row.get("rtt_ms"),
                    row.get("packet_loss_pct"),
                    row.get("bandwidth_mbps"),
                    row.get("success"),
                    row["_source_line"],
                    int(row["_valid"]),
                    json_array(row["_issue_codes"]),
                )
                for index, row in enumerate(result["probes"], start=1)
            ],
        )

        _insert_rows(
            connection,
            "device_heartbeats",
            (
                "record_pk",
                "heartbeat_id",
                "device_id",
                "logical_time",
                "status",
                "source_line",
                "valid",
                "issue_codes_json",
            ),
            [
                (
                    index,
                    row["heartbeat_id"],
                    row.get("device_id"),
                    row.get("logical_time"),
                    row.get("status"),
                    row["_source_line"],
                    int(row["_valid"]),
                    json_array(row["_issue_codes"]),
                )
                for index, row in enumerate(result["heartbeats"], start=1)
            ],
        )

        _insert_rows(
            connection,
            "event_chains",
            (
                "chain_id",
                "individual_id",
                "barn_id",
                "event_count",
                "first_tick",
                "last_tick",
                "event_ids_json",
            ),
            [
                (
                    row["chain_id"],
                    row["individual_id"],
                    row["barn_id"],
                    row["event_count"],
                    row["first_tick"],
                    row["last_tick"],
                    row["event_ids_json"],
                )
                for row in result["event_chains"]
            ],
        )
        _insert_rows(
            connection,
            "event_chain_events",
            ("chain_id", "event_id", "ordinal", "started_at"),
            [
                (
                    row["chain_id"],
                    row["event_id"],
                    row["ordinal"],
                    row["started_at"],
                )
                for row in result["event_chain_members"]
            ],
        )

        _insert_rows(
            connection,
            "link_states",
            (
                "link_id",
                "logical_time",
                "window_start",
                "window_end",
                "sample_count",
                "bucket_sample_count",
                "successful_samples",
                "failed_samples",
                "sample_ids_json",
                "current_sample_ids_json",
                "loss_pct",
                "latency_p95_ms",
                "bandwidth_p05_mbps",
                "consecutive_failures",
                "state",
                "trigger_sample_id",
                "trigger_samples_json",
                "trigger_reason",
            ),
            [
                (
                    row["link_id"],
                    row["logical_time"],
                    row["window_start"],
                    row["window_end"],
                    row["sample_count"],
                    row["bucket_sample_count"],
                    row["successful_samples"],
                    row["failed_samples"],
                    row["sample_ids_json"],
                    row["current_sample_ids_json"],
                    row["loss_pct"],
                    row["latency_p95_ms"],
                    row["bandwidth_p05_mbps"],
                    row["consecutive_failures"],
                    row["state"],
                    row["trigger_sample_id"],
                    row["trigger_samples_json"],
                    row["trigger_reason"],
                )
                for row in result["link_states"]
            ],
        )
        _insert_rows(
            connection,
            "link_transitions",
            (
                "transition_id",
                "link_id",
                "logical_time",
                "from_state",
                "to_state",
                "trigger_sample_id",
                "trigger_samples_json",
                "reason",
                "window_start",
                "window_end",
                "sample_count",
                "loss_pct",
                "latency_p95_ms",
                "bandwidth_p05_mbps",
                "consecutive_failures",
            ),
            [
                (
                    row["transition_id"],
                    row["link_id"],
                    row["logical_time"],
                    row["from_state"],
                    row["to_state"],
                    row["trigger_sample_id"],
                    row["trigger_samples_json"],
                    row["reason"],
                    row["window_start"],
                    row["window_end"],
                    row["sample_count"],
                    row["loss_pct"],
                    row["latency_p95_ms"],
                    row["bandwidth_p05_mbps"],
                    row["consecutive_failures"],
                )
                for row in result["link_transitions"]
            ],
        )

        _insert_rows(
            connection,
            "event_measurements",
            (
                "event_id",
                "measurement_status",
                "window_start",
                "window_end",
                "sample_count",
                "successful_samples",
                "failed_samples",
                "sample_ids_json",
                "loss_pct",
                "latency_p95_ms",
                "bandwidth_p05_mbps",
                "identity_record_id",
                "identity_delay_ms",
                "end_to_end_latency_ms",
                "link_state",
                "state_window_start",
                "state_window_end",
                "state_sample_count",
                "state_trigger_sample_id",
                "state_trigger_reason",
                "identity_complete",
                "event_issue_codes_json",
            ),
            [
                (
                    row["event_id"],
                    row["measurement_status"],
                    row["window_start"],
                    row["window_end"],
                    row["sample_count"],
                    row["successful_samples"],
                    row["failed_samples"],
                    row["sample_ids_json"],
                    row["loss_pct"],
                    row["latency_p95_ms"],
                    row["bandwidth_p05_mbps"],
                    row["identity_record_id"],
                    row["identity_delay_ms"],
                    row["end_to_end_latency_ms"],
                    row["link_state"],
                    row["state_window_start"],
                    row["state_window_end"],
                    row["state_sample_count"],
                    row["state_trigger_sample_id"],
                    row["state_trigger_reason"],
                    row["identity_complete"],
                    row["event_issue_codes_json"],
                )
                for row in result["event_measurements"]
            ],
        )

        _insert_rows(
            connection,
            "event_attributions",
            (
                "event_id",
                "is_abnormal",
                "fault_type",
                "fault_label",
                "confidence",
                "network_score",
                "device_score",
                "data_score",
                "primary_cause",
                "basis",
                "reader_heartbeat_gap_ticks",
                "feeder_heartbeat_gap_ticks",
                "missing_heartbeat_devices_json",
                "evidence_json",
            ),
            [
                (
                    row["event_id"],
                    row["is_abnormal"],
                    row["fault_type"],
                    row["fault_label"],
                    row["confidence"],
                    row["network_score"],
                    row["device_score"],
                    row["data_score"],
                    row["primary_cause"],
                    row["basis"],
                    row["_reader_gap"],
                    row["_feeder_gap"],
                    json_array(row["_missing_devices"]),
                    row["evidence_json"],
                )
                for row in result["event_attributions"]
            ],
        )

        _insert_rows(
            connection,
            "event_affected_entities",
            (
                "event_id",
                "entity_type",
                "entity_id",
                "barn_id",
                "reason",
                "primary_flag",
            ),
            [
                (
                    row["event_id"],
                    row["entity_type"],
                    row["entity_id"],
                    row["barn_id"],
                    row["reason"],
                    row["primary_flag"],
                )
                for row in result["event_impacts"]
            ],
        )

        _insert_rows(
            connection,
            "recovery_recommendations",
            (
                "recommendation_id",
                "rank",
                "event_id",
                "priority_score",
                "urgency",
                "action_code",
                "action",
                "rationale",
                "affected_barn_count",
                "affected_individual_count",
                "affected_batch_count",
            ),
            [
                (
                    row["recommendation_id"],
                    row["rank"],
                    row["event_id"],
                    row["priority_score"],
                    row["urgency"],
                    row["action_code"],
                    row["action"],
                    row["rationale"],
                    row["affected_barn_count"],
                    row["affected_individual_count"],
                    row["affected_batch_count"],
                )
                for row in result["recommendations"]
            ],
        )

        _insert_rows(
            connection,
            "summary_metrics",
            ("metric", "value"),
            sorted(
                (key, stable_json(value) if not isinstance(value, str) else value)
                for key, value in result["summary"].items()
            ),
        )
        connection.commit()
    except BaseException:
        connection.rollback()
        connection.close()
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass
        raise
    else:
        connection.close()

    os.replace(temporary, output_path)
    for suffix in ("-journal", "-wal", "-shm"):
        try:
            Path(str(output_path) + suffix).unlink()
        except FileNotFoundError:
            pass
    return sha256_file(output_path)


def snapshot_counts(path: str | Path) -> dict[str, int]:
    connection = sqlite3.connect(str(path))
    try:
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master "
                "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
            )
        ]
        return {
            table: connection.execute(
                f'SELECT COUNT(*) FROM "{table}"'
            ).fetchone()[0]
            for table in tables
        }
    finally:
        connection.close()
