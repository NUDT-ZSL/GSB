"""SQLite account ledger for deterministic, queryable range-read audits."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from . import SCHEMA_READ_REPORT


LEDGER_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    image_dir TEXT NOT NULL,
    requests_path TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    request_count INTEGER NOT NULL,
    success_count INTEGER NOT NULL,
    error_count INTEGER NOT NULL,
    degraded_count INTEGER NOT NULL,
    result_count INTEGER NOT NULL,
    unreadable_key_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS request_accounts (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    line_number INTEGER,
    sample_id TEXT,
    start_key INTEGER,
    end_key INTEGER,
    requested_version INTEGER,
    selected_version INTEGER,
    status TEXT NOT NULL,
    conclusion_code TEXT NOT NULL,
    result_count INTEGER NOT NULL,
    unreadable_interval_count INTEGER NOT NULL,
    unreadable_key_count INTEGER NOT NULL,
    decoded_block_count INTEGER NOT NULL,
    decoded_bytes INTEGER NOT NULL,
    error_code TEXT,
    error_message TEXT,
    account_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS candidate_accounts (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    sample_id TEXT NOT NULL,
    wavelength_key INTEGER NOT NULL,
    version INTEGER NOT NULL,
    block_id TEXT NOT NULL,
    tombstone INTEGER NOT NULL,
    included INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id, wavelength_key, version, block_id),
    FOREIGN KEY (run_id, request_id) REFERENCES request_accounts(run_id, request_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS block_accounts (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    block_id TEXT NOT NULL,
    sample_id TEXT,
    version INTEGER,
    segment_id TEXT,
    copy_role TEXT,
    status TEXT NOT NULL,
    classification TEXT NOT NULL,
    check_result TEXT NOT NULL,
    checksum_ok INTEGER NOT NULL,
    registered_sha256 TEXT,
    actual_sha256 TEXT,
    selected INTEGER NOT NULL,
    replacement_block_id TEXT,
    primary_block_id TEXT,
    decoded_key_count INTEGER NOT NULL,
    decoded_bytes INTEGER NOT NULL,
    detail_json TEXT,
    PRIMARY KEY (run_id, request_id, block_id),
    FOREIGN KEY (run_id, request_id) REFERENCES request_accounts(run_id, request_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS unreadable_intervals (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    interval_index INTEGER NOT NULL,
    interval_id TEXT NOT NULL,
    start_key INTEGER NOT NULL,
    end_key INTEGER NOT NULL,
    key_count INTEGER NOT NULL,
    reason_code TEXT NOT NULL,
    subreason TEXT NOT NULL,
    selected_version INTEGER,
    source_block_ids_json TEXT NOT NULL,
    source_segment_id TEXT,
    reason TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id, interval_index),
    FOREIGN KEY (run_id, request_id) REFERENCES request_accounts(run_id, request_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS result_items (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    wavelength_key INTEGER NOT NULL,
    sample_id TEXT NOT NULL,
    version INTEGER,
    primary_block_id TEXT,
    source_block_id TEXT NOT NULL,
    replica_used INTEGER NOT NULL,
    encoded_fragment_bytes INTEGER NOT NULL,
    value_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id, wavelength_key),
    FOREIGN KEY (run_id, request_id) REFERENCES request_accounts(run_id, request_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS comparison_runs (
    run_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    total_compared_keys INTEGER NOT NULL,
    match_count INTEGER NOT NULL,
    difference_count INTEGER NOT NULL,
    coverage_observation_count INTEGER NOT NULL,
    attribution_stats_json TEXT NOT NULL,
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS comparison_diffs (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    wavelength_key INTEGER NOT NULL,
    diff_type TEXT NOT NULL,
    attribution_code TEXT NOT NULL,
    source_block_id TEXT,
    expected_json TEXT,
    actual_json TEXT,
    detail TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id, wavelength_key, diff_type),
    FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_candidate_request ON candidate_accounts(run_id, request_id);
CREATE INDEX IF NOT EXISTS idx_block_request ON block_accounts(run_id, request_id);
CREATE INDEX IF NOT EXISTS idx_unreadable_reason ON unreadable_intervals(run_id, reason_code);
CREATE INDEX IF NOT EXISTS idx_result_request ON result_items(run_id, request_id);
CREATE INDEX IF NOT EXISTS idx_diff_attribution ON comparison_diffs(run_id, attribution_code);
"""


class Ledger:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser().resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(LEDGER_SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    @staticmethod
    def _dumps(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

    def write_read_report(self, report: dict[str, Any], image_dir: str | Path, requests_path: str | Path) -> None:
        run_id = report["run_id"]
        requests = report["requests"]
        summary = report["summary"]
        self.conn.execute(
            """
            INSERT INTO runs(run_id, schema_version, image_dir, requests_path,
                             request_count, success_count, error_count, degraded_count,
                             result_count, unreadable_key_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                schema_version=excluded.schema_version,
                image_dir=excluded.image_dir,
                requests_path=excluded.requests_path,
                request_count=excluded.request_count,
                success_count=excluded.success_count,
                error_count=excluded.error_count,
                degraded_count=excluded.degraded_count,
                result_count=excluded.result_count,
                unreadable_key_count=excluded.unreadable_key_count
            """,
            (
                run_id,
                report.get("schema", SCHEMA_READ_REPORT),
                str(Path(image_dir).expanduser().resolve()),
                str(Path(requests_path).expanduser().resolve()),
                summary["request_count"],
                summary["success_count"],
                summary["error_count"],
                summary["degraded_count"],
                summary["result_count"],
                summary["unreadable_key_count"],
            ),
        )
        for table in (
            "comparison_diffs",
            "comparison_runs",
            "result_items",
            "unreadable_intervals",
            "block_accounts",
            "candidate_accounts",
            "request_accounts",
        ):
            self.conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))

        for request in requests:
            parsed = request.get("parsed_range") or {}
            error = request.get("error") or {}
            request_summary = request.get("summary", {})
            self.conn.execute(
                """
                INSERT INTO request_accounts(
                    run_id, request_id, ordinal, line_number, sample_id, start_key, end_key,
                    requested_version, selected_version, status, conclusion_code,
                    result_count, unreadable_interval_count, unreadable_key_count,
                    decoded_block_count, decoded_bytes, error_code, error_message, account_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    request["request_id"],
                    request.get("ordinal", 0),
                    request.get("line_number"),
                    parsed.get("sample_id") or (request.get("request") or {}).get("sample_id"),
                    parsed.get("start_key"),
                    parsed.get("end_key"),
                    parsed.get("requested_version"),
                    parsed.get("selected_version"),
                    request.get("status", "UNKNOWN"),
                    request.get("conclusion_code", "UNKNOWN"),
                    request_summary.get("result_count", 0),
                    request_summary.get("unreadable_interval_count", 0),
                    request_summary.get("unreadable_key_count", 0),
                    request_summary.get("decoded_block_count", 0),
                    request_summary.get("decoded_bytes", 0),
                    error.get("code"),
                    error.get("message"),
                    self._dumps(request),
                ),
            )

            for candidate in request.get("candidate_records", []):
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO candidate_accounts(
                        run_id, request_id, ordinal, sample_id, wavelength_key, version,
                        block_id, tombstone, included, reason_code, reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        request["request_id"],
                        request.get("ordinal", 0),
                        candidate["sample_id"],
                        candidate["wavelength_key"],
                        candidate["version"],
                        candidate["block_id"],
                        1 if candidate["tombstone"] else 0,
                        1 if candidate["included"] else 0,
                        candidate["reason_code"],
                        candidate["reason"],
                    ),
                )

            for block in request.get("block_accounts", []):
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO block_accounts(
                        run_id, request_id, ordinal, block_id, sample_id, version, segment_id,
                        copy_role, status, classification, check_result, checksum_ok,
                        registered_sha256, actual_sha256, selected, replacement_block_id,
                        primary_block_id, decoded_key_count, decoded_bytes, detail_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        request["request_id"],
                        request.get("ordinal", 0),
                        block["block_id"],
                        block.get("sample_id"),
                        block.get("version"),
                        block.get("segment_id"),
                        block.get("copy_role"),
                        block.get("status"),
                        block.get("classification"),
                        block.get("check_result"),
                        1 if block.get("checksum_ok") else 0,
                        block.get("registered_sha256"),
                        block.get("actual_sha256"),
                        1 if block.get("selected") else 0,
                        block.get("replacement_block_id"),
                        block.get("primary_block_id"),
                        block.get("decoded_key_count", 0),
                        block.get("decoded_bytes", 0),
                        self._dumps(
                            {
                                key: value
                                for key, value in block.items()
                                if key
                                not in {
                                    "block_id",
                                    "sample_id",
                                    "version",
                                    "segment_id",
                                    "copy_role",
                                    "status",
                                    "classification",
                                    "check_result",
                                    "checksum_ok",
                                    "registered_sha256",
                                    "actual_sha256",
                                    "selected",
                                    "replacement_block_id",
                                    "primary_block_id",
                                    "decoded_key_count",
                                    "decoded_bytes",
                                }
                            }
                        ),
                    ),
                )

            for interval in request.get("unreadable_intervals", []):
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO unreadable_intervals(
                        run_id, request_id, ordinal, interval_index, interval_id, start_key,
                        end_key, key_count, reason_code, subreason, selected_version,
                        source_block_ids_json, source_segment_id, reason
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        request["request_id"],
                        request.get("ordinal", 0),
                        interval["interval_index"],
                        interval["interval_id"],
                        interval["start_key"],
                        interval["end_key"],
                        interval["key_count"],
                        interval["reason_code"],
                        interval["subreason"],
                        interval.get("selected_version"),
                        self._dumps(interval.get("source_block_ids", [])),
                        interval.get("source_segment_id"),
                        interval["reason"],
                    ),
                )

            for item in request.get("results", []):
                self.conn.execute(
                    """
                    INSERT OR REPLACE INTO result_items(
                        run_id, request_id, ordinal, wavelength_key, sample_id, version,
                        primary_block_id, source_block_id, replica_used,
                        encoded_fragment_bytes, value_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        request["request_id"],
                        request.get("ordinal", 0),
                        item["wavelength_key"],
                        item["sample_id"],
                        item.get("version"),
                        item.get("primary_block_id"),
                        item["source_block_id"],
                        1 if item.get("replica_used") else 0,
                        item.get("encoded_fragment_bytes", 0),
                        self._dumps(item["value"]),
                    ),
                )

        self.conn.commit()

    def write_comparison(self, comparison: dict[str, Any]) -> None:
        run_id = comparison["run_id"]
        stats = comparison["attribution_stats"]
        totals = comparison["totals"]
        self.conn.execute(
            """
            INSERT INTO comparison_runs(
                run_id, schema_version, total_compared_keys, match_count, difference_count,
                coverage_observation_count, attribution_stats_json, report_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                schema_version=excluded.schema_version,
                total_compared_keys=excluded.total_compared_keys,
                match_count=excluded.match_count,
                difference_count=excluded.difference_count,
                coverage_observation_count=excluded.coverage_observation_count,
                attribution_stats_json=excluded.attribution_stats_json,
                report_json=excluded.report_json
            """,
            (
                run_id,
                comparison.get("schema", "spectral-range-comparison/v1"),
                totals["compared_keys"],
                totals["matched_keys"],
                totals["difference_count"],
                totals["coverage_observation_count"],
                self._dumps(stats),
                self._dumps(comparison),
            ),
        )
        self.conn.execute("DELETE FROM comparison_diffs WHERE run_id = ?", (run_id,))
        for diff in comparison.get("differences", []):
            self.conn.execute(
                """
                INSERT OR REPLACE INTO comparison_diffs(
                    run_id, request_id, ordinal, wavelength_key, diff_type,
                    attribution_code, source_block_id, expected_json, actual_json, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    diff["request_id"],
                    diff.get("ordinal", 0),
                    diff["wavelength_key"],
                    diff["diff_type"],
                    diff["attribution_code"],
                    diff.get("source_block_id"),
                    self._dumps(diff.get("expected_value")) if "expected_value" in diff else None,
                    self._dumps(diff.get("actual_value")) if "actual_value" in diff else None,
                    diff["detail"],
                ),
            )
        self.conn.commit()

    def query(self, sql: str, parameters: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        cursor = self.conn.execute(sql, parameters)
        return [dict(row) for row in cursor.fetchall()]

    def list_tables(self) -> list[str]:
        rows = self.query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
        return [row["name"] for row in rows]
