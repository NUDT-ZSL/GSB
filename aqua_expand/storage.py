from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .codec import stable_json
from .errors import VersionConflictError
from .planner import ExpansionAnalysis


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RunState:
    volume_id: str
    source_layout_version: int
    target_layout_version: int
    source_fingerprint: str
    plan: dict[str, Any]
    status: str
    reused: bool


class SQLiteRepository:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path), timeout=30)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA journal_mode=WAL")
        self.connection.execute("PRAGMA synchronous=FULL")
        self.connection.execute("PRAGMA foreign_keys=ON")
        self._initialize_schema()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SQLiteRepository":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def _initialize_schema(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS runs (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                source_layout_version INTEGER NOT NULL,
                source_fingerprint TEXT NOT NULL,
                config_json TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                status TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (volume_id, target_layout_version)
            );

            CREATE TABLE IF NOT EXISTS layouts (
                volume_id TEXT NOT NULL,
                layout_version INTEGER NOT NULL,
                kind TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (volume_id, layout_version, kind)
            );

            CREATE TABLE IF NOT EXISTS stripes (
                volume_id TEXT NOT NULL,
                layout_version INTEGER NOT NULL,
                phase TEXT NOT NULL,
                stripe_id TEXT NOT NULL,
                data_block_ids_json TEXT NOT NULL,
                parity_block_id TEXT,
                disk_ids_json TEXT NOT NULL,
                mapping_json TEXT NOT NULL,
                PRIMARY KEY (volume_id, layout_version, phase, stripe_id)
            );

            CREATE TABLE IF NOT EXISTS batch_plans (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                batch_no INTEGER NOT NULL,
                start_stripe_index INTEGER NOT NULL,
                stripe_ids_json TEXT NOT NULL,
                total_bytes INTEGER NOT NULL,
                data_bytes INTEGER NOT NULL,
                parity_recomputed_count INTEGER NOT NULL,
                plan_json TEXT NOT NULL,
                PRIMARY KEY (volume_id, target_layout_version, batch_no)
            );

            CREATE TABLE IF NOT EXISTS batch_positions (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                batch_no INTEGER NOT NULL,
                completed INTEGER NOT NULL DEFAULT 0,
                migrated_stripe_ids_json TEXT NOT NULL DEFAULT '[]',
                completed_data_blocks_json TEXT NOT NULL DEFAULT '[]',
                parity_recomputed INTEGER NOT NULL DEFAULT 0,
                parity_block_ids_json TEXT NOT NULL DEFAULT '[]',
                next_stripe_index INTEGER NOT NULL,
                next_batch_no INTEGER NOT NULL,
                bytes_total INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (volume_id, target_layout_version, batch_no)
            );

            CREATE TABLE IF NOT EXISTS block_versions (
                volume_id TEXT NOT NULL,
                layout_version INTEGER NOT NULL,
                phase TEXT NOT NULL,
                block_id TEXT NOT NULL,
                stripe_id TEXT,
                role TEXT NOT NULL,
                disk_id INTEGER NOT NULL,
                position INTEGER NOT NULL,
                logical_offset INTEGER NOT NULL,
                length INTEGER NOT NULL,
                content_hash TEXT NOT NULL,
                content_hex TEXT NOT NULL,
                visibility TEXT NOT NULL,
                source_block_id TEXT,
                snapshot_ids_json TEXT NOT NULL DEFAULT '[]',
                PRIMARY KEY (volume_id, layout_version, phase, block_id)
            );

            CREATE TABLE IF NOT EXISTS block_hashes (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                block_id TEXT NOT NULL,
                phase TEXT NOT NULL,
                stripe_id TEXT,
                target_stripe_id TEXT,
                role TEXT NOT NULL,
                status TEXT NOT NULL,
                initial_status TEXT NOT NULL,
                final_status TEXT NOT NULL,
                before_hash TEXT,
                after_hash TEXT,
                expected_hash TEXT,
                source_block_id TEXT,
                recovery_status TEXT NOT NULL,
                details_json TEXT NOT NULL,
                PRIMARY KEY (volume_id, target_layout_version, block_id, phase)
            );

            CREATE TABLE IF NOT EXISTS snapshot_protections (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                snapshot_id TEXT NOT NULL,
                start_offset INTEGER NOT NULL,
                end_offset INTEGER NOT NULL,
                protected_block_ids_json TEXT NOT NULL,
                block_count INTEGER NOT NULL,
                before_hash TEXT NOT NULL,
                after_hash TEXT NOT NULL,
                content_unchanged INTEGER NOT NULL,
                details_json TEXT NOT NULL,
                PRIMARY KEY (
                    volume_id, target_layout_version, snapshot_id,
                    start_offset, end_offset
                )
            );

            CREATE TABLE IF NOT EXISTS capacity_ledgers (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                source_effective_data_capacity_bytes INTEGER NOT NULL,
                target_effective_data_capacity_bytes INTEGER NOT NULL,
                target_usable_capacity_bytes INTEGER NOT NULL,
                migration_total_bytes INTEGER NOT NULL,
                parity_recomputed_count INTEGER NOT NULL,
                snapshot_protected_block_count INTEGER NOT NULL,
                excluded_reclaim_block_count INTEGER NOT NULL,
                ledger_json TEXT NOT NULL,
                PRIMARY KEY (volume_id, target_layout_version)
            );

            CREATE TABLE IF NOT EXISTS recovery_results (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                new_stripe_id TEXT NOT NULL,
                status TEXT NOT NULL,
                details_json TEXT NOT NULL,
                PRIMARY KEY (volume_id, target_layout_version, new_stripe_id)
            );

            CREATE TABLE IF NOT EXISTS parity_changes (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                old_stripe_id TEXT NOT NULL,
                new_stripe_id TEXT NOT NULL,
                old_parity_block_id TEXT,
                new_parity_block_id TEXT,
                before_hash TEXT,
                after_hash TEXT,
                changed INTEGER NOT NULL,
                recomputed INTEGER NOT NULL,
                details_json TEXT NOT NULL,
                PRIMARY KEY (
                    volume_id, target_layout_version,
                    old_stripe_id, new_stripe_id
                )
            );

            CREATE TABLE IF NOT EXISTS anomaly_blocks (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                stripe_id TEXT,
                block_id TEXT,
                position INTEGER,
                disk_id INTEGER,
                reason TEXT NOT NULL,
                detail TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS active_write_outcomes (
                volume_id TEXT NOT NULL,
                target_layout_version INTEGER NOT NULL,
                write_id TEXT NOT NULL,
                sequence INTEGER NOT NULL,
                logical_offset INTEGER NOT NULL,
                length INTEGER NOT NULL,
                handling TEXT NOT NULL,
                batch_numbers_json TEXT NOT NULL,
                details_json TEXT NOT NULL,
                PRIMARY KEY (volume_id, target_layout_version, write_id)
            );

            CREATE VIEW IF NOT EXISTS hash_report AS
                SELECT * FROM block_hashes;
            CREATE VIEW IF NOT EXISTS snapshot_protection AS
                SELECT * FROM snapshot_protections;
            CREATE VIEW IF NOT EXISTS batch_offsets AS
                SELECT * FROM batch_positions;
            CREATE VIEW IF NOT EXISTS migration_batches AS
                SELECT * FROM batch_plans;
            """
        )
        self.connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, ?)",
            ("schema_version", "1"),
        )
        anomaly_columns = {
            row["name"]
            for row in self.connection.execute(
                "PRAGMA table_info(anomaly_blocks)"
            ).fetchall()
        }
        if "position" not in anomaly_columns:
            self.connection.execute(
                "ALTER TABLE anomaly_blocks ADD COLUMN position INTEGER"
            )
        if "disk_id" not in anomaly_columns:
            self.connection.execute(
                "ALTER TABLE anomaly_blocks ADD COLUMN disk_id INTEGER"
            )
        self.connection.commit()

    def prepare_run(
        self,
        analysis: ExpansionAnalysis,
        *,
        config: dict[str, Any],
        restart: bool = False,
    ) -> RunState:
        volume_id = analysis.inputs.layout.volume_id
        source_version = analysis.inputs.layout.layout_version
        target_version = analysis.target_layout.layout_version
        fingerprint = analysis.inputs.fingerprint()
        now = _utc_now()

        self.connection.execute("BEGIN IMMEDIATE")
        try:
            latest = self._latest_layout_version(volume_id)
            if latest is not None and latest > target_version:
                raise VersionConflictError(
                    f"volume {volume_id!r} already has layout version {latest}; "
                    f"refusing stale target version {target_version}"
                )

            existing = self.connection.execute(
                """
                SELECT * FROM runs
                WHERE volume_id = ? AND target_layout_version = ?
                """,
                (volume_id, target_version),
            ).fetchone()

            if restart and existing is not None:
                self._delete_run_records(volume_id, target_version)
                existing = None

            if existing is not None:
                persisted_config = json.loads(existing["config_json"])
                if (
                    existing["source_fingerprint"] != fingerprint
                    or int(existing["source_layout_version"]) != source_version
                    or bool(persisted_config.get("repair_recoverable", True))
                    != bool(config.get("repair_recoverable", True))
                ):
                    raise VersionConflictError(
                        f"volume {volume_id!r} target version {target_version} "
                        "was created from a different source layout, repair mode, "
                        "or input; "
                        "refusing to overwrite its persisted positions"
                    )
                plan = json.loads(existing["plan_json"])
                state = RunState(
                    volume_id=volume_id,
                    source_layout_version=source_version,
                    target_layout_version=target_version,
                    source_fingerprint=fingerprint,
                    plan=plan,
                    status=str(existing["status"]),
                    reused=True,
                )
                self._save_analysis_records(analysis, replace_batches=False)
                self.connection.commit()
                return state

            self.connection.execute(
                """
                INSERT INTO runs(
                    volume_id, target_layout_version, source_layout_version,
                    source_fingerprint, config_json, plan_json, status,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    source_version,
                    fingerprint,
                    stable_json(config),
                    stable_json(analysis.batch_plan),
                    "planned",
                    now,
                    now,
                ),
            )
            self._save_analysis_records(analysis, replace_batches=True)
            self.connection.commit()
            return RunState(
                volume_id=volume_id,
                source_layout_version=source_version,
                target_layout_version=target_version,
                source_fingerprint=fingerprint,
                plan=analysis.batch_plan,
                status="planned",
                reused=False,
            )
        except Exception:
            self.connection.rollback()
            raise

    def refresh_analysis_records(self, analysis: ExpansionAnalysis) -> None:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self._save_analysis_records(analysis, replace_batches=False)
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def _latest_layout_version(self, volume_id: str) -> int | None:
        row = self.connection.execute(
            "SELECT MAX(target_layout_version) AS version FROM runs WHERE volume_id = ?",
            (volume_id,),
        ).fetchone()
        if row is None or row["version"] is None:
            return None
        return int(row["version"])

    def _guard_version(self, volume_id: str, target_version: int) -> None:
        latest = self._latest_layout_version(volume_id)
        if latest is not None and latest > target_version:
            raise VersionConflictError(
                f"volume {volume_id!r} has advanced to layout version {latest}; "
                f"stale run for version {target_version} is read-only"
            )
        run = self.connection.execute(
            """
            SELECT 1 FROM runs
            WHERE volume_id = ? AND target_layout_version = ?
            """,
            (volume_id, target_version),
        ).fetchone()
        if run is None:
            raise VersionConflictError(
                f"run for volume {volume_id!r} version {target_version} does not exist"
            )

    def _save_analysis_records(
        self, analysis: ExpansionAnalysis, *, replace_batches: bool
    ) -> None:
        volume_id = analysis.inputs.layout.volume_id
        source_version = analysis.inputs.layout.layout_version
        target_version = analysis.target_layout.layout_version
        layout = analysis.inputs.layout

        self.connection.execute(
            """
            INSERT OR REPLACE INTO layouts(
                volume_id, layout_version, kind, payload_json
            ) VALUES (?, ?, 'source', ?)
            """,
            (
                volume_id,
                source_version,
                stable_json(layout.to_dict(include_content=True)),
            ),
        )
        self.connection.execute(
            """
            INSERT OR REPLACE INTO layouts(
                volume_id, layout_version, kind, payload_json
            ) VALUES (?, ?, 'target', ?)
            """,
            (
                volume_id,
                target_version,
                stable_json(
                    analysis.target_layout.to_dict(include_content=True)
                ),
            ),
        )
        for stripe in layout.stripes:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO stripes(
                    volume_id, layout_version, phase, stripe_id,
                    data_block_ids_json, parity_block_id, disk_ids_json,
                    mapping_json
                ) VALUES (?, ?, 'source', ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    source_version,
                    str(stripe.stripe_id),
                    stable_json([block.block_id for block in stripe.data_blocks]),
                    stripe.parity_block.block_id
                    if stripe.parity_block is not None
                    else None,
                    stable_json(stripe.disk_ids),
                    stable_json(stripe.to_dict(include_content=False)),
                ),
            )
        for stripe in analysis.target_layout.stripes:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO stripes(
                    volume_id, layout_version, phase, stripe_id,
                    data_block_ids_json, parity_block_id, disk_ids_json,
                    mapping_json
                ) VALUES (?, ?, 'target', ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    str(stripe.stripe_id),
                    stable_json([block.block_id for block in stripe.data_blocks]),
                    stripe.parity_block.block_id
                    if stripe.parity_block is not None
                    else None,
                    stable_json(stripe.disk_ids),
                    stable_json(stripe.to_dict(include_content=False)),
                ),
            )

        for stripe in layout.stripes:
            for block in stripe.all_blocks():
                active = block.stored_active or b""
                self.connection.execute(
                    """
                    INSERT OR REPLACE INTO block_versions(
                        volume_id, layout_version, phase, block_id, stripe_id,
                        role, disk_id, position, logical_offset, length,
                        content_hash, content_hex, visibility, source_block_id,
                        snapshot_ids_json
                    ) VALUES (?, ?, 'source', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        volume_id,
                        source_version,
                        block.block_id,
                        str(block.stripe_id),
                        block.role,
                        block.disk_id,
                        block.position,
                        block.logical_offset,
                        block.length,
                        block.active_hash,
                        active.hex(),
                        (
                            "snapshot_only"
                            if block.snapshot_ids and block.copy_on_write
                            else "active"
                        ),
                        None,
                        stable_json(sorted(block.snapshot_ids)),
                    ),
                )
                if block.original_hash != block.active_hash:
                    self.connection.execute(
                        """
                        INSERT OR REPLACE INTO block_versions(
                            volume_id, layout_version, phase, block_id, stripe_id,
                            role, disk_id, position, logical_offset, length,
                            content_hash, content_hex, visibility,
                            source_block_id, snapshot_ids_json
                        ) VALUES (
                            ?, ?, 'source_original', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                            ?, ?
                        )
                        """,
                        (
                            volume_id,
                            source_version,
                            block.block_id,
                            str(block.stripe_id),
                            block.role,
                            block.disk_id,
                            block.position,
                            block.logical_offset,
                            block.length,
                            block.original_hash,
                            block.stored_original.hex(),
                            "snapshot_only" if block.snapshot_ids else "superseded",
                            None,
                            stable_json(sorted(block.snapshot_ids)),
                        ),
                    )
        for block in analysis.target_layout.all_blocks():
            self.connection.execute(
                """
                INSERT OR REPLACE INTO block_versions(
                    volume_id, layout_version, phase, block_id, stripe_id,
                    role, disk_id, position, logical_offset, length,
                    content_hash, content_hex, visibility, source_block_id,
                    snapshot_ids_json
                ) VALUES (?, ?, 'target', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    block.block_id,
                    str(block.stripe_id),
                    block.role,
                    block.disk_id,
                    block.position,
                    block.logical_offset,
                    block.length,
                    block.hash,
                    block.stored.hex(),
                    "active",
                    block.source_block_id,
                    stable_json(sorted(block.snapshot_ids)),
                ),
            )

        self.connection.execute(
            "DELETE FROM block_hashes WHERE volume_id = ? AND target_layout_version = ?",
            (volume_id, target_version),
        )
        for entry in analysis.hash_report["entries"]:
            self.connection.execute(
                """
                INSERT INTO block_hashes(
                    volume_id, target_layout_version, block_id, phase,
                    stripe_id, target_stripe_id, role, status, initial_status,
                    final_status, before_hash, after_hash, expected_hash,
                    source_block_id, recovery_status, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    entry["block_id"],
                    entry["phase"],
                    str(entry.get("stripe_id"))
                    if entry.get("stripe_id") is not None
                    else None,
                    str(entry.get("target_stripe_id"))
                    if entry.get("target_stripe_id") is not None
                    else None,
                    entry["role"],
                    entry["status"],
                    entry["initial_status"],
                    entry["final_status"],
                    entry.get("before_hash"),
                    entry.get("after_hash"),
                    entry.get("expected_hash"),
                    entry.get("source_block_id"),
                    entry["recovery_status"],
                    stable_json(entry),
                ),
            )

        self.connection.execute(
            """
            DELETE FROM snapshot_protections
            WHERE volume_id = ? AND target_layout_version = ?
            """,
            (volume_id, target_version),
        )
        for row in analysis.snapshot_protection["snapshots"]:
            self.connection.execute(
                """
                INSERT INTO snapshot_protections(
                    volume_id, target_layout_version, snapshot_id,
                    start_offset, end_offset, protected_block_ids_json,
                    block_count, before_hash, after_hash, content_unchanged,
                    details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    row["snapshot_id"],
                    row["start"],
                    row["end"],
                    stable_json(row["protected_block_ids"]),
                    row["block_count"],
                    row["before_hash"],
                    row["after_hash"],
                    1 if row["content_unchanged"] else 0,
                    stable_json(row),
                ),
            )

        ledger = analysis.capacity_ledger
        self.connection.execute(
            """
            INSERT OR REPLACE INTO capacity_ledgers(
                volume_id, target_layout_version,
                source_effective_data_capacity_bytes,
                target_effective_data_capacity_bytes,
                target_usable_capacity_bytes, migration_total_bytes,
                parity_recomputed_count, snapshot_protected_block_count,
                excluded_reclaim_block_count, ledger_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                volume_id,
                target_version,
                ledger["source_effective_data_capacity_bytes"],
                ledger["target_effective_data_capacity_bytes"],
                ledger["target_usable_capacity_bytes"],
                ledger["migration_total_bytes"],
                ledger["parity_recomputed_count"],
                ledger["snapshot_protected_block_count"],
                ledger["excluded_reclaim_block_count"],
                stable_json(ledger),
            ),
        )
        self.connection.execute(
            "DELETE FROM recovery_results WHERE volume_id = ? AND target_layout_version = ?",
            (volume_id, target_version),
        )
        for result in analysis.recovery_results["stripes"]:
            self.connection.execute(
                """
                INSERT INTO recovery_results(
                    volume_id, target_layout_version, new_stripe_id,
                    status, details_json
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    str(result["new_stripe_id"]),
                    result["status"],
                    stable_json(result),
                ),
            )
        self.connection.execute(
            "DELETE FROM parity_changes WHERE volume_id = ? AND target_layout_version = ?",
            (volume_id, target_version),
        )
        for row in analysis.parity_summaries:
            self.connection.execute(
                """
                INSERT OR REPLACE INTO parity_changes(
                    volume_id, target_layout_version, old_stripe_id,
                    new_stripe_id, old_parity_block_id, new_parity_block_id,
                    before_hash, after_hash, changed, recomputed, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    str(row["old_stripe_id"]),
                    str(row["new_stripe_id"]),
                    row.get("old_parity_block_id"),
                    row.get("new_parity_block_id"),
                    row.get("before_hash"),
                    row.get("after_hash"),
                    1 if row.get("changed") else 0,
                    1 if row.get("recomputed") else 0,
                    stable_json(row),
                ),
            )
        self.connection.execute(
            "DELETE FROM anomaly_blocks WHERE volume_id = ? AND target_layout_version = ?",
            (volume_id, target_version),
        )
        for anomaly in analysis.anomalies:
            self.connection.execute(
                """
                INSERT INTO anomaly_blocks(
                    volume_id, target_layout_version, stripe_id, block_id,
                    position, disk_id, reason, detail
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    str(anomaly["stripe_id"])
                    if anomaly.get("stripe_id") is not None
                    else None,
                    str(anomaly["block_id"])
                    if anomaly.get("block_id") is not None
                    else None,
                    anomaly.get("position"),
                    anomaly.get("disk_id"),
                    anomaly["reason"],
                    anomaly["detail"],
                ),
            )
        self.connection.execute(
            "DELETE FROM active_write_outcomes WHERE volume_id = ? AND target_layout_version = ?",
            (volume_id, target_version),
        )
        for outcome in analysis.write_outcomes:
            self.connection.execute(
                """
                INSERT INTO active_write_outcomes(
                    volume_id, target_layout_version, write_id, sequence,
                    logical_offset, length, handling, batch_numbers_json,
                    details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    volume_id,
                    target_version,
                    outcome["write_id"],
                    outcome["sequence"],
                    outcome["logical_offset"],
                    outcome["length"],
                    outcome["handling"],
                    stable_json(outcome["batch_numbers"]),
                    stable_json(outcome),
                ),
            )

        if replace_batches:
            self.connection.execute(
                """
                DELETE FROM batch_plans
                WHERE volume_id = ? AND target_layout_version = ?
                """,
                (volume_id, target_version),
            )
            self.connection.execute(
                """
                DELETE FROM batch_positions
                WHERE volume_id = ? AND target_layout_version = ?
                """,
                (volume_id, target_version),
            )
            for batch in analysis.batch_plan["batches"]:
                self.connection.execute(
                    """
                    INSERT INTO batch_plans(
                        volume_id, target_layout_version, batch_no,
                        start_stripe_index, stripe_ids_json, total_bytes,
                        data_bytes, parity_recomputed_count, plan_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        volume_id,
                        target_version,
                        batch["batch_no"],
                        batch["start_stripe_index"],
                        stable_json(batch["old_stripe_ids"]),
                        batch["total_bytes"],
                        batch["data_bytes"],
                        batch["parity_recomputed_count"],
                        stable_json(batch),
                    ),
                )
                self.connection.execute(
                    """
                    INSERT INTO batch_positions(
                        volume_id, target_layout_version, batch_no,
                        completed, migrated_stripe_ids_json,
                        completed_data_blocks_json, parity_recomputed,
                        parity_block_ids_json, next_stripe_index,
                        next_batch_no, bytes_total, status, updated_at
                    ) VALUES (?, ?, ?, 0, '[]', '[]', 0, '[]', ?, ?, ?, ?, ?)
                    """,
                    (
                        volume_id,
                        target_version,
                        batch["batch_no"],
                        batch["next_stripe_index"],
                        batch["next_batch_no"],
                        batch["total_bytes"],
                        "pending",
                        _utc_now(),
                    ),
                )

    def _delete_run_records(self, volume_id: str, target_version: int) -> None:
        run = self.connection.execute(
            """
            SELECT source_layout_version FROM runs
            WHERE volume_id = ? AND target_layout_version = ?
            """,
            (volume_id, target_version),
        ).fetchone()
        if run is None:
            return
        for table in (
            "batch_plans",
            "batch_positions",
            "block_hashes",
            "snapshot_protections",
            "capacity_ledgers",
            "recovery_results",
            "parity_changes",
            "anomaly_blocks",
            "active_write_outcomes",
        ):
            self.connection.execute(
                f"DELETE FROM {table} "
                "WHERE volume_id = ? AND target_layout_version = ?",
                (volume_id, target_version),
            )
        self.connection.execute(
            """
            DELETE FROM block_versions
            WHERE volume_id = ? AND layout_version = ?
            """,
            (volume_id, target_version),
        )
        self.connection.execute(
            """
            DELETE FROM stripes
            WHERE volume_id = ? AND layout_version = ?
            """,
            (volume_id, target_version),
        )
        self.connection.execute(
            """
            DELETE FROM layouts
            WHERE volume_id = ? AND layout_version = ?
            """,
            (volume_id, target_version),
        )
        self.connection.execute(
            """
            DELETE FROM runs
            WHERE volume_id = ? AND target_layout_version = ?
            """,
            (volume_id, target_version),
        )

    def completed_batch_numbers(
        self, volume_id: str, target_version: int
    ) -> list[int]:
        rows = self.connection.execute(
            """
            SELECT batch_no FROM batch_positions
            WHERE volume_id = ? AND target_layout_version = ? AND completed = 1
            ORDER BY batch_no
            """,
            (volume_id, target_version),
        ).fetchall()
        return [int(row["batch_no"]) for row in rows]

    def latest_completed_batch(
        self, volume_id: str
    ) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT bp.*, r.source_layout_version
            FROM batch_positions bp
            JOIN runs r
              ON r.volume_id = bp.volume_id
             AND r.target_layout_version = bp.target_layout_version
            WHERE bp.volume_id = ? AND bp.completed = 1
            ORDER BY bp.target_layout_version DESC, bp.batch_no DESC
            LIMIT 1
            """,
            (volume_id,),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_batches(
        self, volume_id: str, target_version: int
    ) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT * FROM batch_positions
            WHERE volume_id = ? AND target_layout_version = ?
            ORDER BY batch_no
            """,
            (volume_id, target_version),
        ).fetchall()
        return [dict(row) for row in rows]

    def complete_batch(
        self,
        volume_id: str,
        target_version: int,
        batch: dict[str, Any],
    ) -> bool:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self._guard_version(volume_id, target_version)
            row = self.connection.execute(
                """
                SELECT completed FROM batch_positions
                WHERE volume_id = ? AND target_layout_version = ? AND batch_no = ?
                """,
                (volume_id, target_version, batch["batch_no"]),
            ).fetchone()
            if row is None:
                raise VersionConflictError(
                    f"batch {batch['batch_no']} does not exist for "
                    f"volume {volume_id!r} version {target_version}"
                )
            if int(row["completed"]) == 1:
                self.connection.commit()
                return False
            persisted = self.connection.execute(
                """
                SELECT stripe_ids_json, total_bytes FROM batch_plans
                WHERE volume_id = ? AND target_layout_version = ? AND batch_no = ?
                """,
                (volume_id, target_version, batch["batch_no"]),
            ).fetchone()
            if persisted is None:
                raise VersionConflictError(
                    f"batch plan {batch['batch_no']} is missing"
                )
            persisted_ids = json.loads(persisted["stripe_ids_json"])
            if persisted_ids != batch["old_stripe_ids"]:
                raise VersionConflictError(
                    f"batch {batch['batch_no']} no longer matches its persisted plan"
                )
            if int(persisted["total_bytes"]) != int(batch["total_bytes"]):
                raise VersionConflictError(
                    f"batch {batch['batch_no']} byte total changed"
                )
            self.connection.execute(
                """
                UPDATE batch_positions SET
                    completed = 1,
                    migrated_stripe_ids_json = ?,
                    completed_data_blocks_json = ?,
                    parity_recomputed = ?,
                    parity_block_ids_json = ?,
                    next_stripe_index = ?,
                    next_batch_no = ?,
                    bytes_total = ?,
                    status = 'completed',
                    updated_at = ?
                WHERE volume_id = ? AND target_layout_version = ? AND batch_no = ?
                """,
                (
                    stable_json(batch["old_stripe_ids"]),
                    stable_json(batch["completed_data_blocks"]),
                    1 if batch["parity_recomputed"] else 0,
                    stable_json(batch["parity_block_ids"]),
                    batch["next_stripe_index"],
                    batch["next_batch_no"],
                    batch["total_bytes"],
                    _utc_now(),
                    volume_id,
                    target_version,
                    batch["batch_no"],
                ),
            )
            self.connection.execute(
                """
                UPDATE runs SET status = 'running', updated_at = ?
                WHERE volume_id = ? AND target_layout_version = ?
                """,
                (_utc_now(), volume_id, target_version),
            )
            self.connection.commit()
            return True
        except Exception:
            self.connection.rollback()
            raise

    def mark_complete(self, volume_id: str, target_version: int) -> None:
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            self._guard_version(volume_id, target_version)
            pending = self.connection.execute(
                """
                SELECT COUNT(*) AS count FROM batch_positions
                WHERE volume_id = ? AND target_layout_version = ? AND completed = 0
                """,
                (volume_id, target_version),
            ).fetchone()
            if pending is not None and int(pending["count"]) != 0:
                raise VersionConflictError("cannot complete a run with pending batches")
            self.connection.execute(
                """
                UPDATE runs SET status = 'complete', updated_at = ?
                WHERE volume_id = ? AND target_layout_version = ?
                """,
                (_utc_now(), volume_id, target_version),
            )
            self.connection.commit()
        except Exception:
            self.connection.rollback()
            raise

    def get_run(self, volume_id: str, target_version: int) -> dict[str, Any] | None:
        row = self.connection.execute(
            """
            SELECT * FROM runs
            WHERE volume_id = ? AND target_layout_version = ?
            """,
            (volume_id, target_version),
        ).fetchone()
        return dict(row) if row is not None else None

    def get_hash_report(
        self, volume_id: str, target_version: int
    ) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT * FROM block_hashes
            WHERE volume_id = ? AND target_layout_version = ?
            ORDER BY phase, stripe_id, role, block_id
            """,
            (volume_id, target_version),
        ).fetchall()
        return [dict(row) for row in rows]

    def get_snapshot_protection(
        self, volume_id: str, target_version: int
    ) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT * FROM snapshot_protections
            WHERE volume_id = ? AND target_layout_version = ?
            ORDER BY start_offset, end_offset, snapshot_id
            """,
            (volume_id, target_version),
        ).fetchall()
        return [dict(row) for row in rows]

