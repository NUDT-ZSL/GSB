"""SQLite persistence and readback for admission ledgers."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    scenario_seed INTEGER,
    description TEXT NOT NULL,
    pool_capacity_bytes INTEGER NOT NULL,
    exhaustion_threshold_bytes INTEGER NOT NULL,
    declared_total_bytes INTEGER NOT NULL,
    overcommit_ratio TEXT NOT NULL,
    request_count INTEGER NOT NULL,
    rejection_count INTEGER NOT NULL,
    reference_consistent INTEGER NOT NULL,
    first_mismatch_source TEXT,
    final_retention_bytes INTEGER NOT NULL,
    final_waterline_bytes INTEGER NOT NULL,
    final_admitted_bytes INTEGER NOT NULL,
    final_margin_bytes INTEGER NOT NULL,
    exhaustion_trigger_kind TEXT,
    exhaustion_trigger_ref INTEGER,
    report_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pool_volumes (
    run_id TEXT NOT NULL,
    volume_id TEXT NOT NULL,
    priority INTEGER NOT NULL,
    declared_capacity_bytes INTEGER NOT NULL,
    declared_occupancy_bytes INTEGER NOT NULL,
    declared_share_of_pool TEXT NOT NULL,
    retained_bytes INTEGER NOT NULL,
    admitted_bytes INTEGER NOT NULL,
    actual_used_bytes INTEGER NOT NULL,
    declared_headroom_bytes INTEGER NOT NULL,
    PRIMARY KEY (run_id, volume_id)
);

CREATE TABLE IF NOT EXISTS retention_events (
    run_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    batch_seq INTEGER NOT NULL,
    volume_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    retained_bytes INTEGER NOT NULL,
    volume_retained_before INTEGER NOT NULL,
    volume_retained_after INTEGER NOT NULL,
    retention_total_before INTEGER NOT NULL,
    retention_total_after INTEGER NOT NULL,
    retention_delta INTEGER NOT NULL,
    waterline_before INTEGER NOT NULL,
    waterline_after INTEGER NOT NULL,
    waterline_delta INTEGER NOT NULL,
    margin_before INTEGER NOT NULL,
    margin_after INTEGER NOT NULL,
    admitted_bytes INTEGER NOT NULL,
    retention_by_volume_json TEXT NOT NULL,
    identity_ok INTEGER NOT NULL,
    PRIMARY KEY (run_id, event_seq)
);

CREATE TABLE IF NOT EXISTS write_decisions (
    run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    request_seq INTEGER NOT NULL,
    batch_seq INTEGER NOT NULL,
    batch_label TEXT NOT NULL,
    volume_id TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    write_type TEXT NOT NULL,
    priority INTEGER NOT NULL,
    status TEXT NOT NULL,
    margin_before INTEGER NOT NULL,
    margin_after INTEGER NOT NULL,
    shortfall INTEGER NOT NULL,
    retention_total INTEGER NOT NULL,
    waterline INTEGER NOT NULL,
    admitted_bytes_before INTEGER NOT NULL,
    admitted_bytes_after INTEGER NOT NULL,
    volume_retained_bytes INTEGER NOT NULL,
    volume_admitted_before INTEGER NOT NULL,
    volume_admitted_after INTEGER NOT NULL,
    exhausted_after INTEGER NOT NULL,
    basis_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_seq)
);

CREATE TABLE IF NOT EXISTS waterline_snapshots (
    run_id TEXT NOT NULL,
    moment_kind TEXT NOT NULL,
    moment_ref INTEGER NOT NULL,
    batch_seq INTEGER NOT NULL,
    volume_id TEXT NOT NULL,
    status TEXT,
    retention_total INTEGER NOT NULL,
    waterline INTEGER NOT NULL,
    margin INTEGER NOT NULL,
    admitted_bytes INTEGER NOT NULL,
    PRIMARY KEY (run_id, moment_kind, moment_ref)
);

CREATE TABLE IF NOT EXISTS rejections (
    run_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    request_seq INTEGER NOT NULL,
    batch_seq INTEGER NOT NULL,
    batch_label TEXT NOT NULL,
    volume_id TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    margin_before INTEGER NOT NULL,
    shortfall INTEGER NOT NULL,
    fallback_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_seq)
);

CREATE TABLE IF NOT EXISTS exhaustion (
    run_id TEXT PRIMARY KEY,
    trigger_kind TEXT NOT NULL,
    trigger_ref INTEGER NOT NULL,
    batch_seq INTEGER NOT NULL,
    volume_id TEXT NOT NULL,
    threshold_bytes INTEGER NOT NULL,
    margin_bytes INTEGER NOT NULL,
    retention_total_bytes INTEGER NOT NULL,
    waterline_bytes INTEGER NOT NULL,
    affected_volumes_json TEXT NOT NULL,
    all_rejected_volumes_json TEXT NOT NULL,
    rejected_seqs_after_json TEXT NOT NULL,
    fallback_records_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expansion_summary (
    run_id TEXT PRIMARY KEY,
    required INTEGER NOT NULL,
    extra_bytes INTEGER NOT NULL,
    suggested_pool_capacity_bytes INTEGER NOT NULL,
    peak_required_bytes INTEGER NOT NULL,
    suggested_extra_bytes_by_volume INTEGER NOT NULL,
    all_rejected_admitted INTEGER NOT NULL,
    basis TEXT NOT NULL,
    verification_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS expansion_plan (
    run_id TEXT NOT NULL,
    volume_id TEXT NOT NULL,
    declared_capacity_bytes INTEGER NOT NULL,
    priority INTEGER NOT NULL,
    rejected_bytes INTEGER NOT NULL,
    base_extra_bytes INTEGER NOT NULL,
    weighted_extra_bytes INTEGER NOT NULL,
    suggested_extra_bytes INTEGER NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, volume_id)
);

CREATE TABLE IF NOT EXISTS incremental_audit (
    run_id TEXT PRIMARY KEY,
    new_event_json TEXT NOT NULL,
    affected_batch_seq INTEGER NOT NULL,
    coverage_rule TEXT NOT NULL,
    reused_seqs_json TEXT NOT NULL,
    recomputed_seqs_json TEXT NOT NULL,
    reused_count INTEGER NOT NULL,
    recomputed_count INTEGER NOT NULL,
    retention_delta_bytes INTEGER NOT NULL,
    baseline_final_margin_bytes INTEGER NOT NULL,
    incremental_final_margin_bytes INTEGER NOT NULL,
    full_final_margin_bytes INTEGER NOT NULL,
    consistent INTEGER NOT NULL,
    mismatch_count INTEGER NOT NULL,
    mismatch_seqs_json TEXT NOT NULL,
    first_mismatch_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_decisions_batch
    ON write_decisions (run_id, batch_seq);
CREATE INDEX IF NOT EXISTS idx_decisions_status
    ON write_decisions (run_id, status);
"""

CHILD_TABLES = (
    "pool_volumes",
    "retention_events",
    "write_decisions",
    "waterline_snapshots",
    "rejections",
    "exhaustion",
    "expansion_summary",
    "expansion_plan",
    "incremental_audit",
)


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _bool(value: bool) -> int:
    return 1 if value else 0


def connect(db_path: str | Path) -> sqlite3.Connection:
    path_text = str(db_path)
    if path_text != ":memory:":
        Path(path_text).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path_text)
    connection.row_factory = sqlite3.Row
    init_db(connection)
    return connection


def init_db(connection: sqlite3.Connection) -> None:
    connection.executescript(SCHEMA)
    connection.commit()


def default_run_id(report: dict[str, Any]) -> str:
    seed = report["scenario"].get("seed")
    if seed is None:
        return "run-no-seed"
    return f"seed-{seed}"


def _delete_run(connection: sqlite3.Connection, run_id: str) -> None:
    for table in CHILD_TABLES:
        connection.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
    connection.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))


def persist_report(
    db_path: str | Path,
    report: dict[str, Any],
    *,
    run_id: str | None = None,
) -> str:
    """Persist an ``analyze_scenario`` report. Re-persisting replaces the run."""

    identifier = run_id or default_run_id(report)
    connection = connect(db_path)
    try:
        with connection:
            _delete_run(connection, identifier)
            admission = report["admission"]
            overcommit = report["overcommit"]
            comparison = report["reference"]["comparison"]
            exhaustion = admission["exhaustion"]
            first_mismatch = comparison.get("first_mismatch") or {}

            connection.execute(
                """
                INSERT INTO runs (
                    run_id, created_at, scenario_seed, description,
                    pool_capacity_bytes, exhaustion_threshold_bytes,
                    declared_total_bytes, overcommit_ratio, request_count,
                    rejection_count, reference_consistent,
                    first_mismatch_source, final_retention_bytes,
                    final_waterline_bytes, final_admitted_bytes,
                    final_margin_bytes, exhaustion_trigger_kind,
                    exhaustion_trigger_ref, report_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    identifier,
                    datetime.now(timezone.utc).isoformat(timespec="seconds"),
                    report["scenario"].get("seed"),
                    report["scenario"].get("description", ""),
                    report["scenario"]["pool"]["physical_capacity_bytes"],
                    report["scenario"]["pool"]["exhaustion_threshold_bytes"],
                    overcommit["pool_declared_usage_bytes"],
                    overcommit["overcommit_ratio"],
                    len(admission["decisions"]),
                    len(admission["rejections"]),
                    _bool(comparison["consistent"]),
                    first_mismatch.get("source"),
                    admission["final_retention_bytes"],
                    admission["final_waterline_bytes"],
                    admission["final_admitted_bytes"],
                    admission["final_margin_bytes"],
                    exhaustion.get("trigger_kind") if exhaustion else None,
                    exhaustion.get("trigger_ref") if exhaustion else None,
                    _json(report),
                ),
            )

            for volume in overcommit["volumes"]:
                connection.execute(
                    """
                    INSERT INTO pool_volumes (
                        run_id, volume_id, priority, declared_capacity_bytes,
                        declared_occupancy_bytes, declared_share_of_pool,
                        retained_bytes, admitted_bytes, actual_used_bytes,
                        declared_headroom_bytes
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        volume["volume_id"],
                        volume["priority"],
                        volume["declared_capacity_bytes"],
                        volume["declared_occupancy_bytes"],
                        volume["declared_share_of_pool"],
                        volume["retained_bytes"],
                        volume["admitted_bytes"],
                        volume["actual_used_bytes"],
                        volume["declared_headroom_bytes"],
                    ),
                )

            for event in report["retention_timeline"]:
                connection.execute(
                    """
                    INSERT INTO retention_events (
                        run_id, event_seq, batch_seq, volume_id, kind,
                        retained_bytes, volume_retained_before,
                        volume_retained_after, retention_total_before,
                        retention_total_after, retention_delta,
                        waterline_before, waterline_after, waterline_delta,
                        margin_before, margin_after, admitted_bytes,
                        retention_by_volume_json, identity_ok
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        event["event_seq"],
                        event["batch_seq"],
                        event["volume_id"],
                        event["kind"],
                        event["retained_bytes"],
                        event["volume_retained_before"],
                        event["volume_retained_after"],
                        event["retention_total_before"],
                        event["retention_total_after"],
                        event["retention_delta"],
                        event["waterline_before"],
                        event["waterline_after"],
                        event["waterline_delta"],
                        event["margin_before"],
                        event["margin_after"],
                        event["admitted_bytes"],
                        _json(event["retention_by_volume_after"]),
                        _bool(event["identity_ok"]),
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO waterline_snapshots (
                        run_id, moment_kind, moment_ref, batch_seq, volume_id,
                        status, retention_total, waterline, margin, admitted_bytes
                    ) VALUES (?, 'retention_event', ?, ?, ?, NULL, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        event["event_seq"],
                        event["batch_seq"],
                        event["volume_id"],
                        event["retention_total_after"],
                        event["waterline_after"],
                        event["margin_after"],
                        event["admitted_bytes"],
                    ),
                )

            for decision in admission["decisions"]:
                connection.execute(
                    """
                    INSERT INTO write_decisions (
                        run_id, ordinal, request_seq, batch_seq, batch_label,
                        volume_id, bytes, write_type, priority, status,
                        margin_before, margin_after, shortfall, retention_total,
                        waterline, admitted_bytes_before, admitted_bytes_after,
                        volume_retained_bytes, volume_admitted_before,
                        volume_admitted_after, exhausted_after, basis_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        decision["ordinal"],
                        decision["request_seq"],
                        decision["batch_seq"],
                        decision["batch_label"],
                        decision["volume_id"],
                        decision["bytes"],
                        decision["write_type"],
                        decision["priority"],
                        decision["status"],
                        decision["margin_before"],
                        decision["margin_after"],
                        decision["shortfall"],
                        decision["retention_total"],
                        decision["waterline"],
                        decision["admitted_bytes_before"],
                        decision["admitted_bytes_after"],
                        decision["volume_retained_bytes"],
                        decision["volume_admitted_before"],
                        decision["volume_admitted_after"],
                        _bool(decision["exhausted_after"]),
                        _json(decision),
                    ),
                )
                connection.execute(
                    """
                    INSERT INTO waterline_snapshots (
                        run_id, moment_kind, moment_ref, batch_seq, volume_id,
                        status, retention_total, waterline, margin, admitted_bytes
                    ) VALUES (?, 'write_request', ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        decision["request_seq"],
                        decision["batch_seq"],
                        decision["volume_id"],
                        decision["status"],
                        decision["retention_total"],
                        decision["waterline"],
                        decision["margin_after"],
                        decision["admitted_bytes_after"],
                    ),
                )

            for rejection in admission["rejections"]:
                connection.execute(
                    """
                    INSERT INTO rejections (
                        run_id, ordinal, request_seq, batch_seq, batch_label,
                        volume_id, bytes, status, margin_before, shortfall,
                        fallback_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        rejection["ordinal"],
                        rejection["request_seq"],
                        rejection["batch_seq"],
                        rejection["batch_label"],
                        rejection["volume_id"],
                        rejection["bytes"],
                        rejection["status"],
                        rejection["margin_before"],
                        rejection["shortfall"],
                        _json(rejection),
                    ),
                )

            if exhaustion is not None:
                connection.execute(
                    """
                    INSERT INTO exhaustion (
                        run_id, trigger_kind, trigger_ref, batch_seq, volume_id,
                        threshold_bytes, margin_bytes, retention_total_bytes,
                        waterline_bytes, affected_volumes_json,
                        all_rejected_volumes_json, rejected_seqs_after_json,
                        fallback_records_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        exhaustion["trigger_kind"],
                        exhaustion["trigger_ref"],
                        exhaustion["batch_seq"],
                        exhaustion["volume_id"],
                        exhaustion["threshold_bytes"],
                        exhaustion["margin_bytes"],
                        exhaustion["retention_total_bytes"],
                        exhaustion["waterline_bytes"],
                        _json(exhaustion["affected_volumes"]),
                        _json(exhaustion["all_rejected_volumes"]),
                        _json(exhaustion["rejected_request_seqs_after"]),
                        _json(exhaustion["fallback_records"]),
                    ),
                )

            expansion = admission["expansion"]
            verification = expansion["verification"]
            connection.execute(
                """
                INSERT INTO expansion_summary (
                    run_id, required, extra_bytes,
                    suggested_pool_capacity_bytes, peak_required_bytes,
                    suggested_extra_bytes_by_volume, all_rejected_admitted,
                    basis, verification_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    identifier,
                    _bool(expansion["required"]),
                    expansion["extra_bytes"],
                    expansion["suggested_pool_capacity_bytes"],
                    expansion["peak_required_bytes"],
                    expansion.get("suggested_extra_bytes_by_volume", 0),
                    _bool(verification["all_rejected_admitted"]),
                    expansion["basis"],
                    _json(verification),
                ),
            )
            for suggestion in expansion["volumes"]:
                connection.execute(
                    """
                    INSERT INTO expansion_plan (
                        run_id, volume_id, declared_capacity_bytes, priority,
                        rejected_bytes, base_extra_bytes, weighted_extra_bytes,
                        suggested_extra_bytes, reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        suggestion["volume_id"],
                        suggestion["declared_capacity_bytes"],
                        suggestion["priority"],
                        suggestion["rejected_bytes"],
                        suggestion["base_extra_bytes"],
                        suggestion["weighted_extra_bytes"],
                        suggestion["suggested_extra_bytes"],
                        suggestion["reason"],
                    ),
                )

            incremental = report.get("incremental")
            if incremental is not None:
                connection.execute(
                    """
                    INSERT INTO incremental_audit (
                        run_id, new_event_json, affected_batch_seq,
                        coverage_rule, reused_seqs_json, recomputed_seqs_json,
                        reused_count, recomputed_count, retention_delta_bytes,
                        baseline_final_margin_bytes, incremental_final_margin_bytes,
                        full_final_margin_bytes, consistent, mismatch_count,
                        mismatch_seqs_json, first_mismatch_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        identifier,
                        _json(incremental["new_event"]),
                        incremental["affected_batch_seq"],
                        incremental["coverage_rule"],
                        _json(incremental["reused_request_seqs"]),
                        _json(incremental["recomputed_request_seqs"]),
                        incremental["reused_count"],
                        incremental["recomputed_count"],
                        incremental["retention_delta_bytes"],
                        incremental["baseline_final_margin_bytes"],
                        incremental["incremental_final_margin_bytes"],
                        incremental["full_final_margin_bytes"],
                        _bool(incremental["consistent"]),
                        incremental["mismatch_count"],
                        _json(incremental["mismatch_request_seqs"]),
                        _json(incremental["first_mismatch"]),
                    ),
                )
    finally:
        connection.close()
    return identifier


def _decode_row(row: sqlite3.Row) -> dict[str, Any]:
    return {key: row[key] for key in row.keys()}


def load_run(db_path: str | Path, run_id: str) -> dict[str, Any]:
    connection = connect(db_path)
    try:
        run_row = connection.execute(
            "SELECT * FROM runs WHERE run_id = ?", (run_id,)
        ).fetchone()
        if run_row is None:
            raise KeyError(f"unknown run_id: {run_id}")
        run = _decode_row(run_row)
        report = json.loads(run.pop("report_json"))
        run["report"] = report

        volumes = [
            _decode_row(row)
            for row in connection.execute(
                "SELECT * FROM pool_volumes WHERE run_id = ? ORDER BY volume_id",
                (run_id,),
            )
        ]
        events = []
        for row in connection.execute(
            "SELECT * FROM retention_events WHERE run_id = ? ORDER BY batch_seq, event_seq",
            (run_id,),
        ):
            event = _decode_row(row)
            event["retention_by_volume_after"] = json.loads(
                event.pop("retention_by_volume_json")
            )
            events.append(event)

        decisions = []
        for row in connection.execute(
            "SELECT * FROM write_decisions WHERE run_id = ? ORDER BY ordinal",
            (run_id,),
        ):
            decision = _decode_row(row)
            decision["basis"] = json.loads(decision.pop("basis_json"))
            decisions.append(decision)

        waterlines = [
            _decode_row(row)
            for row in connection.execute(
                "SELECT * FROM waterline_snapshots WHERE run_id = ? "
                "ORDER BY batch_seq, moment_kind, moment_ref",
                (run_id,),
            )
        ]
        rejections = []
        for row in connection.execute(
            "SELECT * FROM rejections WHERE run_id = ? ORDER BY ordinal",
            (run_id,),
        ):
            rejection = _decode_row(row)
            rejection["fallback"] = json.loads(rejection.pop("fallback_json"))
            rejections.append(rejection)

        exhaustion_row = connection.execute(
            "SELECT * FROM exhaustion WHERE run_id = ?", (run_id,)
        ).fetchone()
        exhaustion = None
        if exhaustion_row is not None:
            exhaustion = _decode_row(exhaustion_row)
            exhaustion["affected_volumes"] = json.loads(
                exhaustion.pop("affected_volumes_json")
            )
            exhaustion["all_rejected_volumes"] = json.loads(
                exhaustion.pop("all_rejected_volumes_json")
            )
            exhaustion["rejected_request_seqs_after"] = json.loads(
                exhaustion.pop("rejected_seqs_after_json")
            )
            exhaustion["fallback_records"] = json.loads(
                exhaustion.pop("fallback_records_json")
            )

        expansion_row = connection.execute(
            "SELECT * FROM expansion_summary WHERE run_id = ?", (run_id,)
        ).fetchone()
        expansion = None
        if expansion_row is not None:
            expansion = _decode_row(expansion_row)
            expansion["verification"] = json.loads(
                expansion.pop("verification_json")
            )
            expansion["volumes"] = [
                _decode_row(row)
                for row in connection.execute(
                    "SELECT * FROM expansion_plan WHERE run_id = ? "
                    "ORDER BY priority DESC, volume_id",
                    (run_id,),
                )
            ]

        incremental_row = connection.execute(
            "SELECT * FROM incremental_audit WHERE run_id = ?", (run_id,)
        ).fetchone()
        incremental = None
        if incremental_row is not None:
            incremental = _decode_row(incremental_row)
            for source, target in (
                ("new_event_json", "new_event"),
                ("reused_seqs_json", "reused_request_seqs"),
                ("recomputed_seqs_json", "recomputed_request_seqs"),
                ("mismatch_seqs_json", "mismatch_request_seqs"),
                ("first_mismatch_json", "first_mismatch"),
            ):
                incremental[target] = json.loads(
                    incremental.pop(source)
                ) if incremental.get(source) is not None else None

        return {
            "run": run,
            "volumes": volumes,
            "retention_events": events,
            "decisions": decisions,
            "waterline_snapshots": waterlines,
            "rejections": rejections,
            "exhaustion": exhaustion,
            "expansion": expansion,
            "incremental": incremental,
        }
    finally:
        connection.close()


def list_runs(db_path: str | Path) -> list[dict[str, Any]]:
    connection = connect(db_path)
    try:
        return [
            _decode_row(row)
            for row in connection.execute(
                "SELECT run_id, created_at, scenario_seed, request_count, "
                "rejection_count, overcommit_ratio, final_margin_bytes, "
                "exhaustion_trigger_kind FROM runs ORDER BY created_at"
            )
        ]
    finally:
        connection.close()


def explain_batch(
    db_path: str | Path,
    run_id: str,
    batch: str | int,
) -> dict[str, Any]:
    data = load_run(db_path, run_id)
    batch_text = str(batch)
    if batch_text.isdigit():
        batch_seq = int(batch_text)
        selected = [
            decision
            for decision in data["decisions"]
            if decision["batch_seq"] == batch_seq
        ]
        label = selected[0]["batch_label"] if selected else f"B{batch_seq}"
    else:
        label = batch_text
        selected = [
            decision
            for decision in data["decisions"]
            if decision["batch_label"] == label
        ]
        batch_seq = selected[0]["batch_seq"] if selected else None

    events = [
        event
        for event in data["retention_events"]
        if batch_seq is not None and event["batch_seq"] == batch_seq
    ]
    rejected = [
        decision
        for decision in selected
        if decision["status"] != "ADMIT"
    ]
    exhaustion = data["exhaustion"]
    batch_exhaustion = (
        exhaustion
        if exhaustion is not None and exhaustion["batch_seq"] == batch_seq
        else None
    )
    reasons = [
        (
            f"{decision['batch_label']} request {decision['request_seq']} "
            f"{decision['volume_id']} {decision['bytes']}B -> "
            f"{decision['status']}: margin {decision['margin_before']}B, "
            f"shortfall {decision['shortfall']}B, retention "
            f"{decision['retention_total']}B, waterline "
            f"{decision['waterline']}B, overcommit "
            f"{decision['basis']['overcommit_ratio']}"
        )
        for decision in rejected
    ]
    return {
        "run_id": run_id,
        "batch_seq": batch_seq,
        "batch_label": label,
        "events": events,
        "decisions": selected,
        "rejections": rejected,
        "reasons": reasons,
        "exhaustion": exhaustion,
        "exhaustion_at_batch": batch_exhaustion,
        "expansion_plan": data["expansion"],
        "expansion_trigger": data["run"]["report"]["admission"][
            "expansion"
        ].get("trigger"),
        "incremental_audit": data["incremental"],
    }


def explain_request(
    db_path: str | Path,
    run_id: str,
    request_seq: int,
) -> dict[str, Any]:
    data = load_run(db_path, run_id)
    decision = next(
        (
            item
            for item in data["decisions"]
            if item["request_seq"] == request_seq
        ),
        None,
    )
    if decision is None:
        raise KeyError(f"request_seq {request_seq} not found in run {run_id}")
    snapshot = next(
        (
            item
            for item in data["waterline_snapshots"]
            if item["moment_kind"] == "write_request"
            and item["moment_ref"] == request_seq
        ),
        None,
    )
    return {
        "run_id": run_id,
        "decision": decision,
        "waterline_snapshot": snapshot,
        "exhaustion": data["exhaustion"],
        "expansion": data["expansion"],
        "expansion_trigger": data["run"]["report"]["admission"][
            "expansion"
        ].get("trigger"),
        "incremental_audit": data["incremental"],
    }
