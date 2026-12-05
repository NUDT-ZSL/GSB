from __future__ import annotations

import json
import sqlite3
import hashlib
from pathlib import Path
from typing import Any

from .io_utils import sha256_file


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE input_file (
        file_name TEXT PRIMARY KEY,
        path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        bytes INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE sample (
        barcode TEXT PRIMARY KEY,
        barcode_key INTEGER NOT NULL,
        batch_id TEXT,
        drill_site TEXT,
        core_depth_m REAL,
        sample_type TEXT,
        scenario_hint TEXT,
        low_byte INTEGER
    )
    """,
    """
    CREATE TABLE container_location (
        barcode TEXT PRIMARY KEY,
        container_id TEXT,
        rack TEXT,
        shelf TEXT,
        box TEXT,
        slot TEXT,
        container_location TEXT
    )
    """,
    """
    CREATE TABLE sequence_operation (
        arrival_seq INTEGER PRIMARY KEY,
        batch_id TEXT,
        op TEXT,
        query_id TEXT,
        barcode TEXT,
        container_location TEXT,
        phase TEXT,
        event_hint TEXT,
        record_role TEXT,
        raw_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE conflict (
        conflict_id TEXT PRIMARY KEY,
        conflict_type TEXT,
        batch_id TEXT,
        barcode TEXT,
        location TEXT,
        occurrence_count INTEGER,
        arrival_seqs_json TEXT,
        reported_locations_json TEXT,
        participant_barcodes_json TEXT,
        winner_barcode TEXT,
        winner_seq INTEGER,
        winner_location TEXT,
        final_winner_barcode TEXT,
        final_winner_seq INTEGER,
        final_winner_location TEXT,
        loser_seqs_json TEXT,
        loser_barcodes_json TEXT,
        resolution TEXT,
        detail TEXT
    )
    """,
    """
    CREATE TABLE resolved_record (
        barcode TEXT PRIMARY KEY,
        barcode_key INTEGER NOT NULL,
        container_location TEXT,
        batch_id TEXT,
        first_arrival_seq INTEGER,
        event_hint TEXT
    )
    """,
    """
    CREATE TABLE bucket (
        bucket_id TEXT PRIMARY KEY,
        local_depth INTEGER NOT NULL,
        prefix INTEGER NOT NULL,
        prefix_bits TEXT,
        record_count INTEGER NOT NULL,
        capacity INTEGER NOT NULL,
        utilization REAL NOT NULL,
        split_count INTEGER NOT NULL,
        created_event_id TEXT,
        last_split_event_id TEXT
    )
    """,
    """
    CREATE TABLE directory_slot (
        directory_depth INTEGER NOT NULL,
        slot_index INTEGER NOT NULL,
        slot_binary TEXT,
        bucket_id TEXT NOT NULL,
        bucket_local_depth INTEGER,
        bucket_prefix INTEGER,
        PRIMARY KEY (directory_depth, slot_index)
    )
    """,
    """
    CREATE TABLE bucket_record (
        bucket_id TEXT NOT NULL,
        barcode TEXT NOT NULL,
        barcode_key INTEGER NOT NULL,
        container_location TEXT,
        batch_id TEXT,
        arrival_seq INTEGER,
        event_hint TEXT,
        PRIMARY KEY (bucket_id, barcode)
    )
    """,
    """
    CREATE TABLE directory_doubling (
        directory_event_id TEXT PRIMARY KEY,
        trigger_split_id TEXT,
        trigger_barcode TEXT,
        trigger_arrival_seq INTEGER,
        batch_id TEXT,
        old_directory_depth INTEGER,
        new_directory_depth INTEGER,
        old_directory_json TEXT,
        new_directory_json TEXT
    )
    """,
    """
    CREATE TABLE bucket_slot_mapping (
        mapping_id TEXT PRIMARY KEY,
        directory_event_id TEXT NOT NULL,
        bucket_id TEXT NOT NULL,
        local_depth INTEGER,
        prefix INTEGER,
        old_directory_depth INTEGER,
        new_directory_depth INTEGER,
        old_slots_json TEXT,
        new_slots_json TEXT
    )
    """,
    """
    CREATE TABLE split_event (
        split_event_id TEXT PRIMARY KEY,
        occurrence_order INTEGER,
        directory_event_id TEXT,
        trigger_barcode TEXT,
        trigger_barcode_key INTEGER,
        trigger_container_location TEXT,
        trigger_arrival_seq INTEGER,
        batch_id TEXT,
        event_hint TEXT,
        source_bucket_id TEXT,
        retained_bucket_id TEXT,
        migrated_bucket_id TEXT,
        old_local_depth INTEGER,
        new_local_depth INTEGER,
        split_bit_index INTEGER,
        old_prefix INTEGER,
        retained_prefix INTEGER,
        migrated_prefix INTEGER,
        pre_split_record_count INTEGER,
        capacity INTEGER
    )
    """,
    """
    CREATE TABLE split_record (
        split_event_id TEXT NOT NULL,
        role TEXT NOT NULL,
        sort_order INTEGER NOT NULL,
        barcode TEXT NOT NULL,
        barcode_key INTEGER,
        container_location TEXT,
        batch_id TEXT,
        arrival_seq INTEGER,
        PRIMARY KEY (split_event_id, role, barcode)
    )
    """,
    """
    CREATE TABLE split_pointer_change (
        split_event_id TEXT NOT NULL,
        slot_index INTEGER NOT NULL,
        old_bucket_id TEXT,
        new_bucket_id TEXT,
        split_bit_value INTEGER,
        PRIMARY KEY (split_event_id, slot_index)
    )
    """,
    """
    CREATE TABLE query_visibility (
        visibility_id TEXT PRIMARY KEY,
        record_kind TEXT,
        query_id TEXT,
        arrival_seq INTEGER,
        batch_id TEXT,
        barcode TEXT,
        barcode_key INTEGER,
        phase TEXT,
        audit_stage TEXT,
        related_split_event_id TEXT,
        related_directory_event_id TEXT,
        old_directory_depth INTEGER,
        old_slot_index INTEGER,
        old_located_bucket_id TEXT,
        old_found INTEGER,
        old_bucket_id TEXT,
        old_container_location TEXT,
        old_verdict TEXT,
        new_directory_depth INTEGER,
        new_slot_index INTEGER,
        new_located_bucket_id TEXT,
        new_found INTEGER,
        new_bucket_id TEXT,
        new_container_location TEXT,
        new_verdict TEXT,
        branch_visibility TEXT,
        bucket_transition TEXT,
        expected_container_location TEXT,
        current_bucket_id TEXT,
        current_container_location TEXT,
        current_verdict TEXT,
        raw_reported_location TEXT,
        raw_verdict TEXT,
        note TEXT
    )
    """,
    """
    CREATE TABLE final_reconciliation (
        barcode TEXT PRIMARY KEY,
        barcode_key INTEGER,
        batch_id TEXT,
        expected_container_location TEXT,
        final_bucket_id TEXT,
        final_local_depth INTEGER,
        final_slot_index INTEGER,
        index_container_location TEXT,
        status TEXT,
        last_split_event_id TEXT,
        affected_split_event_ids TEXT,
        attribution_event_id TEXT
    )
    """,
    """
    CREATE TABLE discrepancy (
        discrepancy_id TEXT PRIMARY KEY,
        discrepancy_type TEXT,
        scope TEXT,
        barcode TEXT,
        query_id TEXT,
        arrival_seq INTEGER,
        batch_id TEXT,
        expected_container_location TEXT,
        observed_container_location TEXT,
        event_id TEXT,
        directory_event_id TEXT,
        old_bucket_id TEXT,
        new_bucket_id TEXT,
        root_cause TEXT,
        attribution TEXT,
        evidence_visibility_id TEXT,
        payload_json TEXT
    )
    """,
    """
    CREATE TABLE barcode_history (
        history_id TEXT PRIMARY KEY,
        barcode TEXT NOT NULL,
        stage_order INTEGER NOT NULL,
        stage_type TEXT NOT NULL,
        event_id TEXT,
        directory_event_id TEXT,
        bucket_id TEXT,
        local_depth INTEGER,
        container_location TEXT,
        arrival_seq INTEGER,
        detail TEXT
    )
    """,
    """
    CREATE TABLE stability_summary (
        key TEXT PRIMARY KEY,
        value_json TEXT NOT NULL
    )
    """,
    "CREATE INDEX idx_query_visibility_barcode ON query_visibility(barcode)",
    "CREATE INDEX idx_query_visibility_event ON query_visibility(related_split_event_id)",
    "CREATE INDEX idx_discrepancy_barcode ON discrepancy(barcode)",
    "CREATE INDEX idx_discrepancy_event ON discrepancy(event_id)",
    "CREATE INDEX idx_barcode_history_barcode ON barcode_history(barcode, stage_order)",
    "CREATE INDEX idx_bucket_record_barcode ON bucket_record(barcode)",
    """
    CREATE VIEW bucket_slot_summary AS
    SELECT
        b.bucket_id,
        b.local_depth,
        b.prefix,
        b.prefix_bits,
        b.record_count,
        b.capacity,
        COUNT(ds.slot_index) AS slot_count,
        GROUP_CONCAT(ds.slot_index) AS slot_indices
    FROM bucket AS b
    LEFT JOIN directory_slot AS ds
        ON ds.bucket_id = b.bucket_id
       AND ds.directory_depth = (SELECT MAX(directory_depth) FROM directory_slot)
    GROUP BY b.bucket_id
    """,
]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_sqlite(
    report: dict[str, Any],
    db_path: Path | str,
    dataset: dict[str, Any] | None = None,
    report_hash: str | None = None,
) -> Path:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA foreign_keys=ON")
        for statement in SCHEMA_STATEMENTS:
            conn.execute(statement)

        for key, value in report["parameters"].items():
            conn.execute("INSERT INTO meta(key, value) VALUES (?, ?)", (f"parameter.{key}", _json(value)))
        conn.execute("INSERT INTO meta(key, value) VALUES ('report.counts', ?)", (_json(report["counts"]),))
        conn.execute("INSERT INTO meta(key, value) VALUES ('report.invariant_issues', ?)", (_json(report["invariant_issues"]),))
        conn.execute("INSERT INTO meta(key, value) VALUES ('report.resolution_warnings', ?)", (_json(report["resolution_warnings"]),))
        if report_hash is not None:
            conn.execute("INSERT INTO meta(key, value) VALUES ('report.canonical_sha256', ?)", (report_hash,))

        for file_name, info in report["input_files"].items():
            conn.execute(
                "INSERT INTO input_file(file_name, path, sha256, bytes) VALUES (?, ?, ?, ?)",
                (file_name, info["path"], info["sha256"], info["bytes"]),
            )

        if dataset is not None:
            for sample in dataset["samples"].values():
                conn.execute(
                    "INSERT INTO sample(barcode, barcode_key, batch_id, drill_site, core_depth_m, sample_type) VALUES (?, ?, ?, ?, ?, ?)",
                    (sample.barcode, sample.barcode_key, sample.batch_id, sample.drill_site, sample.core_depth_m, sample.sample_type),
                )
            for location in dataset["locations"].values():
                conn.execute(
                    "INSERT INTO container_location(barcode, container_id, rack, shelf, box, slot, container_location) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        location.barcode,
                        location.container_id,
                        location.rack,
                        location.shelf,
                        location.box,
                        location.slot,
                        location.container_location,
                    ),
                )
            for row in dataset["sequence"]:
                conn.execute(
                    """
                    INSERT INTO sequence_operation(
                        arrival_seq, batch_id, op, query_id, barcode, container_location,
                        phase, event_hint, record_role, raw_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        row["arrival_seq"],
                        row.get("batch_id"),
                        row.get("op"),
                        row.get("query_id"),
                        row.get("barcode"),
                        row.get("container_location"),
                        row.get("phase"),
                        row.get("event_hint"),
                        row.get("record_role"),
                        _json(row),
                    ),
                )

        for conflict in report["conflicts"]:
            conn.execute(
                """
                INSERT INTO conflict(
                    conflict_id, conflict_type, batch_id, barcode, location, occurrence_count,
                    arrival_seqs_json, reported_locations_json, participant_barcodes_json,
                    winner_barcode, winner_seq, winner_location,
                    final_winner_barcode, final_winner_seq, final_winner_location,
                    loser_seqs_json, loser_barcodes_json,
                    resolution, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conflict["conflict_id"],
                    conflict["conflict_type"],
                    conflict["batch_id"],
                    conflict["barcode"],
                    conflict.get("location", ""),
                    conflict["occurrence_count"],
                    _json(conflict["arrival_seqs"]),
                    _json(conflict["reported_locations"]),
                    _json(conflict["participant_barcodes"]),
                    conflict.get("winner_barcode", ""),
                    conflict.get("winner_seq"),
                    conflict.get("winner_location", ""),
                    conflict.get("final_winner_barcode", ""),
                    conflict.get("final_winner_seq"),
                    conflict.get("final_winner_location", ""),
                    _json(conflict.get("loser_seqs", [])),
                    _json(conflict.get("loser_barcodes", [])),
                    conflict["resolution"],
                    conflict["detail"],
                ),
            )

        for record in report["resolved_records"]:
            conn.execute(
                "INSERT INTO resolved_record(barcode, barcode_key, container_location, batch_id, first_arrival_seq, event_hint) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    record["barcode"],
                    record["barcode_key"],
                    record["container_location"],
                    record["batch_id"],
                    record["first_arrival_seq"],
                    record["event_hint"],
                ),
            )

        for bucket in report["final_buckets"]:
            conn.execute(
                """
                INSERT INTO bucket(bucket_id, local_depth, prefix, prefix_bits, record_count, capacity,
                    utilization, split_count, created_event_id, last_split_event_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bucket["bucket_id"],
                    bucket["local_depth"],
                    bucket["prefix"],
                    bucket["prefix_bits"],
                    bucket["record_count"],
                    bucket["capacity"],
                    bucket["utilization"],
                    bucket["split_count"],
                    bucket["created_event_id"],
                    bucket["last_split_event_id"],
                ),
            )

        for slot in report["final_directory_slots"]:
            conn.execute(
                "INSERT INTO directory_slot(directory_depth, slot_index, slot_binary, bucket_id, bucket_local_depth, bucket_prefix) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    slot["directory_depth"],
                    slot["slot_index"],
                    slot["slot_binary"],
                    slot["bucket_id"],
                    slot["bucket_local_depth"],
                    slot["bucket_prefix"],
                ),
            )

        for record in report["bucket_records"]:
            conn.execute(
                """
                INSERT INTO bucket_record(bucket_id, barcode, barcode_key, container_location, batch_id, arrival_seq, event_hint)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record["bucket_id"],
                    record["barcode"],
                    record["barcode_key"],
                    record["container_location"],
                    record["batch_id"],
                    record["arrival_seq"],
                    record["event_hint"],
                ),
            )

        for event in report["directory_doublings"]:
            conn.execute(
                """
                INSERT INTO directory_doubling(directory_event_id, trigger_split_id, trigger_barcode,
                    trigger_arrival_seq, batch_id, old_directory_depth, new_directory_depth,
                    old_directory_json, new_directory_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["directory_event_id"],
                    event.get("trigger_split_id"),
                    event.get("trigger_barcode"),
                    event.get("trigger_arrival_seq"),
                    event.get("batch_id"),
                    event["old_directory_depth"],
                    event["new_directory_depth"],
                    _json(event["old_directory"]),
                    _json(event["new_directory"]),
                ),
            )
            for mapping in event["bucket_slot_mappings"]:
                mapping_id = f"MAP-{event['directory_event_id']}-{mapping['bucket_id']}"
                conn.execute(
                    """
                    INSERT INTO bucket_slot_mapping(mapping_id, directory_event_id, bucket_id, local_depth,
                        prefix, old_directory_depth, new_directory_depth, old_slots_json, new_slots_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        mapping_id,
                        event["directory_event_id"],
                        mapping["bucket_id"],
                        mapping["local_depth"],
                        mapping["prefix"],
                        mapping["old_directory_depth"],
                        mapping["new_directory_depth"],
                        _json(mapping["old_slots"]),
                        _json(mapping["new_slots"]),
                    ),
                )

        for event in report["split_events"]:
            conn.execute(
                """
                INSERT INTO split_event(split_event_id, occurrence_order, directory_event_id, trigger_barcode,
                    trigger_barcode_key, trigger_container_location, trigger_arrival_seq, batch_id, event_hint,
                    source_bucket_id, retained_bucket_id, migrated_bucket_id, old_local_depth, new_local_depth,
                    split_bit_index, old_prefix, retained_prefix, migrated_prefix, pre_split_record_count, capacity)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event["split_event_id"],
                    event["occurrence_order"],
                    event.get("directory_event_id"),
                    event["trigger_barcode"],
                    event["trigger_barcode_key"],
                    event["trigger_container_location"],
                    event["trigger_arrival_seq"],
                    event["batch_id"],
                    event.get("event_hint") or "",
                    event["source_bucket_id"],
                    event["retained_bucket_id"],
                    event["migrated_bucket_id"],
                    event["old_local_depth"],
                    event["new_local_depth"],
                    event["split_bit_index"],
                    event["old_prefix"],
                    event["retained_prefix"],
                    event["migrated_prefix"],
                    event["pre_split_record_count"],
                    event["capacity"],
                ),
            )
            for role, records in (("retained", event["retained_records"]), ("migrated", event["migrated_records"])):
                for order, record in enumerate(records, start=1):
                    conn.execute(
                        """
                        INSERT INTO split_record(split_event_id, role, sort_order, barcode, barcode_key,
                            container_location, batch_id, arrival_seq)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            event["split_event_id"],
                            role,
                            order,
                            record["barcode"],
                            record["barcode_key"],
                            record["container_location"],
                            record["batch_id"],
                            record["arrival_seq"],
                        ),
                    )
            for change in event["pointer_changes"]:
                conn.execute(
                    """
                    INSERT INTO split_pointer_change(split_event_id, slot_index, old_bucket_id, new_bucket_id, split_bit_value)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        event["split_event_id"],
                        change["slot_index"],
                        change["old_bucket_id"],
                        change["new_bucket_id"],
                        change["split_bit_value"],
                    ),
                )

        visibility_columns = [
            "visibility_id", "record_kind", "query_id", "arrival_seq", "batch_id", "barcode",
            "barcode_key", "phase", "audit_stage", "related_split_event_id",
            "related_directory_event_id", "old_directory_depth", "old_slot_index",
            "old_located_bucket_id", "old_found", "old_bucket_id", "old_container_location",
            "old_verdict", "new_directory_depth", "new_slot_index", "new_located_bucket_id",
            "new_found", "new_bucket_id", "new_container_location", "new_verdict",
            "branch_visibility", "bucket_transition", "expected_container_location",
            "current_bucket_id", "current_container_location", "current_verdict",
            "raw_reported_location", "raw_verdict", "note",
        ]
        placeholders = ",".join("?" for _ in visibility_columns)
        for row in report["query_visibility"]:
            conn.execute(
                f"INSERT INTO query_visibility ({','.join(visibility_columns)}) VALUES ({placeholders})",
                tuple(row.get(column) for column in visibility_columns),
            )

        for row in report["final_reconciliation"]:
            conn.execute(
                """
                INSERT INTO final_reconciliation(barcode, barcode_key, batch_id, expected_container_location,
                    final_bucket_id, final_local_depth, final_slot_index, index_container_location, status,
                    last_split_event_id, affected_split_event_ids, attribution_event_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["barcode"],
                    row["barcode_key"],
                    row["batch_id"],
                    row["expected_container_location"],
                    row["final_bucket_id"],
                    row["final_local_depth"],
                    row["final_slot_index"],
                    row["index_container_location"],
                    row["status"],
                    row["last_split_event_id"],
                    row["affected_split_event_ids"],
                    row["attribution_event_id"],
                ),
            )

        for row in report["discrepancies"]:
            payload = {key: value for key, value in row.items() if key != "discrepancy_id"}
            conn.execute(
                """
                INSERT INTO discrepancy(discrepancy_id, discrepancy_type, scope, barcode, query_id, arrival_seq,
                    batch_id, expected_container_location, observed_container_location, event_id,
                    directory_event_id, old_bucket_id, new_bucket_id, root_cause, attribution,
                    evidence_visibility_id, payload_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["discrepancy_id"],
                    row["discrepancy_type"],
                    row.get("scope", ""),
                    row["barcode"],
                    row.get("query_id", ""),
                    row.get("arrival_seq"),
                    row.get("batch_id", ""),
                    row.get("expected_container_location", ""),
                    row.get("observed_container_location", ""),
                    row.get("event_id", ""),
                    row.get("directory_event_id", ""),
                    row.get("old_bucket_id", ""),
                    row.get("new_bucket_id", ""),
                    row.get("root_cause", ""),
                    row.get("attribution", ""),
                    row.get("evidence_visibility_id", ""),
                    _json(payload),
                ),
            )

        _write_barcode_history(conn, report)
        conn.execute("INSERT INTO stability_summary(key, value_json) VALUES ('stability', ?)", (_json(report["stability"]),))
        conn.commit()
    finally:
        conn.close()
    return path


def _write_barcode_history(conn: sqlite3.Connection, report: dict[str, Any]) -> None:
    history_by_barcode: dict[str, list[dict[str, Any]]] = {}

    def add(barcode: str, sort_seq: int, rank: int, stage_type: str, **kwargs: Any) -> None:
        history_by_barcode.setdefault(barcode, []).append(
            {"sort_seq": sort_seq, "rank": rank, "stage_type": stage_type, **kwargs}
        )

    for record in report["resolved_records"]:
        routing = report.get("insertion_routing", {}).get(record["barcode"], {})
        add(
            record["barcode"],
            record["first_arrival_seq"],
            1,
            "INITIAL_INSERT",
            event_id="",
            directory_event_id="",
            bucket_id=routing.get("bucket_id", ""),
            local_depth=routing.get("local_depth"),
            container_location=record["container_location"],
            arrival_seq=record["first_arrival_seq"],
            detail="Adjudicated unique barcode inserted at its first arrival; duplicate arrivals suppressed.",
        )

    for conflict in report["conflicts"]:
        for barcode in conflict["participant_barcodes"]:
            add(
                barcode,
                min(conflict["arrival_seqs"]),
                0,
                "CONFLICT_ADJUDICATED",
                event_id="",
                directory_event_id="",
                bucket_id="",
                local_depth=None,
                container_location=conflict.get("winner_location", ""),
                arrival_seq=conflict["winner_seq"],
                detail=f"{conflict['conflict_id']} {conflict['conflict_type']}: {conflict['resolution']}",
            )

    for event in report["split_events"]:
        event_seq = event["trigger_arrival_seq"]
        for record in event["migrated_records"]:
            add(
                record["barcode"],
                event_seq,
                2,
                "SPLIT_MIGRATED",
                event_id=event["split_event_id"],
                directory_event_id=event.get("directory_event_id") or "",
                bucket_id=event["migrated_bucket_id"],
                local_depth=event["new_local_depth"],
                container_location=record["container_location"],
                arrival_seq=record["arrival_seq"],
                detail=f"Migrated by bit {event['split_bit_index']} from {event['source_bucket_id']} to {event['migrated_bucket_id']}",
            )
        for record in event["retained_records"]:
            add(
                record["barcode"],
                event_seq,
                2,
                "SPLIT_RETAINED",
                event_id=event["split_event_id"],
                directory_event_id=event.get("directory_event_id") or "",
                bucket_id=event["retained_bucket_id"],
                local_depth=event["new_local_depth"],
                container_location=record["container_location"],
                arrival_seq=record["arrival_seq"],
                detail=f"Retained in source bucket {event['retained_bucket_id']} at depth {event['new_local_depth']}",
            )

    for row in report["final_reconciliation"]:
        add(
            row["barcode"],
            10**9,
            9,
            "FINAL_ASSIGNMENT",
            event_id=row["attribution_event_id"],
            directory_event_id="",
            bucket_id=row["final_bucket_id"],
            local_depth=row["final_local_depth"],
            container_location=row["index_container_location"],
            arrival_seq=None,
            detail=f"Final truth reconciliation status={row['status']}",
        )

    history_rows: list[tuple[Any, ...]] = []
    for barcode in sorted(history_by_barcode):
        entries = sorted(
            history_by_barcode[barcode],
            key=lambda item: (item["sort_seq"], item["rank"], item["stage_type"], item.get("event_id") or ""),
        )
        barcode_key = report["final_reconciliation"]
        key_lookup = {row["barcode"]: row["barcode_key"] for row in barcode_key}
        numeric_key = key_lookup.get(barcode, 0)
        for stage_order, entry in enumerate(entries, start=1):
            history_id = f"HIST-{numeric_key}-{stage_order:02d}"
            history_rows.append(
                (
                    history_id,
                    barcode,
                    stage_order,
                    entry["stage_type"],
                    entry.get("event_id", ""),
                    entry.get("directory_event_id", ""),
                    entry.get("bucket_id", ""),
                    entry.get("local_depth"),
                    entry.get("container_location", ""),
                    entry.get("arrival_seq"),
                    entry.get("detail", ""),
                )
            )
    conn.executemany(
        """
        INSERT INTO barcode_history(history_id, barcode, stage_order, stage_type, event_id,
            directory_event_id, bucket_id, local_depth, container_location, arrival_seq, detail)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        history_rows,
    )


def fetch_barcode_dossier(db_path: Path | str, barcode: str) -> dict[str, Any]:
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"SQLite state database not found: {path}")
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        exact = conn.execute("SELECT * FROM barcode_history WHERE barcode = ? ORDER BY stage_order", (barcode,)).fetchall()
        if not exact and barcode.isdigit():
            exact = conn.execute(
                "SELECT * FROM barcode_history WHERE barcode LIKE ? ORDER BY stage_order",
                (f"%{barcode}%",),
            ).fetchall()
        history = [dict(row) for row in exact]
        visibility = [
            dict(row)
            for row in conn.execute(
                "SELECT visibility_id, query_id, arrival_seq, phase, audit_stage, related_split_event_id, "
                "old_bucket_id, old_verdict, new_bucket_id, new_verdict, branch_visibility, "
                "expected_container_location, raw_reported_location, raw_verdict "
                "FROM query_visibility WHERE barcode = ? ORDER BY visibility_id",
                (barcode,),
            ).fetchall()
        ]
        conflicts = [
            dict(row)
            for row in conn.execute(
                "SELECT conflict_id, conflict_type, batch_id, barcode, winner_barcode, winner_seq, winner_location, resolution "
                "FROM conflict WHERE barcode = ? OR participant_barcodes_json LIKE ?",
                (barcode, f"%{barcode}%"),
            ).fetchall()
        ]
        final = conn.execute("SELECT * FROM final_reconciliation WHERE barcode = ?", (barcode,)).fetchone()
        return {
            "barcode": barcode,
            "final_reconciliation": dict(final) if final else None,
            "barcode_history": history,
            "query_visibility": visibility,
            "conflicts": conflicts,
        }
    finally:
        conn.close()


def database_dump_hash(db_path: Path | str) -> str:
    conn = sqlite3.connect(db_path)
    try:
        dump = "\n".join(conn.iterdump())
        return hashlib.sha256(dump.encode("utf-8")).hexdigest()
    finally:
        conn.close()
