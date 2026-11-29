"""SQLite-backed page relocation, redirect replay, checkpoint, and verification."""

from __future__ import annotations

import os
import shutil
import sqlite3
from collections import defaultdict
from typing import Any, Iterable

from .common import (
    FORMAT_VERSION,
    KernelError,
    atomic_write_json,
    atomic_write_jsonl,
    build_archive_plan,
    build_relocation_design,
    canonical_json,
    canonical_bytes,
    layout_snapshot,
    load_json,
    load_jsonl,
    record_content_hash,
    record_key,
    sha256_file,
    sha256_value,
    validate_page_samples,
)
from .generator import read_inputs


SCHEMA_VERSION = 1


def _json_load(text: str | None, default: Any = None) -> Any:
    if text is None:
        return default
    return __import__("json").loads(text)


def _object_key(row: dict[str, Any]) -> tuple[str, str, str, str]:
    return (
        str(row.get("store_id", "")),
        str(row.get("order_id", "")),
        str(row.get("item_id", "")),
        str(row.get("payment_id", "")),
    )


def _row_location_text(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "page_no": int(row["page_no"]),
        "slot_no": int(row["slot_no"]),
        "location_kind": str(row["location_kind"]),
    }


class ArchiveKernel:
    """The local kernel state machine.

    All durable state is in SQLite. The checkpoint is an atomically replaced
    JSON file whose digest binds the page move set, completed batch, next page,
    and last replayed commit sequence.
    """

    def __init__(
        self,
        data_dir: str,
        state_dir: str,
        archive_dir: str,
        reports_dir: str,
    ) -> None:
        self.data_dir = os.path.abspath(data_dir)
        self.state_dir = os.path.abspath(state_dir)
        self.archive_dir = os.path.abspath(archive_dir)
        self.reports_dir = os.path.abspath(reports_dir)
        self.state_db_path = os.path.join(self.state_dir, "kernel.sqlite3")
        self.archive_db_path = os.path.join(self.archive_dir, "archive.sqlite3")
        self.checkpoint_dir = os.path.join(self.state_dir, "checkpoints")
        self.checkpoint_path = os.path.join(self.checkpoint_dir, "checkpoint.json")
        self.conn: sqlite3.Connection | None = None
        self.manifest: dict[str, Any] = {}
        self.records: list[dict[str, Any]] = []
        self.sample: dict[str, Any] = {}
        self.events: list[dict[str, Any]] = []
        self.plan: dict[str, Any] = {}
        self.design: dict[str, Any] = {}
        self.initial_pages: dict[str, dict[str, Any]] = {}
        self.initial_locations: dict[str, dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # Lifecycle and schema
    # ------------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:
        if self.conn is not None:
            return self.conn
        os.makedirs(self.state_dir, exist_ok=True)
        os.makedirs(self.archive_dir, exist_ok=True)
        os.makedirs(self.reports_dir, exist_ok=True)
        os.makedirs(self.checkpoint_dir, exist_ok=True)
        conn = sqlite3.connect(self.state_db_path, timeout=30, isolation_level="DEFERRED")
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("ATTACH DATABASE ? AS archive_db", (self.archive_db_path,))
        self.conn = conn
        return conn

    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.execute("PRAGMA archive_db.wal_checkpoint(FULL)")
            except sqlite3.DatabaseError:
                pass
            self.conn.close()
            self.conn = None

    def _schema_exists(self) -> bool:
        conn = self._connect()
        row = conn.execute(
            "SELECT name FROM main.sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        return row is not None

    def _create_schema(self, reset_archive_rows: bool) -> None:
        conn = self._connect()
        with conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS pages (
                    page_no INTEGER PRIMARY KEY,
                    kind TEXT NOT NULL,
                    status TEXT NOT NULL,
                    batch_min INTEGER,
                    batch_max INTEGER,
                    capacity_rows INTEGER NOT NULL,
                    page_size_bytes INTEGER NOT NULL,
                    used_bytes INTEGER NOT NULL DEFAULT 0,
                    dead_bytes INTEGER NOT NULL DEFAULT 0,
                    free_bytes INTEGER NOT NULL DEFAULT 0,
                    slots_json TEXT NOT NULL DEFAULT '[]',
                    moved_batch INTEGER,
                    source_page INTEGER
                );
                CREATE TABLE IF NOT EXISTS rows (
                    row_key TEXT PRIMARY KEY,
                    table_name TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    order_id TEXT,
                    store_id TEXT,
                    item_id TEXT,
                    payment_id TEXT,
                    batch INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    record_hash TEXT NOT NULL,
                    origin_page INTEGER NOT NULL,
                    origin_slot INTEGER NOT NULL,
                    page_no INTEGER NOT NULL,
                    slot_no INTEGER NOT NULL,
                    location_kind TEXT NOT NULL DEFAULT 'active',
                    archived INTEGER NOT NULL DEFAULT 0,
                    moved_batch INTEGER,
                    chain_id TEXT,
                    state TEXT NOT NULL DEFAULT 'live'
                );
                CREATE INDEX IF NOT EXISTS idx_rows_location ON rows(page_no, slot_no);
                CREATE INDEX IF NOT EXISTS idx_rows_order ON rows(store_id, order_id);
                CREATE TABLE IF NOT EXISTS redirects (
                    redirect_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chain_id TEXT NOT NULL,
                    row_key TEXT NOT NULL,
                    hop_no INTEGER NOT NULL,
                    source_page INTEGER NOT NULL,
                    source_slot INTEGER NOT NULL,
                    target_page INTEGER NOT NULL,
                    target_slot INTEGER NOT NULL,
                    write_type TEXT NOT NULL,
                    batch_id INTEGER,
                    event_seq INTEGER,
                    created_by TEXT NOT NULL,
                    terminal INTEGER NOT NULL DEFAULT 0,
                    UNIQUE(row_key, hop_no)
                );
                CREATE INDEX IF NOT EXISTS idx_redirect_source
                    ON redirects(row_key, source_page, source_slot);
                CREATE TABLE IF NOT EXISTS write_redirects (
                    write_redirect_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    event_seq INTEGER NOT NULL,
                    row_key TEXT NOT NULL,
                    write_type TEXT NOT NULL,
                    source_page INTEGER NOT NULL,
                    source_slot INTEGER NOT NULL,
                    target_page INTEGER NOT NULL,
                    target_slot INTEGER NOT NULL,
                    chain_id TEXT,
                    hops_json TEXT NOT NULL,
                    UNIQUE(event_seq, row_key)
                );
                CREATE TABLE IF NOT EXISTS page_moves (
                    move_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    batch_id INTEGER NOT NULL,
                    hop INTEGER NOT NULL,
                    source_page INTEGER NOT NULL,
                    target_page INTEGER,
                    target_pages_json TEXT NOT NULL,
                    row_count INTEGER NOT NULL,
                    page_kind TEXT NOT NULL,
                    UNIQUE(batch_id, hop, source_page)
                );
                CREATE TABLE IF NOT EXISTS batches (
                    batch_id INTEGER PRIMARY KEY,
                    status TEXT NOT NULL,
                    page_start INTEGER NOT NULL,
                    page_end INTEGER NOT NULL,
                    expected_reclaim_pages INTEGER NOT NULL,
                    actual_reclaim_pages INTEGER NOT NULL DEFAULT 0,
                    expected_reclaim_bytes INTEGER NOT NULL,
                    actual_reclaim_bytes INTEGER NOT NULL DEFAULT 0,
                    archive_row_count INTEGER NOT NULL DEFAULT 0,
                    completed_seq INTEGER,
                    account_json TEXT
                );
                CREATE TABLE IF NOT EXISTS replay_results (
                    seq INTEGER PRIMARY KEY,
                    event_id TEXT NOT NULL,
                    batch_id INTEGER NOT NULL,
                    write_type TEXT NOT NULL,
                    commit_status TEXT NOT NULL,
                    accepted INTEGER NOT NULL,
                    result_json TEXT NOT NULL
                );
                """
            )
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS archive_db.archive_rows (
                    row_key TEXT PRIMARY KEY,
                    table_name TEXT NOT NULL,
                    record_id TEXT NOT NULL,
                    order_id TEXT,
                    store_id TEXT,
                    item_id TEXT,
                    payment_id TEXT,
                    batch INTEGER NOT NULL,
                    payload TEXT NOT NULL,
                    payload_hash TEXT NOT NULL,
                    source_page INTEGER NOT NULL,
                    source_slot INTEGER NOT NULL,
                    archive_page INTEGER NOT NULL,
                    archive_slot INTEGER NOT NULL,
                    moved_batch INTEGER NOT NULL,
                    chain_id TEXT NOT NULL,
                    updated_seq INTEGER
                );
                CREATE INDEX IF NOT EXISTS archive_db.idx_archive_order
                    ON archive_rows(store_id, order_id, item_id);
                CREATE INDEX IF NOT EXISTS archive_db.idx_archive_batch
                    ON archive_rows(batch);
                CREATE TABLE IF NOT EXISTS archive_db.archive_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            if reset_archive_rows:
                conn.execute("DELETE FROM archive_db.archive_rows")
                conn.execute("DELETE FROM archive_db.archive_meta")

    def _set_meta(self, key: str, value: Any, *, commit: bool = False) -> None:
        conn = self._connect()
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, canonical_json(value)),
        )
        if commit:
            conn.commit()

    def _get_meta(self, key: str, default: Any = None) -> Any:
        conn = self._connect()
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        if row is None:
            return default
        return _json_load(row["value"], default)

    def _load_inputs(self) -> None:
        manifest, records, sample, events = read_inputs(self.data_dir)
        self.manifest = manifest
        self.records = records
        self.sample = sample
        self.events = sorted(events, key=lambda item: int(item["seq"]))
        if int(manifest["cutoff_batch"]) != int(sample["cutoff_batch"]):
            raise KernelError("cutoff_mismatch", "manifest and page sample cutoff differ")
        self.initial_pages, self.initial_locations = validate_page_samples(sample, records)
        self.plan = build_archive_plan(sample, cutoff_batch=int(manifest["cutoff_batch"]))
        self.design = build_relocation_design(self.plan, sample)
        if self.plan["plan_digest"] != manifest.get("plan_digest"):
            raise KernelError("plan_digest_mismatch", "recomputed plan differs from manifest")
        if self.design["design_digest"] != manifest.get("relocation_design_digest"):
            raise KernelError("design_digest_mismatch", "recomputed relocation design differs from manifest")
        self._validate_event_stream()

    def _validate_event_stream(self) -> None:
        seqs: list[int] = []
        previous_after_batch = -1
        for event in self.events:
            seq = int(event["seq"])
            seqs.append(seq)
            after_batch = int(event.get("after_batch", -1))
            if after_batch < 0:
                raise KernelError(
                    "invalid_event_batch",
                    f"event {seq} has invalid after_batch {after_batch}",
                    event_seq=seq,
                )
            if after_batch < previous_after_batch:
                raise KernelError(
                    "event_commit_order",
                    f"event {seq} goes backwards across batch boundary",
                    event_seq=seq,
                )
            previous_after_batch = after_batch
            if after_batch >= 1 and after_batch > int(self.plan["batch_count"]):
                raise KernelError(
                    "event_batch_out_of_range",
                    f"event {seq} references missing archive batch {after_batch}",
                    event_seq=seq,
                )
        if len(seqs) != len(set(seqs)):
            raise KernelError("duplicate_event_seq", "write event seq values are not unique")

    def initialize(self) -> bool:
        """Create or reopen state. Returns True when newly initialized."""

        self._load_inputs()
        self._connect()
        newly_created = not self._schema_exists()
        if not newly_created:
            stored_input = self._get_meta("input_digest")
            if stored_input != self.manifest["input_digest"]:
                raise KernelError(
                    "input_changed",
                    "state directory belongs to a different input manifest",
                )
            stored_plan = self._get_meta("plan")
            stored_design = self._get_meta("relocation_design")
            stored_sample = self._get_meta("page_sample")
            if stored_plan != self.plan:
                raise KernelError("state_plan_mismatch", "stored plan differs from input plan")
            if stored_design != self.design:
                raise KernelError("state_design_mismatch", "stored relocation design differs")
            if stored_sample != self.sample:
                raise KernelError("state_sample_mismatch", "stored page sample differs")
            if self._get_meta("initialized") is not True:
                raise KernelError("partial_state", "state database exists but is not initialized")
            return False

        self._create_schema(reset_archive_rows=True)
        with self.conn:
            assert self.conn is not None
            for key, page in sorted(self.initial_pages.items(), key=lambda item: int(item[0])):
                self.conn.execute(
                    """
                    INSERT INTO pages(
                        page_no, kind, status, batch_min, batch_max, capacity_rows,
                        page_size_bytes, used_bytes, dead_bytes, free_bytes,
                        slots_json, moved_batch, source_page
                    ) VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL)
                    """,
                    (
                        int(page["page_no"]),
                        "initial",
                        int(page["batch_min"]),
                        int(page["batch_max"]),
                        int(self.sample["page_capacity_rows"]),
                        int(self.sample["page_size_bytes"]),
                        int(page["used_bytes"]),
                        int(page["dead_bytes"]),
                        int(page["free_bytes"]),
                        canonical_json(page["slots"]),
                    ),
                )

            for page in self.design["archive_pages"]:
                slot_rows = page["slots"]
                page_size = int(self.sample["page_size_bytes"])
                used = 0
                batches: list[int] = []
                for slot in slot_rows:
                    key = str(slot["row_key"])
                    size = int(self.initial_locations[key]["row_bytes"])
                    used += size
                    batches.append(int(self.initial_locations[key]["batch"]))
                self.conn.execute(
                    """
                    INSERT INTO pages(
                        page_no, kind, status, batch_min, batch_max, capacity_rows,
                        page_size_bytes, used_bytes, dead_bytes, free_bytes,
                        slots_json, moved_batch, source_page
                    ) VALUES (?, 'archive', 'archive', ?, ?, ?, ?, ?, 0, ?, ?, NULL, NULL)
                    """,
                    (
                        int(page["page_no"]),
                        min(batches) if batches else None,
                        max(batches) if batches else None,
                        int(self.sample["page_capacity_rows"]),
                        page_size,
                        used,
                        page_size - used,
                        canonical_json(slot_rows),
                    ),
                )
            for page in self.design["staging_pages"]:
                self.conn.execute(
                    """
                    INSERT INTO pages(
                        page_no, kind, status, batch_min, batch_max, capacity_rows,
                        page_size_bytes, used_bytes, dead_bytes, free_bytes,
                        slots_json, moved_batch, source_page
                    ) VALUES (?, 'staging', 'transient', NULL, NULL, ?, ?, 0, 0, ?,
                              ?, NULL, ?)
                    """,
                    (
                        int(page["page_no"]),
                        int(self.sample["page_capacity_rows"]),
                        int(self.sample["page_size_bytes"]),
                        int(self.sample["page_size_bytes"]),
                        canonical_json(page["slots"]),
                        int(page["source_page"]),
                    ),
                )

            for record in self.records:
                key = record_key(record)
                location = self.initial_locations[key]
                payload_text = canonical_json(record)
                content_hash = record_content_hash(record)
                self.conn.execute(
                    """
                    INSERT INTO rows(
                        row_key, table_name, record_id, order_id, store_id, item_id,
                        payment_id, batch, payload, record_hash, origin_page, origin_slot,
                        page_no, slot_no, location_kind, archived, moved_batch, chain_id, state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0, NULL, NULL, 'live')
                    """,
                    (
                        key,
                        str(record["table_name"]),
                        str(record["record_id"]),
                        record.get("order_id"),
                        record.get("store_id"),
                        record.get("item_id"),
                        record.get("payment_id"),
                        int(record["batch"]),
                        payload_text,
                        content_hash,
                        int(location["page_no"]),
                        int(location["slot_no"]),
                        int(location["page_no"]),
                        int(location["slot_no"]),
                    ),
                )

            for batch in self.plan["batches"]:
                self.conn.execute(
                    """
                    INSERT INTO batches(
                        batch_id, status, page_start, page_end,
                        expected_reclaim_pages, expected_reclaim_bytes
                    ) VALUES (?, 'pending', ?, ?, ?, ?)
                    """,
                    (
                        int(batch["batch_id"]),
                        int(batch["page_start"]),
                        int(batch["page_end"]),
                        int(batch["expected_reclaim_pages"]),
                        int(batch["expected_reclaim_bytes"]),
                    ),
                )

            self._set_meta("schema_version", SCHEMA_VERSION)
            self._set_meta("initialized", True)
            self._set_meta("input_digest", self.manifest["input_digest"])
            self._set_meta("plan", self.plan, commit=False)
            self._set_meta("relocation_design", self.design, commit=False)
            self._set_meta("page_sample", self.sample, commit=False)

        self._write_baseline_reports()
        self._write_expected_reports()
        self._write_checkpoint(
            completed_batches=[],
            last_completed_batch=0,
            last_replayed_seq=0,
            accepted_events=0,
            rejected_events=0,
        )
        return True

    # ------------------------------------------------------------------
    # Stable reports and logical oracle
    # ------------------------------------------------------------------

    def _write_baseline_reports(self) -> None:
        pages = []
        page_mapping: dict[str, list[str]] = {}
        for page in sorted(self.sample["pages"], key=lambda item: int(item["page_no"])):
            page_no = int(page["page_no"])
            row_keys = [str(slot["row_key"]) for slot in page["slots"]]
            page_mapping[str(page_no)] = row_keys
            pages.append(
                {
                    "page_no": page_no,
                    "table_names": page["table_names"],
                    "batch_min": int(page["batch_min"]),
                    "batch_max": int(page["batch_max"]),
                    "row_count": int(page["row_count"]),
                    "used_bytes": int(page["used_bytes"]),
                    "live_bytes": int(page["live_bytes"]),
                    "dead_bytes": int(page["dead_bytes"]),
                    "free_bytes": int(page["free_bytes"]),
                    "occupancy_rate": float(page["occupancy_rate"]),
                    "slot_occupancy_rate": float(page["slot_occupancy_rate"]),
                    "fragmentation_rate": float(page["fragmentation_rate"]),
                    "reclaimable": bool(page["reclaimable"]),
                    "row_keys": row_keys,
                }
            )
        baseline = {
            "format_version": FORMAT_VERSION,
            "seed": self.manifest["seed"],
            "cutoff_batch": self.manifest["cutoff_batch"],
            "page_capacity_rows": self.sample["page_capacity_rows"],
            "page_size_bytes": self.sample["page_size_bytes"],
            "sample_digest": self.sample["sample_digest"],
            "initial_page_count": self.sample["initial_page_count"],
            "total_rows": self.sample["total_rows"],
            "total_used_bytes": self.sample["total_used_bytes"],
            "total_free_bytes": self.sample["total_free_bytes"],
            "slot_occupancy_rate": self.sample["slot_occupancy_rate"],
            "fragmentation_rate": self.sample["fragmentation_rate"],
            "pages": pages,
            "page_to_rows": page_mapping,
        }
        baseline["baseline_digest"] = sha256_value(baseline)
        atomic_write_json(os.path.join(self.reports_dir, "baseline_layout.json"), baseline)
        plan_report = dict(self.plan)
        plan_report["relocation_design"] = {
            "archive_base": self.design["archive_base"],
            "archive_page_count": self.design["archive_page_count"],
            "staging_base": self.design["staging_base"],
            "staging_page_count": self.design["staging_page_count"],
            "max_page_no": self.design["max_page_no"],
            "design_digest": self.design["design_digest"],
        }
        atomic_write_json(os.path.join(self.reports_dir, "plan.json"), plan_report)

        original_rows = []
        for record in sorted(self.records, key=lambda item: record_key(item)):
            key = record_key(record)
            location = self.initial_locations[key]
            original_rows.append(
                {
                    "row_key": key,
                    "table_name": record["table_name"],
                    "record_id": record["record_id"],
                    "store_id": record.get("store_id"),
                    "order_id": record.get("order_id"),
                    "item_id": record.get("item_id"),
                    "payment_id": record.get("payment_id"),
                    "batch": int(record["batch"]),
                    "page_no": int(location["page_no"]),
                    "slot_no": int(location["slot_no"]),
                    "content_hash": record_content_hash(record),
                    "payload": record,
                }
            )
        atomic_write_jsonl(os.path.join(self.reports_dir, "original_snapshot.jsonl"), original_rows)
        atomic_write_json(
            os.path.join(self.reports_dir, "original_snapshot_manifest.json"),
            {
                "row_count": len(original_rows),
                "snapshot_digest": sha256_value(
                    [
                        {
                            "row_key": row["row_key"],
                            "page_no": row["page_no"],
                            "slot_no": row["slot_no"],
                            "content_hash": row["content_hash"],
                        }
                        for row in original_rows
                    ]
                ),
                "sample_digest": self.sample["sample_digest"],
            },
        )

    def _build_expected_records(self) -> dict[str, dict[str, Any]]:
        expected: dict[str, dict[str, Any]] = {}
        origin: dict[str, tuple[int, int]] = {}
        for record in self.records:
            key = record_key(record)
            expected[key] = dict(record)
            location = self.initial_locations[key]
            origin[key] = (int(location["page_no"]), int(location["slot_no"]))
        touched: set[str] = set()
        for event in sorted(self.events, key=lambda item: int(item["seq"])):
            if event.get("commit_status") != "committed":
                continue
            key = str(event["row_key"])
            record_after = event.get("record_after")
            if not isinstance(record_after, dict):
                raise KernelError(
                    "missing_record_after",
                    f"committed event {event['seq']} has no record_after",
                    event_seq=int(event["seq"]),
                )
            if record_content_hash(record_after) != event.get("record_hash"):
                raise KernelError(
                    "event_record_hash_mismatch",
                    f"event {event['seq']} record hash does not match record_after",
                    event_seq=int(event["seq"]),
                )
            touched.add(key)
            expected[key] = dict(record_after)
        self._expected_touched = sorted(touched)
        return expected

    def _write_expected_reports(self) -> None:
        expected = self._build_expected_records()
        rows = []
        for key, record in sorted(expected.items()):
            rows.append(
                {
                    "row_key": key,
                    "table_name": record["table_name"],
                    "record_id": record["record_id"],
                    "store_id": record.get("store_id"),
                    "order_id": record.get("order_id"),
                    "item_id": record.get("item_id"),
                    "payment_id": record.get("payment_id"),
                    "batch": int(record["batch"]),
                    "content_hash": record_content_hash(record),
                    "payload": record,
                }
            )
        atomic_write_jsonl(os.path.join(self.reports_dir, "expected_snapshot.jsonl"), rows)
        atomic_write_json(
            os.path.join(self.reports_dir, "expected_snapshot_manifest.json"),
            {
                "row_count": len(rows),
                "expected_digest": sha256_value(
                    [
                        {"row_key": row["row_key"], "content_hash": row["content_hash"]}
                        for row in rows
                    ]
                ),
                "touched_row_count": len(self._expected_touched),
                "touched_rows": self._expected_touched,
                "source": "baseline + committed write events in commit sequence; independent of page redirects",
            },
        )

    # ------------------------------------------------------------------
    # Checkpoint and state consistency
    # ------------------------------------------------------------------

    def _completed_batch_ids(self) -> list[int]:
        conn = self._connect()
        rows = conn.execute(
            "SELECT batch_id FROM batches WHERE status='completed' ORDER BY batch_id"
        ).fetchall()
        return [int(row["batch_id"]) for row in rows]

    def _moved_page_ledger(self, batch_ids: Iterable[int] | None = None) -> dict[str, Any]:
        conn = self._connect()
        if batch_ids is None:
            batch_ids = self._completed_batch_ids()
        batch_list = list(batch_ids)
        if not batch_list:
            return {"source_pages": [], "staging_pages": [], "moves": []}
        placeholders = ",".join("?" for _ in batch_list)
        rows = conn.execute(
            f"SELECT * FROM page_moves WHERE batch_id IN ({placeholders}) ORDER BY batch_id, hop, source_page",
            batch_list,
        ).fetchall()
        source_pages = sorted(
            int(row["source_page"])
            for row in rows
            if row["page_kind"] == "initial_to_staging"
        )
        staging_pages = sorted(
            int(row["source_page"])
            for row in rows
            if row["page_kind"] == "staging_to_archive"
        )
        return {
            "source_pages": source_pages,
            "staging_pages": staging_pages,
            "moves": [dict(row) for row in rows],
        }

    def _plan_pages(self) -> list[int]:
        return [
            int(page_no)
            for batch in self.plan["batches"]
            for page_no in batch["page_numbers"]
        ]

    def _next_pending_page(self, moved_pages: Iterable[int]) -> int | None:
        moved = set(int(page_no) for page_no in moved_pages)
        for page_no in self._plan_pages():
            if page_no not in moved:
                return page_no
        return None

    def _state_digest(self) -> str:
        conn = self._connect()
        row_entries = [
            {
                "row_key": row["row_key"],
                "page_no": int(row["page_no"]),
                "slot_no": int(row["slot_no"]),
                "record_hash": row["record_hash"],
                "location_kind": row["location_kind"],
                "archived": int(row["archived"]),
                "moved_batch": row["moved_batch"],
                "chain_id": row["chain_id"],
            }
            for row in conn.execute(
                "SELECT * FROM rows ORDER BY row_key"
            ).fetchall()
        ]
        page_entries = [
            {
                "page_no": int(row["page_no"]),
                "kind": row["kind"],
                "status": row["status"],
                "moved_batch": row["moved_batch"],
            }
            for row in conn.execute(
                "SELECT * FROM pages ORDER BY page_no"
            ).fetchall()
        ]
        completed = self._completed_batch_ids()
        return sha256_value(
            {
                "rows": row_entries,
                "pages": page_entries,
                "completed_batches": completed,
            }
        )

    def _write_checkpoint(
        self,
        *,
        completed_batches: list[int],
        last_completed_batch: int,
        last_replayed_seq: int,
        accepted_events: int | None = None,
        rejected_events: int | None = None,
    ) -> dict[str, Any]:
        conn = self._connect()
        ledger = self._moved_page_ledger(completed_batches)
        if accepted_events is None or rejected_events is None:
            result_rows = conn.execute(
                "SELECT accepted, COUNT(*) AS count FROM replay_results GROUP BY accepted"
            ).fetchall()
            counts = {int(row["accepted"]): int(row["count"]) for row in result_rows}
            accepted_events = counts.get(1, 0)
            rejected_events = counts.get(0, 0)
        max_replayed = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS seq FROM replay_results"
        ).fetchone()["seq"]
        if int(max_replayed) != int(last_replayed_seq):
            raise KernelError(
                "checkpoint_replay_seq_mismatch",
                f"checkpoint seq {last_replayed_seq} does not match replay table {max_replayed}",
            )
        accounts = [
            _json_load(row["account_json"], {})
            for row in conn.execute(
                "SELECT * FROM batches WHERE status='completed' ORDER BY batch_id"
            ).fetchall()
            if row["account_json"]
        ]
        next_batch = int(last_completed_batch) + 1
        if next_batch > int(self.plan["batch_count"]):
            next_batch = None
        checkpoint = {
            "format_version": FORMAT_VERSION,
            "schema_version": SCHEMA_VERSION,
            "input_digest": self.manifest["input_digest"],
            "plan_digest": self.plan["plan_digest"],
            "design_digest": self.design["design_digest"],
            "last_completed_batch": int(last_completed_batch),
            "completed_batches": sorted(int(value) for value in completed_batches),
            "next_pending_batch_id": next_batch,
            "next_pending_page_no": self._next_pending_page(ledger["source_pages"]),
            "moved_pages": ledger["source_pages"],
            "staging_pages": ledger["staging_pages"],
            "last_replayed_seq": int(last_replayed_seq),
            "accepted_events": int(accepted_events),
            "rejected_events": int(rejected_events),
            "archive_row_count": int(
                conn.execute("SELECT COUNT(*) AS count FROM archive_db.archive_rows").fetchone()["count"]
            ),
            "batch_accounts": accounts,
            "state_digest": self._state_digest(),
        }
        checkpoint["checkpoint_digest"] = sha256_value(checkpoint)
        atomic_write_json(self.checkpoint_path, checkpoint)
        atomic_write_json(
            os.path.join(self.checkpoint_dir, f"batch_{int(last_completed_batch):03d}.json"),
            checkpoint,
        )
        return checkpoint

    def read_checkpoint(self) -> dict[str, Any]:
        if not os.path.exists(self.checkpoint_path):
            raise KernelError("missing_checkpoint", f"checkpoint not found: {self.checkpoint_path}")
        try:
            checkpoint = load_json(self.checkpoint_path)
        except (OSError, ValueError) as exc:
            raise KernelError(
                "invalid_checkpoint_json",
                f"cannot read checkpoint {self.checkpoint_path}: {exc}",
            ) from exc
        if checkpoint.get("input_digest") != self.manifest["input_digest"]:
            raise KernelError("checkpoint_input_mismatch", "checkpoint belongs to a different input")
        if checkpoint.get("plan_digest") != self.plan["plan_digest"]:
            raise KernelError("checkpoint_plan_mismatch", "checkpoint belongs to a different plan")
        return checkpoint

    def _validate_checkpoint(self, checkpoint: dict[str, Any]) -> None:
        completed = [int(value) for value in checkpoint.get("completed_batches", [])]
        expected_prefix = list(range(1, len(completed) + 1))
        if completed != expected_prefix:
            raise KernelError(
                "checkpoint_batch_gap",
                f"completed batches are not a sequential prefix: {completed}",
                batch_id=(completed[-1] + 1 if completed else 1),
            )
        db_completed = self._completed_batch_ids()
        if db_completed != completed:
            raise KernelError(
                "checkpoint_batch_mismatch",
                f"checkpoint batches {completed} differ from database {db_completed}",
                batch_id=(max(db_completed + completed) if (db_completed or completed) else 1),
            )
        expected_last = completed[-1] if completed else 0
        if int(checkpoint.get("last_completed_batch", -1)) != expected_last:
            raise KernelError(
                "checkpoint_last_batch_mismatch",
                f"last_completed_batch {checkpoint.get('last_completed_batch')} != {expected_last}",
                batch_id=expected_last,
            )
        ledger = self._moved_page_ledger(completed)
        moved = [int(page_no) for page_no in checkpoint.get("moved_pages", [])]
        if moved != ledger["source_pages"]:
            extra = sorted(set(moved) - set(ledger["source_pages"]))
            missing = sorted(set(ledger["source_pages"]) - set(moved))
            offending_page = (extra or missing or moved or [None])[0]
            raise KernelError(
                "checkpoint_moved_set_mismatch",
                f"checkpoint moved pages differ from database; extra={extra[:5]} missing={missing[:5]}",
                batch_id=(expected_last + 1 if expected_last < self.plan["batch_count"] else expected_last),
                page_no=offending_page,
                event_seq=int(checkpoint.get("last_replayed_seq", 0)),
            )
        if len(moved) != len(set(moved)):
            duplicate = next(page for page in moved if moved.count(page) > 1)
            raise KernelError(
                "duplicate_moved_page",
                f"checkpoint contains duplicate moved page {duplicate}",
                batch_id=(expected_last + 1),
                page_no=duplicate,
                event_seq=int(checkpoint.get("last_replayed_seq", 0)),
            )
        staging = [int(page_no) for page_no in checkpoint.get("staging_pages", [])]
        if staging != ledger["staging_pages"]:
            raise KernelError(
                "checkpoint_staging_mismatch",
                "checkpoint staging page set differs from move ledger",
                batch_id=(expected_last + 1),
                page_no=(staging[0] if staging else None),
            )
        expected_next = self._next_pending_page(moved)
        if checkpoint.get("next_pending_page_no") != expected_next:
            raise KernelError(
                "checkpoint_next_page_mismatch",
                f"checkpoint next page {checkpoint.get('next_pending_page_no')} != {expected_next}",
                batch_id=(expected_last + 1),
                page_no=checkpoint.get("next_pending_page_no"),
            )
        replay_max = self.conn.execute(
            "SELECT COALESCE(MAX(seq), 0) AS seq FROM replay_results"
        ).fetchone()["seq"]
        if int(checkpoint.get("last_replayed_seq", -1)) != int(replay_max):
            raise KernelError(
                "checkpoint_replay_mismatch",
                f"checkpoint replay seq {checkpoint.get('last_replayed_seq')} != database {replay_max}",
                batch_id=(expected_last + 1),
                event_seq=int(checkpoint.get("last_replayed_seq", 0)),
            )
        if checkpoint.get("state_digest") != self._state_digest():
            raise KernelError(
                "checkpoint_state_digest_mismatch",
                "checkpoint state digest does not match committed page state",
                batch_id=(expected_last + 1),
                page_no=checkpoint.get("next_pending_page_no"),
                event_seq=int(checkpoint.get("last_replayed_seq", 0)),
            )

    # ------------------------------------------------------------------
    # Batch relocation and forwarding redirects
    # ------------------------------------------------------------------

    def _runtime_rows(self) -> dict[str, dict[str, Any]]:
        conn = self._connect()
        rows: dict[str, dict[str, Any]] = {}
        for row in conn.execute("SELECT * FROM rows ORDER BY row_key").fetchall():
            value = dict(row)
            value["payload"] = _json_load(value["payload"], {})
            value["archived"] = bool(value["archived"])
            rows[str(value["row_key"])] = value
        return rows

    def _layout_digest_for_runtime(self, rows: dict[str, dict[str, Any]]) -> str:
        entries = [
            {
                "row_key": key,
                "page_no": int(row["page_no"]),
                "slot_no": int(row["slot_no"]),
                "record_hash": row["record_hash"],
                "location_kind": str(row["location_kind"]),
            }
            for key, row in rows.items()
        ]
        entries.sort(key=lambda item: (item["page_no"], item["slot_no"], item["row_key"]))
        return sha256_value(entries)

    def _page_status(self, page_no: int) -> dict[str, Any]:
        conn = self._connect()
        row = conn.execute("SELECT * FROM pages WHERE page_no=?", (int(page_no),)).fetchone()
        if row is None:
            raise KernelError("page_out_of_bounds", f"page {page_no} does not exist", page_no=page_no)
        return dict(row)

    def _validate_locator(
        self,
        page_no: Any,
        slot_no: Any,
        *,
        event_seq: int | None = None,
        batch_id: int | None = None,
    ) -> tuple[int, int]:
        try:
            page = int(page_no)
            slot = int(slot_no)
        except (TypeError, ValueError) as exc:
            raise KernelError(
                "invalid_locator",
                f"locator ({page_no}, {slot_no}) is not integral",
                batch_id=batch_id,
                event_seq=event_seq,
            ) from exc
        if page < 0 or page > int(self.design["max_page_no"]):
            raise KernelError(
                "page_out_of_bounds",
                f"page {page} is outside 0..{self.design['max_page_no']}",
                batch_id=batch_id,
                page_no=page,
                event_seq=event_seq,
            )
        capacity = int(self.sample["page_capacity_rows"])
        if slot < 0 or slot >= capacity:
            raise KernelError(
                "slot_out_of_bounds",
                f"slot {slot} is outside 0..{capacity - 1}",
                batch_id=batch_id,
                page_no=page,
                event_seq=event_seq,
            )
        return page, slot

    def _relocate_batch(self, batch: dict[str, Any], runtime_rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
        conn = self._connect()
        batch_id = int(batch["batch_id"])
        if conn.execute(
            "SELECT status FROM batches WHERE batch_id=?", (batch_id,)
        ).fetchone()["status"] != "pending":
            raise KernelError(
                "batch_already_completed",
                f"batch {batch_id} is not pending",
                batch_id=batch_id,
            )
        archive_pages_used: set[int] = set()
        staging_pages_used: set[int] = set()
        redirect_count = 0
        archived_row_count = 0
        for page_no in batch["page_numbers"]:
            page = self._page_status(int(page_no))
            if page["kind"] != "initial" or page["status"] != "active":
                raise KernelError(
                    "page_moved_twice",
                    f"page {page_no} is not an active initial page",
                    batch_id=batch_id,
                    page_no=int(page_no),
                )
            source_rows = [
                row for row in runtime_rows.values() if int(row["page_no"]) == int(page_no)
            ]
            if source_rows is None:
                source_rows = []
            source_keys = sorted(str(row["row_key"]) for row in source_rows)
            expected_keys = sorted(
                str(slot["row_key"])
                for slot in self.initial_pages[int(page_no)]["slots"]
            )
            if source_keys != expected_keys:
                raise KernelError(
                    "source_page_changed",
                    f"page {page_no} rows no longer match its baseline slots",
                    batch_id=batch_id,
                    page_no=int(page_no),
                )
            for row in sorted(source_rows, key=lambda item: int(item["slot_no"])):
                key = str(row["row_key"])
                location = self.design["row_locations"][key]
                source_page = int(location["source_page"])
                source_slot = int(location["source_slot"])
                staging_page = int(location["staging_page"])
                staging_slot = int(location["staging_slot"])
                archive_page = int(location["archive_page"])
                archive_slot = int(location["archive_slot"])
                self._validate_locator(
                    source_page,
                    source_slot,
                    batch_id=batch_id,
                )
                self._validate_locator(
                    staging_page,
                    staging_slot,
                    batch_id=batch_id,
                )
                self._validate_locator(
                    archive_page,
                    archive_slot,
                    batch_id=batch_id,
                )
                chain_id = sha256_value(
                    {
                        "row_key": key,
                        "source": [source_page, source_slot],
                        "staging": [staging_page, staging_slot],
                        "archive": [archive_page, archive_slot],
                        "batch_id": batch_id,
                    }
                )
                conn.execute(
                    """
                    INSERT INTO redirects(
                        chain_id, row_key, hop_no, source_page, source_slot,
                        target_page, target_slot, write_type, batch_id, event_seq,
                        created_by, terminal
                    ) VALUES (?, ?, 1, ?, ?, ?, ?, 'archive_move', ?, NULL, 'relocation', 0)
                    """,
                    (
                        chain_id,
                        key,
                        source_page,
                        source_slot,
                        staging_page,
                        staging_slot,
                        batch_id,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO redirects(
                        chain_id, row_key, hop_no, source_page, source_slot,
                        target_page, target_slot, write_type, batch_id, event_seq,
                        created_by, terminal
                    ) VALUES (?, ?, 2, ?, ?, ?, ?, 'archive_move', ?, NULL, 'relocation', 1)
                    """,
                    (
                        chain_id,
                        key,
                        staging_page,
                        staging_slot,
                        archive_page,
                        archive_slot,
                        batch_id,
                    ),
                )
                redirect_count += 2
                conn.execute(
                    """
                    UPDATE rows
                    SET page_no=?, slot_no=?, location_kind='archive', archived=1,
                        moved_batch=?, chain_id=?
                    WHERE row_key=?
                    """,
                    (archive_page, archive_slot, batch_id, chain_id, key),
                )
                payload_text = canonical_json(row["payload"])
                conn.execute(
                    """
                    INSERT INTO archive_db.archive_rows(
                        row_key, table_name, record_id, order_id, store_id, item_id,
                        payment_id, batch, payload, payload_hash, source_page, source_slot,
                        archive_page, archive_slot, moved_batch, chain_id, updated_seq
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
                    """,
                    (
                        key,
                        row["table_name"],
                        row["record_id"],
                        row["order_id"],
                        row["store_id"],
                        row["item_id"],
                        row["payment_id"],
                        int(row["batch"]),
                        payload_text,
                        row["record_hash"],
                        source_page,
                        source_slot,
                        archive_page,
                        archive_slot,
                        batch_id,
                        chain_id,
                    ),
                )
                archived_row_count += 1
                row["page_no"] = archive_page
                row["slot_no"] = archive_slot
                row["location_kind"] = "archive"
                row["archived"] = True
                row["moved_batch"] = batch_id
                row["chain_id"] = chain_id
                archive_pages_used.add(archive_page)
                staging_pages_used.add(staging_page)

            staging_page = next(
                int(self.design["row_locations"][key]["staging_page"])
                for key in expected_keys
            )
            staging_targets = sorted(
                {
                    int(self.design["row_locations"][key]["archive_page"])
                    for key in expected_keys
                }
            )
            conn.execute(
                """
                INSERT INTO page_moves(
                    batch_id, hop, source_page, target_page, target_pages_json,
                    row_count, page_kind
                ) VALUES (?, 1, ?, ?, ?, ?, 'initial_to_staging')
                """,
                (
                    batch_id,
                    int(page_no),
                    staging_page,
                    canonical_json([staging_page]),
                    len(source_rows),
                ),
            )
            conn.execute(
                """
                INSERT INTO page_moves(
                    batch_id, hop, source_page, target_page, target_pages_json,
                    row_count, page_kind
                ) VALUES (?, 2, ?, ?, ?, ?, 'staging_to_archive')
                """,
                (
                    batch_id,
                    staging_page,
                    staging_targets[0] if len(staging_targets) == 1 else None,
                    canonical_json(staging_targets),
                    len(source_rows),
                ),
            )
            conn.execute(
                "UPDATE pages SET status='reclaimed', moved_batch=? WHERE page_no=?",
                (batch_id, int(page_no)),
            )
            conn.execute(
                "UPDATE pages SET status='reclaimed_transient', moved_batch=? WHERE page_no=?",
                (batch_id, staging_page),
            )
            for target_page in staging_targets:
                conn.execute(
                    "UPDATE pages SET status='archive' WHERE page_no=?",
                    (target_page,),
                )

        actual_reclaim_pages = len(batch["page_numbers"])
        actual_reclaim_bytes = actual_reclaim_pages * int(self.sample["page_size_bytes"])
        if actual_reclaim_pages != int(batch["expected_reclaim_pages"]):
            raise KernelError(
                "batch_reclaim_page_mismatch",
                f"batch {batch_id} expected {batch['expected_reclaim_pages']} pages, got {actual_reclaim_pages}",
                batch_id=batch_id,
            )
        if actual_reclaim_bytes != int(batch["expected_reclaim_bytes"]):
            raise KernelError(
                "batch_reclaim_byte_mismatch",
                f"batch {batch_id} reclaim byte mismatch",
                batch_id=batch_id,
            )
        account = {
            "batch_id": batch_id,
            "page_start": int(batch["page_start"]),
            "page_end": int(batch["page_end"]),
            "page_numbers": [int(value) for value in batch["page_numbers"]],
            "expected_reclaim_pages": int(batch["expected_reclaim_pages"]),
            "actual_reclaim_pages": actual_reclaim_pages,
            "expected_reclaim_bytes": int(batch["expected_reclaim_bytes"]),
            "actual_reclaim_bytes": actual_reclaim_bytes,
            "archive_row_count": archived_row_count,
            "archive_page_targets": sorted(archive_pages_used),
            "staging_page_targets": sorted(staging_pages_used),
            "redirect_records": redirect_count,
            "reconciled": True,
        }
        conn.execute(
            """
            UPDATE batches
            SET status='completed', actual_reclaim_pages=?, actual_reclaim_bytes=?,
                archive_row_count=?, account_json=?
            WHERE batch_id=?
            """,
            (
                actual_reclaim_pages,
                actual_reclaim_bytes,
                archived_row_count,
                canonical_json(account),
                batch_id,
            ),
        )
        return account

    # ------------------------------------------------------------------
    # Commit-order replay and direct-page shadow
    # ------------------------------------------------------------------

    def _redirect_hops_for(self, row_key: str) -> list[dict[str, Any]]:
        conn = self._connect()
        return [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM redirects WHERE row_key=? ORDER BY hop_no",
                (row_key,),
            ).fetchall()
        ]

    def _resolve_location(
        self,
        row: dict[str, Any],
        source_page: int,
        source_slot: int,
        *,
        event_seq: int,
        batch_id: int,
    ) -> tuple[int, int, list[dict[str, Any]]]:
        current = (int(row["page_no"]), int(row["slot_no"]))
        source = (int(source_page), int(source_slot))
        if source == current:
            return current[0], current[1], []
        hops = self._redirect_hops_for(str(row["row_key"]))
        by_source = {
            (int(hop["source_page"]), int(hop["source_slot"])): hop
            for hop in hops
        }
        if source not in by_source:
            raise KernelError(
                "incomplete_redirect_chain",
                f"event {event_seq} points at {source} but no forwarding redirect exists",
                batch_id=batch_id,
                page_no=source[0],
                event_seq=event_seq,
            )
        trace: list[dict[str, Any]] = []
        cursor = source
        visited: set[tuple[int, int]] = set()
        for _ in range(64):
            if cursor in visited:
                raise KernelError(
                    "redirect_cycle",
                    f"redirect cycle for row {row['row_key']} at {cursor}",
                    batch_id=batch_id,
                    page_no=cursor[0],
                    event_seq=event_seq,
                )
            visited.add(cursor)
            hop = by_source.get(cursor)
            if hop is None:
                break
            trace.append(
                {
                    "hop_no": int(hop["hop_no"]),
                    "source_page": int(hop["source_page"]),
                    "source_slot": int(hop["source_slot"]),
                    "target_page": int(hop["target_page"]),
                    "target_slot": int(hop["target_slot"]),
                    "write_type": hop["write_type"],
                }
            )
            cursor = (int(hop["target_page"]), int(hop["target_slot"]))
            if cursor == current and hop["terminal"]:
                break
        if cursor != current:
            raise KernelError(
                "incomplete_redirect_chain",
                f"row {row['row_key']} chain ended at {cursor}, current location is {current}",
                batch_id=batch_id,
                page_no=cursor[0],
                event_seq=event_seq,
            )
        return current[0], current[1], trace

    def _page_slot_cache(
        self, direct_rows: dict[str, dict[str, Any]]
    ) -> dict[tuple[int, int], str]:
        slots: dict[tuple[int, int], str] = {}
        for key, row in direct_rows.items():
            slot = (int(row["page_no"]), int(row["slot_no"]))
            if slot in slots:
                raise KernelError(
                    "duplicate_runtime_slot",
                    f"two rows occupy page {slot[0]} slot {slot[1]}",
                    page_no=slot[0],
                )
            slots[slot] = key
        return slots

    def _replay_phase(
        self,
        batch_id: int,
        after_batch: int,
        runtime_rows: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        conn = self._connect()
        events = [
            event for event in self.events if int(event.get("after_batch", 0)) == after_batch
        ]
        events.sort(key=lambda item: int(item["seq"]))
        direct_rows = {
            key: {
                **row,
                "payload": dict(row["payload"]),
            }
            for key, row in runtime_rows.items()
        }
        accepted = 0
        rejected = 0
        applied = 0
        last_seq = int(
            conn.execute("SELECT COALESCE(MAX(seq), 0) AS seq FROM replay_results").fetchone()["seq"]
        )
        for event in events:
            seq = int(event["seq"])
            key = str(event["row_key"])
            write_type = str(event["write_type"])
            commit_status = str(event["commit_status"])
            existing = conn.execute(
                "SELECT * FROM replay_results WHERE seq=?", (seq,)
            ).fetchone()
            if existing is not None:
                result = _json_load(existing["result_json"], {})
                if result.get("accepted"):
                    accepted += 1
                    applied += 1
                else:
                    rejected += 1
                last_seq = max(last_seq, seq)
                continue

            source_locator = event.get("source_locator") or {}
            direct_locator = event.get("direct_locator") or source_locator
            source_page = int(source_locator.get("page_no", -1))
            source_slot = int(source_locator.get("slot_no", -1))
            direct_page = int(direct_locator.get("page_no", -1))
            direct_slot = int(direct_locator.get("slot_no", -1))
            operation = str(event.get("operation", "update"))

            if commit_status != "committed":
                rejected += 1
                result = {
                    "seq": seq,
                    "event_id": event["event_id"],
                    "batch_id": batch_id,
                    "write_type": write_type,
                    "commit_status": commit_status,
                    "accepted": False,
                    "disposition": "rejected_commit_failed",
                    "source": {"page_no": source_page, "slot_no": source_slot},
                    "resolved": {"page_no": direct_page, "slot_no": direct_slot},
                    "direct": {"page_no": direct_page, "slot_no": direct_slot},
                    "redirect_hops": [],
                    "layout_digest_redirected": self._layout_digest_for_runtime(runtime_rows),
                    "layout_digest_direct": self._layout_digest_for_runtime(direct_rows),
                    "layouts_match": True,
                    "error_code": "commit_failed",
                }
                conn.execute(
                    """
                    INSERT INTO replay_results(
                        seq, event_id, batch_id, write_type, commit_status,
                        accepted, result_json
                    ) VALUES (?, ?, ?, ?, ?, 0, ?)
                    """,
                    (seq, event["event_id"], batch_id, write_type, commit_status, canonical_json(result)),
                )
                last_seq = max(last_seq, seq)
                continue

            self._validate_locator(
                source_page,
                source_slot,
                event_seq=seq,
                batch_id=batch_id,
            )
            self._validate_locator(
                direct_page,
                direct_slot,
                event_seq=seq,
                batch_id=batch_id,
            )
            record_after = event.get("record_after")
            if not isinstance(record_after, dict):
                raise KernelError(
                    "missing_record_after",
                    f"committed event {seq} has no record_after",
                    batch_id=batch_id,
                    event_seq=seq,
                )
            if record_content_hash(record_after) != event.get("record_hash"):
                raise KernelError(
                    "event_record_hash_mismatch",
                    f"event {seq} record hash differs from record_after",
                    batch_id=batch_id,
                    page_no=source_page,
                    event_seq=seq,
                )
            if record_key(record_after) != key:
                raise KernelError(
                    "event_wrong_order",
                    f"event {seq} would apply {record_key(record_after)} to {key}",
                    batch_id=batch_id,
                    page_no=source_page,
                    event_seq=seq,
                )

            hops: list[dict[str, Any]] = []
            resolved_page = direct_page
            resolved_slot = direct_slot
            disposition = "applied_direct"
            if operation == "insert":
                if key in runtime_rows:
                    raise KernelError(
                        "duplicate_insert",
                        f"event {seq} inserts existing row {key}",
                        batch_id=batch_id,
                        page_no=source_page,
                        event_seq=seq,
                    )
                if (source_page, source_slot) != (direct_page, direct_slot):
                    source_page_state = self._page_status(source_page)
                    if source_page_state["status"] not in {
                        "reclaimed",
                        "reclaimed_transient",
                    }:
                        raise KernelError(
                            "insert_locator_not_forwardable",
                            f"event {seq} insert source page {source_page} was not moved",
                            batch_id=batch_id,
                            page_no=source_page,
                            event_seq=seq,
                        )
                    hops = [
                        {
                            "hop_no": 1,
                            "source_page": source_page,
                            "source_slot": source_slot,
                            "target_page": direct_page,
                            "target_slot": direct_slot,
                            "write_type": write_type,
                            "forwarded_insert": True,
                        }
                    ]
                    disposition = "applied_forwarded_insert"
                direct_slots = self._page_slot_cache(direct_rows)
                target = (direct_page, direct_slot)
                if target in direct_slots:
                    raise KernelError(
                        "target_slot_occupied",
                        f"event {seq} target slot {target} is occupied by {direct_slots[target]}",
                        batch_id=batch_id,
                        page_no=direct_page,
                        event_seq=seq,
                    )
                page = self._page_status(direct_page)
                if page["kind"] != "initial" or page["status"] != "active":
                    raise KernelError(
                        "insert_target_not_active",
                        f"event {seq} inserts into non-active page {direct_page}",
                        batch_id=batch_id,
                        page_no=direct_page,
                        event_seq=seq,
                    )
                row = {
                    "row_key": key,
                    "table_name": str(record_after["table_name"]),
                    "record_id": str(record_after["record_id"]),
                    "order_id": record_after.get("order_id"),
                    "store_id": record_after.get("store_id"),
                    "item_id": record_after.get("item_id"),
                    "payment_id": record_after.get("payment_id"),
                    "batch": int(record_after["batch"]),
                    "payload": dict(record_after),
                    "record_hash": event["record_hash"],
                    "page_no": direct_page,
                    "slot_no": direct_slot,
                    "location_kind": "active",
                    "archived": False,
                    "moved_batch": None,
                    "chain_id": None,
                }
                runtime_rows[key] = row
                direct_rows[key] = {
                    **row,
                    "payload": dict(record_after),
                }
                conn.execute(
                    """
                    INSERT INTO rows(
                        row_key, table_name, record_id, order_id, store_id, item_id,
                        payment_id, batch, payload, record_hash, origin_page, origin_slot,
                        page_no, slot_no, location_kind, archived, moved_batch, chain_id, state
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 0, NULL, NULL, 'live')
                    """,
                    (
                        key,
                        row["table_name"],
                        row["record_id"],
                        row["order_id"],
                        row["store_id"],
                        row["item_id"],
                        row["payment_id"],
                        row["batch"],
                        canonical_json(record_after),
                        event["record_hash"],
                        direct_page,
                        direct_slot,
                        direct_page,
                        direct_slot,
                    ),
                )
                if not hops:
                    disposition = "applied_insert"
            else:
                if key not in runtime_rows:
                    raise KernelError(
                        "missing_row_for_update",
                        f"event {seq} updates missing row {key}",
                        batch_id=batch_id,
                        page_no=source_page,
                        event_seq=seq,
                    )
                row = runtime_rows[key]
                resolved_page, resolved_slot, hops = self._resolve_location(
                    row,
                    source_page,
                    source_slot,
                    event_seq=seq,
                    batch_id=batch_id,
                )
                if (resolved_page, resolved_slot) != (direct_page, direct_slot):
                    raise KernelError(
                        "direct_redirect_mismatch",
                        f"event {seq} resolves to {(resolved_page, resolved_slot)} "
                        f"but direct target is {(direct_page, direct_slot)}",
                        batch_id=batch_id,
                        page_no=resolved_page,
                        event_seq=seq,
                    )
                disposition = "applied_redirected" if hops else "applied_direct"
                row["payload"] = dict(record_after)
                row["record_hash"] = event["record_hash"]
                direct_row = direct_rows.get(key)
                if direct_row is None:
                    raise KernelError(
                        "direct_shadow_missing_row",
                        f"direct replay has no row {key}",
                        batch_id=batch_id,
                        event_seq=seq,
                    )
                direct_row["payload"] = dict(record_after)
                direct_row["record_hash"] = event["record_hash"]
                if (int(direct_row["page_no"]), int(direct_row["slot_no"])) != (
                    resolved_page,
                    resolved_slot,
                ):
                    raise KernelError(
                        "direct_redirect_location_mismatch",
                        f"event {seq} direct shadow locator differs from redirected target",
                        batch_id=batch_id,
                        page_no=resolved_page,
                        event_seq=seq,
                    )
                payload_text = canonical_json(record_after)
                conn.execute(
                    "UPDATE rows SET payload=?, record_hash=? WHERE row_key=?",
                    (payload_text, event["record_hash"], key),
                )
                if row.get("archived"):
                    conn.execute(
                        """
                        UPDATE archive_db.archive_rows
                        SET payload=?, payload_hash=?, updated_seq=?
                        WHERE row_key=?
                        """,
                        (payload_text, event["record_hash"], seq, key),
                    )
            if hops or (source_page, source_slot) != (resolved_page, resolved_slot):
                conn.execute(
                    """
                    INSERT INTO write_redirects(
                        event_seq, row_key, write_type, source_page, source_slot,
                        target_page, target_slot, chain_id, hops_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        seq,
                        key,
                        write_type,
                        source_page,
                        source_slot,
                        resolved_page,
                        resolved_slot,
                        runtime_rows.get(key, {}).get("chain_id"),
                        canonical_json(hops),
                    ),
                )

            layout_redirected = self._layout_digest_for_runtime(runtime_rows)
            layout_direct = self._layout_digest_for_runtime(direct_rows)
            layouts_match = layout_redirected == layout_direct
            if not layouts_match:
                raise KernelError(
                    "direct_redirect_layout_mismatch",
                    f"event {seq} produced different redirected/direct layouts",
                    batch_id=batch_id,
                    page_no=resolved_page,
                    event_seq=seq,
                )
            accepted += 1
            applied += 1
            result = {
                "seq": seq,
                "event_id": event["event_id"],
                "batch_id": batch_id,
                "write_type": write_type,
                "commit_status": commit_status,
                "accepted": True,
                "disposition": disposition,
                "source": {"page_no": source_page, "slot_no": source_slot},
                "resolved": {"page_no": resolved_page, "slot_no": resolved_slot},
                "direct": {"page_no": direct_page, "slot_no": direct_slot},
                "redirect_hops": hops,
                "layout_digest_redirected": layout_redirected,
                "layout_digest_direct": layout_direct,
                "layouts_match": True,
                "error_code": None,
            }
            conn.execute(
                """
                INSERT INTO replay_results(
                    seq, event_id, batch_id, write_type, commit_status,
                    accepted, result_json
                ) VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (seq, event["event_id"], batch_id, write_type, commit_status, canonical_json(result)),
            )
            last_seq = max(last_seq, seq)
        return {
            "batch_id": batch_id,
            "after_batch": after_batch,
            "event_count": len(events),
            "accepted": accepted,
            "rejected": rejected,
            "applied": applied,
            "last_seq": last_seq,
            "redirected_layout_digest": self._layout_digest_for_runtime(runtime_rows),
            "direct_layout_digest": self._layout_digest_for_runtime(direct_rows),
            "layouts_match": self._layout_digest_for_runtime(runtime_rows)
            == self._layout_digest_for_runtime(direct_rows),
        }

    def _validate_redirect_chain(self, batch_id: int) -> None:
        conn = self._connect()
        redirect_rows = conn.execute(
            """
            SELECT * FROM redirects
            WHERE batch_id=? AND created_by='relocation'
            ORDER BY row_key, hop_no
            """,
            (batch_id,),
        ).fetchall()
        if not redirect_rows:
            return
        by_row: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for row in redirect_rows:
            by_row[str(row["row_key"])].append(dict(row))
        for key, hops in by_row.items():
            if [int(hop["hop_no"]) for hop in hops] != [1, 2]:
                raise KernelError(
                    "incomplete_redirect_chain",
                    f"row {key} does not have exactly two contiguous redirect hops",
                    batch_id=batch_id,
                    page_no=(int(hops[0]["source_page"]) if hops else None),
                )
            first, second = hops
            self._validate_locator(
                int(first["source_page"]),
                int(first["source_slot"]),
                batch_id=batch_id,
            )
            self._validate_locator(
                int(first["target_page"]),
                int(first["target_slot"]),
                batch_id=batch_id,
            )
            self._validate_locator(
                int(second["source_page"]),
                int(second["source_slot"]),
                batch_id=batch_id,
            )
            self._validate_locator(
                int(second["target_page"]),
                int(second["target_slot"]),
                batch_id=batch_id,
            )
            if (
                int(first["target_page"]),
                int(first["target_slot"]),
            ) != (
                int(second["source_page"]),
                int(second["source_slot"]),
            ):
                raise KernelError(
                    "incomplete_redirect_chain",
                    f"row {key} hop 1 target does not feed hop 2 source",
                    batch_id=batch_id,
                    page_no=int(first["target_page"]),
                )
            if str(first["chain_id"]) != str(second["chain_id"]):
                raise KernelError(
                    "broken_redirect_chain_id",
                    f"row {key} redirect hops have different chain ids",
                    batch_id=batch_id,
                    page_no=int(first["source_page"]),
                )
            if not int(second["terminal"]):
                raise KernelError(
                    "nonterminal_redirect_chain",
                    f"row {key} terminal hop is not marked terminal",
                    batch_id=batch_id,
                    page_no=int(second["target_page"]),
                )
            row = conn.execute(
                "SELECT page_no, slot_no FROM rows WHERE row_key=?", (key,)
            ).fetchone()
            if row is None or (
                int(row["page_no"]),
                int(row["slot_no"]),
            ) != (
                int(second["target_page"]),
                int(second["target_slot"]),
            ):
                raise KernelError(
                    "incomplete_redirect_chain",
                    f"row {key} chain does not terminate at the row's current slot",
                    batch_id=batch_id,
                    page_no=int(second["target_page"]),
                )

    def _run_batch(self, batch: dict[str, Any], completed: list[int]) -> dict[str, Any]:
        conn = self._connect()
        batch_id = int(batch["batch_id"])
        with conn:
            runtime_rows = self._runtime_rows()
            account = self._relocate_batch(batch, runtime_rows)
            self._validate_redirect_chain(batch_id)
            replay = self._replay_phase(
                batch_id,
                batch_id,
                runtime_rows,
            )
            account.update(
                {
                    "last_replayed_seq": replay["last_seq"],
                    "events_accepted": replay["accepted"],
                    "events_rejected": replay["rejected"],
                    "redirected_layout_digest": replay["redirected_layout_digest"],
                    "direct_layout_digest": replay["direct_layout_digest"],
                    "direct_vs_redirect_match": replay["layouts_match"],
                }
            )
            if not replay["layouts_match"]:
                raise KernelError(
                    "direct_redirect_layout_mismatch",
                    f"batch {batch_id} redirected and direct layouts differ",
                    batch_id=batch_id,
                    page_no=int(batch["page_start"]),
                    event_seq=replay["last_seq"],
                )
            conn.execute(
                "UPDATE batches SET completed_seq=?, account_json=? WHERE batch_id=?",
                (replay["last_seq"], canonical_json(account), batch_id),
            )
        result = {
            "batch_id": batch_id,
            "account": account,
            "replay": replay,
        }
        return result

    def _report_failure(
        self,
        error: KernelError,
        *,
        stage: str,
        checkpoint: dict[str, Any] | None,
        batch: dict[str, Any] | None,
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            readable_rows = conn.execute(
                "SELECT row_key, page_no, slot_no, record_hash FROM rows "
                "ORDER BY page_no, slot_no LIMIT 8"
            ).fetchall()
        except sqlite3.DatabaseError:
            readable_rows = []
        report = {
            "format_version": FORMAT_VERSION,
            "status": "failed",
            "stage": stage,
            "diagnostic": error.as_dict(),
            "batch": {
                "batch_id": batch.get("batch_id") if batch else error.batch_id,
                "page_start": batch.get("page_start") if batch else None,
                "page_end": batch.get("page_end") if batch else None,
            },
            "last_committed_checkpoint": {
                "last_completed_batch": checkpoint.get("last_completed_batch") if checkpoint else None,
                "moved_pages": checkpoint.get("moved_pages", []) if checkpoint else [],
                "last_replayed_seq": checkpoint.get("last_replayed_seq") if checkpoint else None,
                "checkpoint_digest": checkpoint.get("checkpoint_digest") if checkpoint else None,
            },
            "committed_state_retained": True,
            "committed_rows_readable": [
                {
                    "row_key": row["row_key"],
                    "page_no": int(row["page_no"]),
                    "slot_no": int(row["slot_no"]),
                    "record_hash": row["record_hash"],
                }
                for row in readable_rows
            ],
            "rollback_policy": "only the current uncommitted batch is rolled back",
        }
        atomic_write_json(os.path.join(self.reports_dir, "diagnostics.json"), report)
        atomic_write_json(os.path.join(self.reports_dir, "failure_diagnostics.json"), report)
        return report

    def run(
        self,
        *,
        stop_after_batch: int | None = None,
        fault_inject: str | None = None,
        fault_batch: int | None = None,
    ) -> dict[str, Any]:
        newly_initialized = False
        checkpoint: dict[str, Any] = {}
        total_batches = 0
        status_samples: list[dict[str, Any]] = []
        try:
            newly_initialized = self.initialize()
            checkpoint = self.read_checkpoint()
            self._validate_checkpoint(checkpoint)
            total_batches = int(self.plan["batch_count"])
            completed = self._completed_batch_ids()
            if fault_batch is None:
                fault_batch = min(2, total_batches)

            def maybe_inject(batch_id: int, batch: dict[str, Any]) -> None:
                if fault_inject is None or int(fault_batch) != int(batch_id):
                    return
                first_page = int(batch["page_start"])
                next_seq = int(checkpoint.get("last_replayed_seq", 0)) + 1
                if fault_inject == "bounds":
                    raise KernelError(
                        "page_out_of_bounds",
                        f"injected page bound failure before batch {batch_id}",
                        batch_id=batch_id,
                        page_no=int(self.design["max_page_no"]) + 1,
                        event_seq=next_seq,
                    )
                if fault_inject == "chain":
                    raise KernelError(
                        "incomplete_redirect_chain",
                        f"injected incomplete redirect chain before batch {batch_id}",
                        batch_id=batch_id,
                        page_no=first_page,
                        event_seq=next_seq,
                    )
                if fault_inject == "checkpoint":
                    bad = dict(checkpoint)
                    bad["moved_pages"] = [
                        *checkpoint.get("moved_pages", []),
                        int(self.design["max_page_no"]),
                    ]
                    self._validate_checkpoint(bad)
                raise KernelError(
                    "unknown_fault",
                    f"unknown injected fault {fault_inject!r}",
                    batch_id=batch_id,
                )

            if not completed:
                runtime_rows = self._runtime_rows()
                pre_events = [
                    event for event in self.events if int(event.get("after_batch", 0)) == 0
                ]
                if pre_events:
                    with self.conn:
                        pre_replay = self._replay_phase(0, 0, runtime_rows)
                    checkpoint = self._write_checkpoint(
                        completed_batches=[],
                        last_completed_batch=0,
                        last_replayed_seq=pre_replay["last_seq"],
                    )
                    status_samples.append(
                        {
                            "batch_id": 0,
                            "event_count": pre_replay["event_count"],
                            "accepted": pre_replay["accepted"],
                            "rejected": pre_replay["rejected"],
                            "layouts_match": pre_replay["layouts_match"],
                        }
                    )
                self._validate_checkpoint(checkpoint)

            for batch in self.plan["batches"]:
                batch_id = int(batch["batch_id"])
                if batch_id in completed:
                    continue
                maybe_inject(batch_id, batch)
                result = self._run_batch(batch, completed)
                completed = sorted(set(completed + [batch_id]))
                checkpoint = self._write_checkpoint(
                    completed_batches=completed,
                    last_completed_batch=batch_id,
                    last_replayed_seq=int(result["replay"]["last_seq"]),
                )
                status_samples.append(
                    {
                        "batch_id": batch_id,
                        "event_count": result["replay"]["event_count"],
                        "accepted": result["replay"]["accepted"],
                        "rejected": result["replay"]["rejected"],
                        "layouts_match": result["replay"]["layouts_match"],
                        "reclaimed_pages": result["account"]["actual_reclaim_pages"],
                    }
                )
                if stop_after_batch is not None and batch_id >= int(stop_after_batch):
                    if batch_id < total_batches:
                        return self._write_run_summary(
                            status="paused_after_batch",
                            checkpoint=checkpoint,
                            phase_results=status_samples,
                            newly_initialized=newly_initialized,
                        )
                    break

            final_checkpoint = self._write_checkpoint(
                completed_batches=completed,
                last_completed_batch=(completed[-1] if completed else 0),
                last_replayed_seq=int(checkpoint.get("last_replayed_seq", 0)),
            )
            self._validate_checkpoint(final_checkpoint)
            verification = self.verify(write_reports=True)
            return self._write_run_summary(
                status="completed" if verification["ok"] else "verification_failed",
                checkpoint=final_checkpoint,
                phase_results=status_samples,
                newly_initialized=newly_initialized,
                verification=verification,
            )
        except KernelError as exc:
            failure = self._report_failure(
                exc,
                stage="batch_execution",
                checkpoint=checkpoint,
                batch=(
                    self.plan["batches"][int(exc.batch_id) - 1]
                    if exc.batch_id and 1 <= int(exc.batch_id) <= total_batches
                    else None
                ),
            )
            summary = self._write_run_summary(
                status="failed",
                checkpoint=checkpoint,
                phase_results=status_samples,
                newly_initialized=newly_initialized,
                failure=failure,
            )
            summary["error"] = exc.as_dict()
            return summary

    # ------------------------------------------------------------------
    # Full reread, archive lookup, and independent accounting
    # ------------------------------------------------------------------

    def _semantic_key(self, record: dict[str, Any]) -> tuple[str, str, str, str]:
        table = str(record.get("table_name", ""))
        if table == "order_headers":
            return (table, str(record.get("store_id", "")), str(record.get("order_id", "")), "")
        if table == "order_items":
            return (
                table,
                str(record.get("store_id", "")),
                str(record.get("order_id", "")),
                str(record.get("item_id", "")),
            )
        if table == "payments":
            return (
                table,
                str(record.get("store_id", "")),
                str(record.get("order_id", "")),
                str(record.get("payment_id", "")),
            )
        return (table, "", str(record.get("record_id", "")), "")

    def _build_difference(
        self,
        kind: str,
        record: dict[str, Any],
        *,
        expected_hash: str | None = None,
        actual_hash: str | None = None,
        actual_location: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        table = str(record.get("table_name", ""))
        item_id = record.get("item_id") if table == "order_items" else None
        return {
            "kind": kind,
            "table": table,
            "store_id": record.get("store_id"),
            "order_id": record.get("order_id"),
            "item_id": item_id,
            "payment_id": record.get("payment_id") if table == "payments" else None,
            "record_id": record.get("record_id"),
            "expected_hash": expected_hash,
            "actual_hash": actual_hash,
            "actual_location": actual_location,
        }

    def _compare_expected(self, actual_rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
        expected_records = self._build_expected_records()
        actual_records = {
            key: row["payload"] for key, row in actual_rows.items()
        }
        expected_by_key = {
            self._semantic_key(record): record for record in expected_records.values()
        }
        actual_by_key = {
            self._semantic_key(record): (key, record)
            for key, record in actual_records.items()
        }
        differences: list[dict[str, Any]] = []
        payment_differences: list[dict[str, Any]] = []
        missing = sorted(set(expected_by_key) - set(actual_by_key))
        extra = sorted(set(actual_by_key) - set(expected_by_key))
        for semantic_key in missing:
            record = expected_by_key[semantic_key]
            diff = self._build_difference(
                "missing",
                record,
                expected_hash=record_content_hash(record),
            )
            (payment_differences if record["table_name"] == "payments" else differences).append(diff)
        for semantic_key in extra:
            _, record = actual_by_key[semantic_key]
            diff = self._build_difference(
                "extra",
                record,
                actual_hash=record_content_hash(record),
            )
            (payment_differences if record["table_name"] == "payments" else differences).append(diff)
        for semantic_key in sorted(set(expected_by_key) & set(actual_by_key)):
            expected_record = expected_by_key[semantic_key]
            actual_key, actual_record = actual_by_key[semantic_key]
            expected_hash = record_content_hash(expected_record)
            actual_hash = record_content_hash(actual_record)
            if expected_hash != actual_hash or expected_record.get("record_id") != actual_record.get("record_id"):
                row = actual_rows[actual_key]
                diff = self._build_difference(
                    "content_mismatch",
                    actual_record,
                    expected_hash=expected_hash,
                    actual_hash=actual_hash,
                    actual_location=_row_location_text(row),
                )
                if expected_record["table_name"] == "payments":
                    payment_differences.append(diff)
                else:
                    differences.append(diff)
        for diff in differences:
            if diff["kind"] == "content_mismatch":
                diff["message"] = "same store/order/item key has different row content"
            elif diff["kind"] == "missing":
                diff["message"] = "expected order/item row cannot be reread"
            else:
                diff["message"] = "reread produced an extra order/item row"
        headers_expected = sum(
            1 for record in expected_records.values() if record["table_name"] == "order_headers"
        )
        headers_actual = sum(
            1 for record in actual_records.values() if record["table_name"] == "order_headers"
        )
        items_expected = sum(
            1 for record in expected_records.values() if record["table_name"] == "order_items"
        )
        items_actual = sum(
            1 for record in actual_records.values() if record["table_name"] == "order_items"
        )
        return {
            "expected_row_count": len(expected_records),
            "actual_row_count": len(actual_records),
            "expected_order_header_count": headers_expected,
            "actual_order_header_count": headers_actual,
            "expected_order_item_count": items_expected,
            "actual_order_item_count": items_actual,
            "differences": differences,
            "payment_differences": payment_differences,
            "unexplained_difference_count": len(differences),
            "payment_difference_count": len(payment_differences),
            "reread_matches_expected": not differences and not payment_differences,
        }

    def _compare_original_snapshot(self, actual_rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
        original_path = os.path.join(self.reports_dir, "original_snapshot.jsonl")
        original_rows = load_jsonl(original_path)
        original_by_key = {
            (
                str(row["table_name"]),
                str(row.get("store_id") or ""),
                str(row.get("order_id") or ""),
                str(row.get("item_id") or row.get("payment_id") or ""),
            ): row
            for row in original_rows
        }
        actual_by_key = {
            self._semantic_key(row["payload"]): row for row in actual_rows.values()
        }
        changed = sorted(set(original_by_key) & set(actual_by_key))
        changes = [
            {
                "row_key": actual_by_key[key]["row_key"],
                "table": key[0],
                "store_id": key[1],
                "order_id": key[2],
                "item_id": key[3] if key[0] == "order_items" else None,
                "change": "content_mismatch",
                "expected_hash": original_by_key[key]["content_hash"],
                "actual_hash": actual_by_key[key]["record_hash"],
            }
            for key in changed
            if original_by_key[key]["content_hash"] != actual_by_key[key]["record_hash"]
        ]
        missing = sorted(set(original_by_key) - set(actual_by_key))
        new_rows = sorted(set(actual_by_key) - set(original_by_key))
        touched = set(self._expected_touched)
        untouched_mismatch = [
            change
            for change in changes
            if change["row_key"] not in touched
        ]
        return {
            "original_row_count": len(original_by_key),
            "reread_row_count": len(actual_by_key),
            "journal_effect_rows": len(changes) + len(new_rows),
            "journal_changed_existing_rows": len(changes),
            "journal_inserted_rows": len(new_rows),
            "missing_rows": [
                {
                    "table": key[0],
                    "store_id": key[1],
                    "order_id": key[2],
                    "item_id": key[3] if key[0] == "order_items" else None,
                }
                for key in missing
            ],
            "content_changes": changes,
            "inserted_rows": [
                {
                    "table": key[0],
                    "store_id": key[1],
                    "order_id": key[2],
                    "item_id": key[3] if key[0] == "order_items" else None,
                }
                for key in new_rows
            ],
            "unexpected_untouched_mismatch_count": len(untouched_mismatch),
            "note": (
                "Committed concurrent writes intentionally change business rows. "
                "Those effects are compared against the independent expected snapshot."
            ),
        }

    def _verify_archive(self, actual_rows: dict[str, dict[str, Any]]) -> dict[str, Any]:
        conn = self._connect()
        canonical_archived = {
            key: row for key, row in actual_rows.items() if bool(row["archived"])
        }
        archive_rows = {
            str(row["row_key"]): dict(row)
            for row in conn.execute(
                "SELECT * FROM archive_db.archive_rows ORDER BY row_key"
            ).fetchall()
        }
        missing = sorted(set(canonical_archived) - set(archive_rows))
        extra = sorted(set(archive_rows) - set(canonical_archived))
        hash_mismatch = sorted(
            key
            for key in set(canonical_archived) & set(archive_rows)
            if canonical_archived[key]["record_hash"] != archive_rows[key]["payload_hash"]
        )
        locator_mismatch = sorted(
            key
            for key in set(canonical_archived) & set(archive_rows)
            if (
                int(canonical_archived[key]["page_no"]),
                int(canonical_archived[key]["slot_no"]),
            )
            != (
                int(archive_rows[key]["archive_page"]),
                int(archive_rows[key]["archive_slot"]),
            )
        )
        cutoff = int(self.manifest["cutoff_batch"])
        active_only_orders = {
            str(row["payload"].get("order_id"))
            for row in actual_rows.values()
            if not bool(row["archived"])
            and int(row["batch"]) > cutoff
            and row["table_name"] == "order_headers"
        }
        active_order_in_archive = sorted(
            {
                str(row["order_id"])
                for row in archive_rows.values()
                if str(row["order_id"]) in active_only_orders
            }
        )
        archived_batch_violations = sorted(
            key
            for key, row in archive_rows.items()
            if int(row["batch"]) > cutoff
        )
        archive_export = []
        archive_lookup: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for key, row in sorted(archive_rows.items()):
            payload = _json_load(row["payload"], {})
            export_row = {
                "row_key": key,
                "table_name": row["table_name"],
                "record_id": row["record_id"],
                "store_id": row["store_id"],
                "order_id": row["order_id"],
                "item_id": row["item_id"],
                "payment_id": row["payment_id"],
                "batch": int(row["batch"]),
                "source_page": int(row["source_page"]),
                "source_slot": int(row["source_slot"]),
                "archive_page": int(row["archive_page"]),
                "archive_slot": int(row["archive_slot"]),
                "moved_batch": int(row["moved_batch"]),
                "chain_id": row["chain_id"],
                "payload_hash": row["payload_hash"],
                "payload": payload,
            }
            archive_export.append(export_row)
            lookup_key = f"{row['store_id']}|{row['order_id']}|{row['item_id'] or row['payment_id'] or ''}"
            archive_lookup[lookup_key].append(
                {
                    "row_key": key,
                    "archive_page": int(row["archive_page"]),
                    "archive_slot": int(row["archive_slot"]),
                    "payload_hash": row["payload_hash"],
                }
            )
        atomic_write_jsonl(
            os.path.join(self.archive_dir, "archive_rows.jsonl"),
            archive_export,
        )
        archive_manifest = {
            "format_version": FORMAT_VERSION,
            "archive_row_count": len(archive_export),
            "archived_canonical_row_count": len(canonical_archived),
            "cutoff_batch": cutoff,
            "archive_file": "archive_rows.jsonl",
            "archive_file_sha256": sha256_file(
                os.path.join(self.archive_dir, "archive_rows.jsonl")
            ),
            "archive_digest": sha256_value(
                [
                    {
                        "row_key": row["row_key"],
                        "payload_hash": row["payload_hash"],
                        "archive_page": row["archive_page"],
                        "archive_slot": row["archive_slot"],
                    }
                    for row in archive_export
                ]
            ),
            "lookup_by_store_order_item": dict(sorted(archive_lookup.items())),
            "active_order_in_archive": active_order_in_archive,
            "archived_batch_violations": archived_batch_violations,
        }
        atomic_write_json(
            os.path.join(self.archive_dir, "archive_manifest.json"),
            archive_manifest,
        )
        return {
            "archive_db_path": self.archive_db_path,
            "archive_jsonl_path": os.path.join(self.archive_dir, "archive_rows.jsonl"),
            "canonical_archived_count": len(canonical_archived),
            "archive_table_count": len(archive_rows),
            "all_archived_findable": not missing and not extra and not hash_mismatch and not locator_mismatch,
            "missing_archive_keys": missing,
            "extra_archive_keys": extra,
            "payload_hash_mismatches": hash_mismatch,
            "locator_mismatches": locator_mismatch,
            "active_order_in_archive": active_order_in_archive,
            "archived_batch_violations": archived_batch_violations,
            "archive_digest": archive_manifest["archive_digest"],
        }

    def _accounting(self) -> dict[str, Any]:
        conn = self._connect()
        batch_rows = conn.execute(
            "SELECT * FROM batches ORDER BY batch_id"
        ).fetchall()
        batch_accounts = []
        reconciled = True
        for row in batch_rows:
            account = _json_load(row["account_json"], {})
            expected_pages = int(row["expected_reclaim_pages"])
            actual_pages = int(row["actual_reclaim_pages"])
            expected_bytes = int(row["expected_reclaim_bytes"])
            actual_bytes = int(row["actual_reclaim_bytes"])
            batch_ok = (
                row["status"] == "completed"
                and expected_pages == actual_pages
                and expected_bytes == actual_bytes
                and bool(account.get("reconciled"))
            )
            reconciled = reconciled and batch_ok
            batch_accounts.append(
                {
                    "batch_id": int(row["batch_id"]),
                    "status": row["status"],
                    "page_start": int(row["page_start"]),
                    "page_end": int(row["page_end"]),
                    "expected_reclaim_pages": expected_pages,
                    "actual_reclaim_pages": actual_pages,
                    "expected_reclaim_bytes": expected_bytes,
                    "actual_reclaim_bytes": actual_bytes,
                    "batch_reconciled": batch_ok,
                    "detail": account,
                }
            )
        actual_pages = sum(int(row["actual_reclaim_pages"]) for row in batch_rows)
        actual_bytes = sum(int(row["actual_reclaim_bytes"]) for row in batch_rows)
        source_pages = sorted(
            int(row["source_page"])
            for row in conn.execute(
                "SELECT source_page FROM page_moves WHERE page_kind='initial_to_staging'"
            ).fetchall()
        )
        expected_source = self._plan_pages()
        if source_pages != expected_source:
            reconciled = False
        page_bytes = int(self.sample["page_size_bytes"])
        before_dead = int(self.sample["total_dead_bytes"])
        before_used = int(self.sample["total_used_bytes"])
        before_reclaimable = sum(
            int(page["dead_bytes"]) + int(page["free_bytes"]) for page in self.sample["pages"]
        )
        surviving_pages = [
            page
            for page in self.sample["pages"]
            if not bool(page["reclaimable"])
        ]
        surviving_used = sum(int(page["used_bytes"]) for page in surviving_pages)
        surviving_dead = sum(int(page["dead_bytes"]) for page in surviving_pages)
        surviving_reclaimable = sum(
            int(page["dead_bytes"]) + int(page["free_bytes"]) for page in surviving_pages
        )
        before_fragmentation = round(before_dead / before_used, 6) if before_used else 0.0
        after_fragmentation = (
            round(surviving_dead / surviving_used, 6) if surviving_used else 0.0
        )
        return {
            "batch_count": len(batch_rows),
            "plan_expected_reclaim_pages": int(self.plan["planned_reclaim_pages"]),
            "actual_reclaim_pages": actual_pages,
            "plan_expected_reclaim_bytes": int(self.plan["planned_reclaim_bytes"]),
            "actual_reclaim_bytes": actual_bytes,
            "reclaimed_page_bytes": actual_pages * page_bytes,
            "batch_level_reconciled": reconciled,
            "source_page_set_matches_plan": source_pages == expected_source,
            "all_reclaimable_pages_once": source_pages == expected_source,
            "source_pages": source_pages,
            "fragmentation_before_rate": before_fragmentation,
            "fragmentation_after_rate": after_fragmentation,
            "fragmentation_reduction": round(
                before_fragmentation - after_fragmentation, 6
            ),
            "reclaimable_space_before_bytes": before_reclaimable,
            "reclaimable_space_after_bytes": surviving_reclaimable,
            "reclaimable_space_reduced_bytes": before_reclaimable - surviving_reclaimable,
            "sample_fragmentation_before_rate": float(self.sample["fragmentation_rate"]),
            "surviving_active_page_count": len(surviving_pages),
            "accounting_basis": (
                "per-page reclaim bytes use the page sample's fixed page size; "
                "fragmentation uses sample dead/used bytes before and surviving "
                "non-reclaimable pages after"
            ),
            "batches": batch_accounts,
        }

    def _direct_final_projection(self) -> dict[str, dict[str, Any]]:
        """Replay expected writes onto direct final locators, without redirects."""

        expected = self._build_expected_records()
        initial_keys = {record_key(record) for record in self.records}
        inserted_locators: dict[str, dict[str, Any]] = {}
        direct_locator_ok = True
        for event in self.events:
            if event.get("commit_status") != "committed":
                continue
            direct = event.get("direct_locator") or {}
            key = str(event["row_key"])
            if str(event.get("operation")) == "insert":
                try:
                    page_no = int(direct.get("page_no", -1))
                    slot_no = int(direct.get("slot_no", -1))
                except (TypeError, ValueError):
                    direct_locator_ok = False
                    continue
                inserted_locators[key] = {
                    "page_no": page_no,
                    "slot_no": slot_no,
                }
            elif key in initial_keys:
                if key in self.design["row_locations"]:
                    location = self.design["row_locations"][key]
                    expected_locator = (
                        int(location["archive_page"]),
                        int(location["archive_slot"]),
                    )
                else:
                    location = self.initial_locations[key]
                    expected_locator = (
                        int(location["page_no"]),
                        int(location["slot_no"]),
                    )
                if (
                    int(direct.get("page_no", -1)),
                    int(direct.get("slot_no", -1)),
                ) != expected_locator:
                    direct_locator_ok = False
        rows: dict[str, dict[str, Any]] = {}
        for key, record in expected.items():
            if key in self.design["row_locations"]:
                location = self.design["row_locations"][key]
                page_no = int(location["archive_page"])
                slot_no = int(location["archive_slot"])
                location_kind = "archive"
            elif key in inserted_locators:
                page_no = int(inserted_locators[key]["page_no"])
                slot_no = int(inserted_locators[key]["slot_no"])
                location_kind = "active"
            else:
                location = self.initial_locations[key]
                page_no = int(location["page_no"])
                slot_no = int(location["slot_no"])
                location_kind = "active"
            rows[key] = {
                "row_key": key,
                "page_no": page_no,
                "slot_no": slot_no,
                "record_hash": record_content_hash(record),
                "location_kind": location_kind,
                "payload": record,
            }
        self._direct_locators_consistent = direct_locator_ok
        return rows

    def _replay_report(self) -> dict[str, Any]:
        conn = self._connect()
        results = [
            _json_load(row["result_json"], {})
            for row in conn.execute(
                "SELECT * FROM replay_results ORDER BY seq"
            ).fetchall()
        ]
        accepted = [row for row in results if row.get("accepted")]
        rejected = [row for row in results if not row.get("accepted")]
        redirected = [
            row for row in accepted if row.get("redirect_hops")
        ]
        all_match = all(bool(row.get("layouts_match")) for row in results)
        actual_rows = self._runtime_rows()
        direct_projection = self._direct_final_projection()
        final_redirected = self._layout_digest_for_runtime(actual_rows)
        final_direct = self._layout_digest_for_runtime(direct_projection)
        atomic_write_jsonl(os.path.join(self.reports_dir, "replay_results.jsonl"), results)
        report = {
            "event_count": len(results),
            "accepted_count": len(accepted),
            "rejected_count": len(rejected),
            "redirected_accept_count": len(redirected),
            "all_events_have_same_direct_and_redirected_layout": all_match,
            "direct_final_locators_match_events": bool(
                getattr(self, "_direct_locators_consistent", False)
            ),
            "direct_projection_row_count": len(direct_projection),
            "final_redirected_layout_digest": final_redirected,
            "final_direct_layout_digest": final_direct,
            "final_layouts_match": final_redirected == final_direct,
            "rejected_events": [
                {
                    "seq": row.get("seq"),
                    "write_type": row.get("write_type"),
                    "commit_status": row.get("commit_status"),
                    "reason": row.get("error_code"),
                }
                for row in rejected
            ],
            "write_type_counts": {
                write_type: sum(1 for row in accepted if row.get("write_type") == write_type)
                for write_type in sorted(
                    {str(row.get("write_type")) for row in accepted}
                )
            },
        }
        atomic_write_json(
            os.path.join(self.reports_dir, "direct_vs_redirect.json"),
            report,
        )
        return report

    def verify(self, *, write_reports: bool = True) -> dict[str, Any]:
        conn = self._connect()
        checkpoint = self.read_checkpoint()
        completed = self._completed_batch_ids()
        expected_completed = list(range(1, int(self.plan["batch_count"]) + 1))
        complete = completed == expected_completed
        actual_rows = self._runtime_rows()
        comparison = self._compare_expected(actual_rows)
        original_comparison = self._compare_original_snapshot(actual_rows)
        archive = self._verify_archive(actual_rows)
        accounting = self._accounting()
        replay = self._replay_report()
        layout_entries = [
            {
                "row_key": key,
                "table_name": row["table_name"],
                "store_id": row["store_id"],
                "order_id": row["order_id"],
                "item_id": row["item_id"],
                "page_no": int(row["page_no"]),
                "slot_no": int(row["slot_no"]),
                "location_kind": row["location_kind"],
                "archived": bool(row["archived"]),
                "record_hash": row["record_hash"],
            }
            for key, row in actual_rows.items()
        ]
        layout_entries.sort(key=lambda item: (item["page_no"], item["slot_no"], item["row_key"]))
        final_layout = {
            "row_count": len(layout_entries),
            "active_row_count": sum(1 for row in layout_entries if not row["archived"]),
            "archived_row_count": sum(1 for row in layout_entries if row["archived"]),
            "layout_digest": sha256_value(
                [
                    {
                        "row_key": item["row_key"],
                        "page_no": item["page_no"],
                        "slot_no": item["slot_no"],
                        "record_hash": item["record_hash"],
                        "location_kind": item["location_kind"],
                    }
                    for item in layout_entries
                ]
            ),
            "rows": layout_entries,
        }
        atomic_write_json(os.path.join(self.reports_dir, "final_layout.json"), final_layout)
        atomic_write_json(os.path.join(self.reports_dir, "differences.json"), comparison)
        atomic_write_json(os.path.join(self.reports_dir, "archive_verification.json"), archive)
        atomic_write_json(os.path.join(self.reports_dir, "accounting.json"), accounting)
        atomic_write_json(
            os.path.join(self.reports_dir, "original_vs_final.json"),
            original_comparison,
        )
        ok = bool(
            complete
            and comparison["reread_matches_expected"]
            and archive["all_archived_findable"]
            and not archive["active_order_in_archive"]
            and not archive["archived_batch_violations"]
            and accounting["batch_level_reconciled"]
            and accounting["all_reclaimable_pages_once"]
            and replay["all_events_have_same_direct_and_redirected_layout"]
            and replay["final_layouts_match"]
            and replay["direct_final_locators_match_events"]
            and checkpoint.get("state_digest") == self._state_digest()
        )
        report = {
            "ok": ok,
            "plan_complete": complete,
            "completed_batches": completed,
            "expected_batches": expected_completed,
            "checkpoint": {
                "last_completed_batch": checkpoint.get("last_completed_batch"),
                "last_replayed_seq": checkpoint.get("last_replayed_seq"),
                "moved_page_count": len(checkpoint.get("moved_pages", [])),
                "next_pending_page_no": checkpoint.get("next_pending_page_no"),
                "checkpoint_digest": checkpoint.get("checkpoint_digest"),
            },
            "comparison": comparison,
            "original_vs_final": original_comparison,
            "archive": archive,
            "accounting": accounting,
            "replay": replay,
            "final_layout": {
                "row_count": final_layout["row_count"],
                "active_row_count": final_layout["active_row_count"],
                "archived_row_count": final_layout["archived_row_count"],
                "layout_digest": final_layout["layout_digest"],
            },
        }
        if write_reports:
            atomic_write_json(os.path.join(self.reports_dir, "verification.json"), report)
        return report

    def _write_run_summary(
        self,
        *,
        status: str,
        checkpoint: dict[str, Any],
        phase_results: list[dict[str, Any]],
        newly_initialized: bool,
        verification: dict[str, Any] | None = None,
        failure: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        conn = self._connect()
        try:
            counts = {
                "rows": int(conn.execute("SELECT COUNT(*) AS count FROM rows").fetchone()["count"]),
                "archive_rows": int(
                    conn.execute(
                        "SELECT COUNT(*) AS count FROM archive_db.archive_rows"
                    ).fetchone()["count"]
                ),
                "replay_results": int(
                    conn.execute("SELECT COUNT(*) AS count FROM replay_results").fetchone()["count"]
                ),
                "redirects": int(
                    conn.execute("SELECT COUNT(*) AS count FROM redirects").fetchone()["count"]
                ),
            }
        except sqlite3.DatabaseError:
            counts = {
                "rows": 0,
                "archive_rows": 0,
                "replay_results": 0,
                "redirects": 0,
            }
        summary = {
            "format_version": FORMAT_VERSION,
            "status": status,
            "newly_initialized": newly_initialized,
            "data_dir": self.data_dir,
            "state_dir": self.state_dir,
            "archive_dir": self.archive_dir,
            "reports_dir": self.reports_dir,
            "checkpoint_path": self.checkpoint_path,
            "state_db_path": self.state_db_path,
            "archive_db_path": self.archive_db_path,
            "checkpoint": {
                "last_completed_batch": checkpoint.get("last_completed_batch"),
                "completed_batches": checkpoint.get("completed_batches", []),
                "next_pending_page_no": checkpoint.get("next_pending_page_no"),
                "last_replayed_seq": checkpoint.get("last_replayed_seq"),
                "moved_page_count": len(checkpoint.get("moved_pages", [])),
                "checkpoint_digest": checkpoint.get("checkpoint_digest"),
            },
            "counts": counts,
            "phase_results": phase_results,
            "verification": verification,
            "failure": failure,
        }
        atomic_write_json(os.path.join(self.reports_dir, "run_summary.json"), summary)
        return summary

    def inspect(self) -> dict[str, Any]:
        """Read committed state without attempting to advance any batch."""

        self.initialize()
        checkpoint = self.read_checkpoint()
        conn = self._connect()
        rows = conn.execute(
            "SELECT row_key, page_no, slot_no, record_hash, archived "
            "FROM rows ORDER BY page_no, slot_no LIMIT 12"
        ).fetchall()
        replay = conn.execute(
            "SELECT seq, event_id, accepted, write_type FROM replay_results "
            "ORDER BY seq DESC LIMIT 5"
        ).fetchall()
        return {
            "checkpoint": checkpoint,
            "readable": True,
            "committed_row_count": int(
                conn.execute("SELECT COUNT(*) AS count FROM rows").fetchone()["count"]
            ),
            "committed_page_sample": [dict(row) for row in rows],
            "latest_replay_results": [dict(row) for row in replay],
        }




