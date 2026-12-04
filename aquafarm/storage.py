"""SQLite persistence for batch accounts and exception lists."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    seed INTEGER NOT NULL,
    input_hash TEXT NOT NULL,
    artifact_summary_json TEXT NOT NULL,
    report_count INTEGER NOT NULL,
    matched_report_count INTEGER NOT NULL,
    unmatched_report_count INTEGER NOT NULL,
    late_backfill_count INTEGER NOT NULL,
    late_discard_count INTEGER NOT NULL,
    anomaly_excluded_count INTEGER NOT NULL,
    gap_count INTEGER NOT NULL,
    window_count INTEGER NOT NULL,
    append_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS segment_accounts (
    batch_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    capacity_min INTEGER,
    capacity_max INTEGER,
    matched_reports INTEGER NOT NULL,
    overlap_reports INTEGER NOT NULL,
    late_backfill_count INTEGER NOT NULL,
    late_discarded_count INTEGER NOT NULL,
    anomaly_excluded_count INTEGER NOT NULL,
    anomaly_total_count INTEGER NOT NULL,
    effective_valid_count INTEGER NOT NULL,
    window_count INTEGER NOT NULL,
    window_valid_reading_total INTEGER NOT NULL,
    gap_count INTEGER NOT NULL,
    within_gap_count INTEGER NOT NULL,
    cross_gap_count INTEGER NOT NULL,
    expected_window_valid_reports INTEGER NOT NULL,
    reconciliation_difference INTEGER NOT NULL,
    reconciliation_status TEXT NOT NULL,
    PRIMARY KEY (batch_id, site_id, segment_id)
);

CREATE TABLE IF NOT EXISTS late_discards (
    batch_id TEXT NOT NULL,
    report_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    segment_id TEXT,
    event_time TEXT NOT NULL,
    arrival_time TEXT NOT NULL,
    late_span_seconds INTEGER NOT NULL,
    late_water_span_seconds INTEGER NOT NULL,
    window_id TEXT,
    reading REAL NOT NULL,
    deviation REAL,
    is_anomaly INTEGER NOT NULL,
    reason TEXT,
    PRIMARY KEY (batch_id, report_id)
);

CREATE TABLE IF NOT EXISTS unmatched_reports (
    batch_id TEXT NOT NULL,
    report_id TEXT NOT NULL,
    site_id TEXT NOT NULL,
    event_time TEXT NOT NULL,
    arrival_time TEXT NOT NULL,
    reading REAL NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (batch_id, report_id)
);

CREATE TABLE IF NOT EXISTS gaps (
    batch_id TEXT NOT NULL,
    gap_id TEXT NOT NULL,
    gap_scope TEXT NOT NULL,
    site_id TEXT NOT NULL,
    from_segment_id TEXT NOT NULL,
    to_segment_id TEXT NOT NULL,
    boundary_time TEXT,
    start_time TEXT NOT NULL,
    end_time TEXT NOT NULL,
    duration_seconds INTEGER NOT NULL,
    gap_threshold_seconds INTEGER NOT NULL,
    observed_interval_seconds INTEGER NOT NULL,
    estimated_missing_count INTEGER NOT NULL,
    late_coverage_count INTEGER NOT NULL,
    shortened_by_late INTEGER NOT NULL,
    remaining_intervals_json TEXT NOT NULL,
    remaining_gap_count INTEGER NOT NULL,
    remaining_gap_total_seconds INTEGER NOT NULL,
    remaining_max_gap_seconds INTEGER NOT NULL,
    remaining_estimated_missing_count INTEGER NOT NULL,
    related_late_report_ids TEXT,
    gap_sequence INTEGER NOT NULL,
    PRIMARY KEY (batch_id, gap_id)
);

CREATE TABLE IF NOT EXISTS rejected_batch_attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    reason TEXT NOT NULL,
    detail TEXT
);

CREATE INDEX IF NOT EXISTS idx_segment_accounts_lookup
    ON segment_accounts(site_id, segment_id, batch_id);
CREATE INDEX IF NOT EXISTS idx_late_discards_site
    ON late_discards(batch_id, site_id);
CREATE INDEX IF NOT EXISTS idx_gaps_site_segment
    ON gaps(batch_id, site_id, from_segment_id, to_segment_id);
"""


class Storage:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def batch_exists(self, batch_id: str) -> bool:
        row = self.conn.execute("SELECT 1 FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
        return row is not None

    def record_rejection(self, batch_id: str, reason: str, detail: str = "") -> None:
        self.conn.execute(
            "INSERT INTO rejected_batch_attempts(batch_id, reason, detail) VALUES (?, ?, ?)",
            (batch_id, reason, detail),
        )
        self.conn.commit()

    def save_batch(
        self,
        *,
        batch_id: str,
        seed: int,
        input_hash: str,
        artifact_summary: dict[str, Any],
        totals: dict[str, Any],
        account_rows: Iterable[dict[str, Any]],
        late_discards: Iterable[dict[str, Any]],
        unmatched_reports: Iterable[dict[str, Any]],
        gaps: Iterable[dict[str, Any]],
    ) -> dict[str, Any]:
        if self.batch_exists(batch_id):
            self.record_rejection(
                batch_id,
                "duplicate_batch",
                "batch_id already exists; existing accounts were not accumulated",
            )
            return {"accepted": False, "batch_id": batch_id, "reason": "duplicate_batch"}

        try:
            order_row = self.conn.execute("SELECT COALESCE(MAX(append_order), 0) + 1 AS next_order FROM batches").fetchone()
            append_order = int(order_row["next_order"])
            self.conn.execute(
                """
                INSERT INTO batches(
                    batch_id, seed, input_hash, artifact_summary_json, report_count,
                    matched_report_count, unmatched_report_count, late_backfill_count,
                    late_discard_count, anomaly_excluded_count, gap_count, window_count,
                    append_order
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    seed,
                    input_hash,
                    json.dumps(artifact_summary, ensure_ascii=False, sort_keys=True),
                    int(totals["report_count"]),
                    int(totals["matched_report_count"]),
                    int(totals["unmatched_report_count"]),
                    int(totals["late_backfill_count"]),
                    int(totals["late_discarded_count"]),
                    int(totals["anomaly_excluded_count"]),
                    int(totals["gap_count"]),
                    int(totals["window_count"]),
                    append_order,
                ),
            )

            self.conn.executemany(
                """
                INSERT INTO segment_accounts(
                    batch_id, site_id, segment_id, capacity_min, capacity_max,
                    matched_reports, overlap_reports, late_backfill_count,
                    late_discarded_count, anomaly_excluded_count, anomaly_total_count,
                    effective_valid_count, window_count, window_valid_reading_total,
                    gap_count, within_gap_count, cross_gap_count,
                    expected_window_valid_reports, reconciliation_difference, reconciliation_status
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                [
                    (
                        batch_id,
                        row["site_id"],
                        row["segment_id"],
                        _int_or_none(row["capacity_min"]),
                        _int_or_none(row["capacity_max"]),
                        row["matched_reports"],
                        row["overlap_reports"],
                        row["late_backfill_count"],
                        row["late_discarded_count"],
                        row["anomaly_excluded_count"],
                        row["anomaly_total_count"],
                        row["effective_valid_count"],
                        row["window_count"],
                        row["window_valid_reading_total"],
                        row["gap_count"],
                        row["within_gap_count"],
                        row["cross_gap_count"],
                        row["expected_window_valid_reports"],
                        row["reconciliation_difference"],
                        row["reconciliation_status"],
                    )
                    for row in account_rows
                ],
            )

            self.conn.executemany(
                """
                INSERT INTO late_discards(
                    batch_id, report_id, site_id, segment_id, event_time, arrival_time,
                    late_span_seconds, late_water_span_seconds, window_id, reading,
                    deviation, is_anomaly, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        batch_id,
                        row["report_id"],
                        row["site_id"],
                        row.get("assigned_segment_id", ""),
                        row["event_time"],
                        row["arrival_time"],
                        int(row["late_span_seconds"]),
                        int(row["late_water_span_seconds"]),
                        row.get("window_id", ""),
                        float(row["reading"]),
                        _float_or_none(row.get("deviation")),
                        1 if row.get("is_anomaly") else 0,
                        row.get("late_reason", "event-watermark span exceeds configured late water"),
                    )
                    for row in late_discards
                ],
            )

            self.conn.executemany(
                """
                INSERT INTO unmatched_reports(
                    batch_id, report_id, site_id, event_time, arrival_time, reading, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        batch_id,
                        row["report_id"],
                        row["site_id"],
                        row["event_time"],
                        row["arrival_time"],
                        float(row["reading"]),
                        row.get("assignment_reason", ""),
                    )
                    for row in unmatched_reports
                ],
            )

            self.conn.executemany(
                """
                INSERT INTO gaps(
                    batch_id, gap_id, gap_scope, site_id, from_segment_id, to_segment_id,
                    boundary_time, start_time, end_time, duration_seconds,
                    gap_threshold_seconds, observed_interval_seconds, estimated_missing_count,
                    late_coverage_count, shortened_by_late, remaining_intervals_json,
                    remaining_gap_count, remaining_gap_total_seconds, remaining_max_gap_seconds,
                    remaining_estimated_missing_count, related_late_report_ids, gap_sequence
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (
                        batch_id,
                        row["gap_id"],
                        row["gap_scope"],
                        row["site_id"],
                        row["from_segment_id"],
                        row["to_segment_id"],
                        row.get("boundary_time", ""),
                        row["start_time"],
                        row["end_time"],
                        row["duration_seconds"],
                        row["gap_threshold_seconds"],
                        row["observed_interval_seconds"],
                        row["estimated_missing_count"],
                        row["late_coverage_count"],
                        1 if row["shortened_by_late"] else 0,
                        row["remaining_intervals_json"],
                        row["remaining_gap_count"],
                        row["remaining_gap_total_seconds"],
                        row["remaining_max_gap_seconds"],
                        row["remaining_estimated_missing_count"],
                        row.get("related_late_report_ids", ""),
                        row["gap_sequence"],
                    )
                    for row in gaps
                ],
            )
            self.conn.commit()
            return {"accepted": True, "batch_id": batch_id, "reason": "stored"}
        except Exception:
            self.conn.rollback()
            raise

    def segment_history(
        self, site_id: str | None = None, segment_id: str | None = None
    ) -> list[dict[str, Any]]:
        sql = """
            SELECT
                a.batch_id,
                b.append_order,
                a.site_id,
                a.segment_id,
                a.matched_reports,
                a.late_backfill_count,
                a.late_discarded_count,
                a.anomaly_excluded_count,
                a.gap_count,
                a.window_count,
                a.reconciliation_status
            FROM segment_accounts AS a
            JOIN batches AS b ON b.batch_id = a.batch_id
            WHERE 1 = 1
        """
        params: list[Any] = []
        if site_id:
            sql += " AND a.site_id = ?"
            params.append(site_id)
        if segment_id:
            sql += " AND a.segment_id = ?"
            params.append(segment_id)
        sql += " ORDER BY b.append_order, a.site_id, a.segment_id"
        return [dict(row) for row in self.conn.execute(sql, params).fetchall()]

    def list_batches(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT batch_id, seed, report_count, matched_report_count,
                   unmatched_report_count, late_backfill_count, late_discard_count,
                   gap_count, window_count, append_order
            FROM batches ORDER BY append_order
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def rejected_batches(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT id, batch_id, reason, detail FROM rejected_batch_attempts ORDER BY id"
        ).fetchall()
        return [dict(row) for row in rows]


def _int_or_none(value: Any) -> int | None:
    if value == "" or value is None:
        return None
    return int(value)


def _float_or_none(value: Any) -> float | None:
    if value == "" or value is None:
        return None
    return float(value)
