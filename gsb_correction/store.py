"""SQLite persistence for page checkpoints, acceptance records, and switches."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _load_json(value: str | None) -> Any:
    if value is None:
        return None
    return json.loads(value)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS batch_meta (
    batch_id TEXT PRIMARY KEY,
    volume_id TEXT NOT NULL,
    seed INTEGER NOT NULL,
    budget_mb REAL NOT NULL,
    runtime_overhead_mb REAL NOT NULL,
    manifest_hash TEXT NOT NULL,
    models_hash TEXT NOT NULL,
    batch_json TEXT NOT NULL,
    models_json TEXT NOT NULL,
    initial_draft_version TEXT NOT NULL,
    initial_target_version TEXT NOT NULL,
    current_draft_version TEXT NOT NULL,
    current_target_version TEXT NOT NULL,
    selection_policy TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pages (
    batch_id TEXT NOT NULL,
    page_order INTEGER NOT NULL,
    page_id TEXT NOT NULL,
    initial_status TEXT NOT NULL,
    source_lines_json TEXT NOT NULL,
    line_token_counts_json TEXT NOT NULL,
    max_new_tokens INTEGER NOT NULL,
    expected_final_status TEXT NOT NULL,
    truth_lines_json TEXT NOT NULL,
    truth_text TEXT NOT NULL,
    PRIMARY KEY (batch_id, page_order)
);

CREATE TABLE IF NOT EXISTS page_runs (
    batch_id TEXT NOT NULL,
    page_order INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    page_id TEXT NOT NULL,
    status TEXT NOT NULL,
    draft_version TEXT NOT NULL,
    target_version TEXT NOT NULL,
    accepted_tokens_json TEXT NOT NULL,
    accepted_text TEXT NOT NULL,
    accepted_count INTEGER NOT NULL,
    round_index INTEGER NOT NULL,
    round_state_json TEXT NOT NULL DEFAULT '{}',
    max_tokens INTEGER NOT NULL,
    end_reason TEXT,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    PRIMARY KEY (batch_id, page_order, attempt)
);

CREATE TABLE IF NOT EXISTS accept_records (
    batch_id TEXT NOT NULL,
    page_order INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    page_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    round_index INTEGER NOT NULL,
    draft_version TEXT NOT NULL,
    target_version TEXT NOT NULL,
    draft_token TEXT NOT NULL,
    target_token TEXT NOT NULL,
    accepted INTEGER NOT NULL,
    distributions_equal INTEGER NOT NULL,
    metric TEXT NOT NULL,
    divergence REAL NOT NULL,
    acceptance_threshold REAL NOT NULL,
    basis TEXT NOT NULL,
    low_confidence INTEGER NOT NULL,
    draft_distribution_json TEXT NOT NULL,
    target_distribution_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, page_order, attempt, position)
);

CREATE TABLE IF NOT EXISTS fallback_segments (
    batch_id TEXT NOT NULL,
    page_order INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    segment_index INTEGER NOT NULL,
    position INTEGER NOT NULL,
    round_index INTEGER NOT NULL,
    discarded_count INTEGER NOT NULL,
    discarded_tokens_json TEXT NOT NULL,
    resampled_token TEXT NOT NULL,
    continuation_tokens_json TEXT NOT NULL,
    reason TEXT NOT NULL,
    PRIMARY KEY (batch_id, page_order, attempt, segment_index)
);

CREATE TABLE IF NOT EXISTS switch_ledger (
    batch_id TEXT NOT NULL,
    event_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    after_page_order INTEGER NOT NULL,
    from_draft_version TEXT NOT NULL,
    from_target_version TEXT NOT NULL,
    to_draft_version TEXT NOT NULL,
    to_target_version TEXT NOT NULL,
    inflight_page_order INTEGER,
    inflight_disposition TEXT NOT NULL,
    status TEXT NOT NULL,
    rejection_reason TEXT,
    sequence_contiguous INTEGER NOT NULL,
    cross_version_mixed INTEGER NOT NULL,
    resulting_next_page_order INTEGER,
    detail_json TEXT NOT NULL,
    applied_at TEXT NOT NULL,
    PRIMARY KEY (batch_id, event_id)
);

CREATE TABLE IF NOT EXISTS batch_progress (
    batch_id TEXT PRIMARY KEY,
    last_completed_page_order INTEGER NOT NULL,
    next_page_order INTEGER,
    current_draft_version TEXT NOT NULL,
    current_target_version TEXT NOT NULL,
    processed_pages_json TEXT NOT NULL,
    unprocessed_pages_json TEXT NOT NULL,
    aborted_pages_json TEXT NOT NULL,
    skipped_pages_json TEXT NOT NULL,
    in_progress_page_json TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_page_runs_status
    ON page_runs(batch_id, page_order, status);
CREATE INDEX IF NOT EXISTS idx_accept_versions
    ON accept_records(batch_id, page_order, attempt, draft_version, target_version);
"""


class StateStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self._create_schema()

    def _create_schema(self) -> None:
        with self.conn:
            self.conn.executescript(SCHEMA_SQL)
            columns = {
                row["name"]
                for row in self.conn.execute("PRAGMA table_info(page_runs)").fetchall()
            }
            if "round_state_json" not in columns:
                self.conn.execute(
                    "ALTER TABLE page_runs ADD COLUMN round_state_json TEXT NOT NULL DEFAULT '{}'"
                )

    def close(self) -> None:
        self.conn.close()

    def initialize_batch(
        self,
        batch: dict[str, Any],
        models: dict[str, Any],
        manifest_hash: str,
        models_hash: str,
        initial_pair: dict[str, Any],
    ) -> bool:
        batch_id = str(batch["batch_id"])
        existing = self.conn.execute(
            "SELECT manifest_hash, models_hash FROM batch_meta WHERE batch_id = ?",
            (batch_id,),
        ).fetchone()
        if existing is not None:
            if existing["manifest_hash"] != manifest_hash or existing["models_hash"] != models_hash:
                raise ValueError(
                    f"batch {batch_id} already exists with a different manifest or model declaration"
                )
            return False

        truth_pages = batch.get("truth", {}).get("pages", {})
        timestamp = _now()
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO batch_meta (
                    batch_id, volume_id, seed, budget_mb, runtime_overhead_mb,
                    manifest_hash, models_hash, batch_json, models_json,
                    initial_draft_version, initial_target_version,
                    current_draft_version, current_target_version,
                    selection_policy, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    batch["volume_id"],
                    int(batch["seed"]),
                    float(models["budget_mb"]),
                    float(models.get("runtime_overhead_mb", 0.0)),
                    manifest_hash,
                    models_hash,
                    _json(batch),
                    _json(models),
                    initial_pair["draft_version"],
                    initial_pair["target_version"],
                    initial_pair["draft_version"],
                    initial_pair["target_version"],
                    str(models.get("selection_policy", "declaration_order")),
                    timestamp,
                    timestamp,
                ),
            )
            for page in batch["pages"]:
                truth = truth_pages.get(str(page["page_order"]), {})
                truth_lines = list(truth.get("corrected_lines", []))
                self.conn.execute(
                    """
                    INSERT INTO pages (
                        batch_id, page_order, page_id, initial_status,
                        source_lines_json, line_token_counts_json, max_new_tokens,
                        expected_final_status, truth_lines_json, truth_text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        int(page["page_order"]),
                        page["page_id"],
                        page["status"],
                        _json(page["derived_lines"]),
                        _json(page["line_token_counts"]),
                        int(page["max_new_tokens"]),
                        truth.get("expected_final_status", page["status"]),
                        _json(truth_lines),
                        str(truth.get("corrected_text", "")),
                    ),
                )
        return True

    def get_meta(self, batch_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM batch_meta WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"unknown batch: {batch_id}")
        return dict(row)

    def list_batch_ids(self) -> list[str]:
        return [
            row["batch_id"]
            for row in self.conn.execute(
                "SELECT batch_id FROM batch_meta ORDER BY created_at, batch_id"
            ).fetchall()
        ]

    def get_pages(self, batch_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM pages WHERE batch_id = ? ORDER BY page_order", (batch_id,)
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["source_lines"] = _load_json(item.pop("source_lines_json"))
            item["line_token_counts"] = _load_json(item.pop("line_token_counts_json"))
            item["truth_lines"] = _load_json(item.pop("truth_lines_json"))
            result.append(item)
        return result

    def latest_run(self, batch_id: str, page_order: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT * FROM page_runs
            WHERE batch_id = ? AND page_order = ? AND status != 'superseded'
            ORDER BY attempt DESC LIMIT 1
            """,
            (batch_id, page_order),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["accepted_tokens"] = _load_json(result.pop("accepted_tokens_json"))
        result["round_state"] = _load_json(result.pop("round_state_json"))
        return result

    def get_run(self, batch_id: str, page_order: int, attempt: int) -> dict[str, Any] | None:
        row = self.conn.execute(
            """
            SELECT * FROM page_runs
            WHERE batch_id = ? AND page_order = ? AND attempt = ?
            """,
            (batch_id, page_order, attempt),
        ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["accepted_tokens"] = _load_json(result.pop("accepted_tokens_json"))
        result["round_state"] = _load_json(result.pop("round_state_json"))
        return result

    def max_attempt(self, batch_id: str, page_order: int) -> int:
        row = self.conn.execute(
            """
            SELECT COALESCE(MAX(attempt), 0) AS value
            FROM page_runs WHERE batch_id = ? AND page_order = ?
            """,
            (batch_id, page_order),
        ).fetchone()
        return int(row["value"])

    def start_run(
        self,
        batch_id: str,
        page: dict[str, Any],
        draft_version: str,
        target_version: str,
        max_tokens: int,
        status: str = "in_progress",
        end_reason: str | None = None,
    ) -> dict[str, Any]:
        attempt = self.max_attempt(batch_id, int(page["page_order"])) + 1
        timestamp = _now()
        completed_at = timestamp if status != "in_progress" else None
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO page_runs (
                    batch_id, page_order, attempt, page_id, status,
                    draft_version, target_version, accepted_tokens_json,
                    accepted_text, accepted_count, round_index, round_state_json,
                    max_tokens,
                    end_reason, started_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    int(page["page_order"]),
                    attempt,
                    page["page_id"],
                    status,
                    draft_version,
                    target_version,
                    "[]",
                    "",
                    0,
                    0,
                    "{}",
                    max_tokens,
                    end_reason,
                    timestamp,
                    completed_at,
                ),
            )
        run = self.get_run(batch_id, int(page["page_order"]), attempt)
        if run is None:
            raise RuntimeError("new page run could not be read back")
        return run

    def checkpoint_accept(
        self,
        batch_id: str,
        page_order: int,
        attempt: int,
        record: dict[str, Any],
        accepted_tokens: list[str],
        round_index: int,
        round_state: dict[str, Any],
    ) -> None:
        with self.conn:
            self._insert_accept_record(batch_id, page_order, attempt, record)
            self.conn.execute(
                """
                UPDATE page_runs SET
                    accepted_tokens_json = ?, accepted_text = ?,
                    accepted_count = ?, round_index = ?, round_state_json = ?
                WHERE batch_id = ? AND page_order = ? AND attempt = ?
                """,
                (
                    _json(accepted_tokens),
                    "".join(accepted_tokens),
                    len(accepted_tokens),
                    int(round_index),
                    _json(round_state),
                    batch_id,
                    page_order,
                    attempt,
                ),
            )

    def checkpoint_rejection(
        self,
        batch_id: str,
        page_order: int,
        attempt: int,
        record: dict[str, Any],
        accepted_tokens: list[str],
        round_index: int,
        round_state: dict[str, Any],
        fallback: dict[str, Any],
    ) -> None:
        segment_index = int(
            self.conn.execute(
                """
                SELECT COALESCE(MAX(segment_index), -1) + 1 AS value
                FROM fallback_segments
                WHERE batch_id = ? AND page_order = ? AND attempt = ?
                """,
                (batch_id, page_order, attempt),
            ).fetchone()["value"]
        )
        with self.conn:
            self._insert_accept_record(batch_id, page_order, attempt, record)
            self.conn.execute(
                """
                INSERT INTO fallback_segments (
                    batch_id, page_order, attempt, segment_index, position,
                    round_index, discarded_count, discarded_tokens_json,
                    resampled_token, continuation_tokens_json, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    page_order,
                    attempt,
                    segment_index,
                    int(fallback["position"]),
                    int(fallback["round_index"]),
                    int(fallback["discarded_count"]),
                    _json(fallback["discarded_tokens"]),
                    fallback["resampled_token"],
                    "[]",
                    fallback["reason"],
                ),
            )
            self.conn.execute(
                """
                UPDATE page_runs SET
                    accepted_tokens_json = ?, accepted_text = ?,
                    accepted_count = ?, round_index = ?, round_state_json = ?
                WHERE batch_id = ? AND page_order = ? AND attempt = ?
                """,
                (
                    _json(accepted_tokens),
                    "".join(accepted_tokens),
                    len(accepted_tokens),
                    int(round_index),
                    _json(round_state),
                    batch_id,
                    page_order,
                    attempt,
                ),
            )

    def set_round_state(
        self,
        batch_id: str,
        page_order: int,
        attempt: int,
        round_state: dict[str, Any],
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                UPDATE page_runs SET round_state_json = ?
                WHERE batch_id = ? AND page_order = ? AND attempt = ?
                """,
                (_json(round_state), batch_id, page_order, attempt),
            )

    def _insert_accept_record(
        self, batch_id: str, page_order: int, attempt: int, record: dict[str, Any]
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO accept_records (
                batch_id, page_order, attempt, page_id, position, round_index,
                draft_version, target_version, draft_token, target_token,
                accepted, distributions_equal, metric, divergence,
                acceptance_threshold, basis, low_confidence,
                draft_distribution_json, target_distribution_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                page_order,
                attempt,
                record["page_id"],
                int(record["position"]),
                int(record["round_index"]),
                record["draft_version"],
                record["target_version"],
                record["draft_token"],
                record["target_token"],
                1 if record["accepted"] else 0,
                1 if record["distributions_equal"] else 0,
                record["metric"],
                float(record["divergence"]),
                float(record["acceptance_threshold"]),
                record["basis"],
                1 if record["low_confidence"] else 0,
                _json(record["draft_distribution"]),
                _json(record["target_distribution"]),
            ),
        )

    def finish_run(
        self,
        batch_id: str,
        page_order: int,
        attempt: int,
        status: str,
        end_reason: str,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                UPDATE page_runs SET status = ?, end_reason = ?, completed_at = ?
                WHERE batch_id = ? AND page_order = ? AND attempt = ?
                """,
                (status, end_reason, _now(), batch_id, page_order, attempt),
            )

    def supersede_run(self, batch_id: str, page_order: int, attempt: int) -> None:
        with self.conn:
            self.conn.execute(
                """
                UPDATE page_runs SET status = 'superseded', completed_at = ?
                WHERE batch_id = ? AND page_order = ? AND attempt = ?
                """,
                (_now(), batch_id, page_order, attempt),
            )

    def accept_records(self, batch_id: str, page_order: int, attempt: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM accept_records
            WHERE batch_id = ? AND page_order = ? AND attempt = ?
            ORDER BY position
            """,
            (batch_id, page_order, attempt),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["accepted"] = bool(item["accepted"])
            item["distributions_equal"] = bool(item["distributions_equal"])
            item["low_confidence"] = bool(item["low_confidence"])
            item["draft_distribution"] = _load_json(item.pop("draft_distribution_json"))
            item["target_distribution"] = _load_json(item.pop("target_distribution_json"))
            result.append(item)
        return result

    def fallback_segments(self, batch_id: str, page_order: int, attempt: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM fallback_segments
            WHERE batch_id = ? AND page_order = ? AND attempt = ?
            ORDER BY segment_index
            """,
            (batch_id, page_order, attempt),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["discarded_tokens"] = _load_json(item.pop("discarded_tokens_json"))
            item["continuation_tokens"] = _load_json(item.pop("continuation_tokens_json"))
            result.append(item)
        return result

    def set_fallback_continuations(
        self,
        batch_id: str,
        page_order: int,
        attempt: int,
        continuations: dict[int, list[str]],
    ) -> None:
        with self.conn:
            for segment_index, tokens in continuations.items():
                self.conn.execute(
                    """
                    UPDATE fallback_segments SET continuation_tokens_json = ?
                    WHERE batch_id = ? AND page_order = ? AND attempt = ?
                        AND segment_index = ?
                    """,
                    (
                        _json(tokens),
                        batch_id,
                        page_order,
                        attempt,
                        int(segment_index),
                    ),
                )

    def applied_switch_ids(self, batch_id: str) -> set[str]:
        return {
            row["event_id"]
            for row in self.conn.execute(
                "SELECT event_id FROM switch_ledger WHERE batch_id = ?", (batch_id,)
            ).fetchall()
        }

    def apply_switch(
        self,
        batch_id: str,
        ledger: dict[str, Any],
        new_pair: dict[str, Any] | None = None,
        supersede: tuple[int, int] | None = None,
    ) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO switch_ledger (
                    batch_id, event_id, sequence, after_page_order,
                    from_draft_version, from_target_version,
                    to_draft_version, to_target_version,
                    inflight_page_order, inflight_disposition,
                    status, rejection_reason, sequence_contiguous,
                    cross_version_mixed, resulting_next_page_order,
                    detail_json, applied_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    ledger["event_id"],
                    int(ledger.get("sequence", 0)),
                    int(ledger["after_page_order"]),
                    ledger["from_draft_version"],
                    ledger["from_target_version"],
                    ledger["to_draft_version"],
                    ledger["to_target_version"],
                    ledger.get("inflight_page_order"),
                    ledger["inflight_disposition"],
                    ledger["status"],
                    ledger.get("rejection_reason"),
                    1 if ledger["sequence_contiguous"] else 0,
                    1 if ledger["cross_version_mixed"] else 0,
                    ledger.get("resulting_next_page_order"),
                    _json(ledger.get("detail", {})),
                    _now(),
                ),
            )
            if new_pair is not None:
                self.conn.execute(
                    """
                    UPDATE batch_meta SET
                        current_draft_version = ?, current_target_version = ?,
                        updated_at = ?
                    WHERE batch_id = ?
                    """,
                    (
                        new_pair["draft_version"],
                        new_pair["target_version"],
                        _now(),
                        batch_id,
                    ),
                )
            if supersede is not None:
                page_order, attempt = supersede
                self.conn.execute(
                    """
                    UPDATE page_runs SET status = 'superseded', completed_at = ?
                    WHERE batch_id = ? AND page_order = ? AND attempt = ?
                    """,
                    (_now(), batch_id, page_order, attempt),
                )

    def switch_ledger(self, batch_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM switch_ledger WHERE batch_id = ?
            ORDER BY sequence, event_id
            """,
            (batch_id,),
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["sequence_contiguous"] = bool(item["sequence_contiguous"])
            item["cross_version_mixed"] = bool(item["cross_version_mixed"])
            item["detail"] = _load_json(item.pop("detail_json"))
            item.pop("applied_at", None)
            result.append(item)
        return result

    def cross_version_mixed(self, batch_id: str) -> bool:
        row = self.conn.execute(
            """
            SELECT COUNT(*) AS value
            FROM accept_records a
            JOIN page_runs r
              ON r.batch_id = a.batch_id
             AND r.page_order = a.page_order
             AND r.attempt = a.attempt
            WHERE a.batch_id = ?
              AND r.status IN ('completed', 'in_progress')
              AND (
                  a.draft_version != r.draft_version
                  OR a.target_version != r.target_version
              )
            """,
            (batch_id,),
        ).fetchone()
        return int(row["value"]) != 0

    def save_progress(self, batch_id: str, progress: dict[str, Any], current_pair: dict[str, str]) -> None:
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO batch_progress (
                    batch_id, last_completed_page_order, next_page_order,
                    current_draft_version, current_target_version,
                    processed_pages_json, unprocessed_pages_json,
                    aborted_pages_json, skipped_pages_json,
                    in_progress_page_json, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    last_completed_page_order = excluded.last_completed_page_order,
                    next_page_order = excluded.next_page_order,
                    current_draft_version = excluded.current_draft_version,
                    current_target_version = excluded.current_target_version,
                    processed_pages_json = excluded.processed_pages_json,
                    unprocessed_pages_json = excluded.unprocessed_pages_json,
                    aborted_pages_json = excluded.aborted_pages_json,
                    skipped_pages_json = excluded.skipped_pages_json,
                    in_progress_page_json = excluded.in_progress_page_json,
                    updated_at = excluded.updated_at
                """,
                (
                    batch_id,
                    int(progress["last_completed_page_order"]),
                    progress.get("next_page_order"),
                    current_pair["draft_version"],
                    current_pair["target_version"],
                    _json(progress["processed_pages"]),
                    _json(progress["unprocessed_pages"]),
                    _json(progress["aborted_pages"]),
                    _json(progress["skipped_pages"]),
                    _json(progress.get("in_progress_page")),
                    _now(),
                ),
            )

    def get_progress(self, batch_id: str) -> dict[str, Any]:
        row = self.conn.execute(
            "SELECT * FROM batch_progress WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise KeyError(f"no progress persisted for batch: {batch_id}")
        item = dict(row)
        item["processed_pages"] = _load_json(item.pop("processed_pages_json"))
        item["unprocessed_pages"] = _load_json(item.pop("unprocessed_pages_json"))
        item["aborted_pages"] = _load_json(item.pop("aborted_pages_json"))
        item["skipped_pages"] = _load_json(item.pop("skipped_pages_json"))
        item["in_progress_page"] = _load_json(item.pop("in_progress_page_json"))
        return item

