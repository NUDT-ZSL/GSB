"""SQLite 版本化快照：打包表、位置编号、掩码、丢弃/延后清单与
一致性核对结果的持久化，以及按版本回读还原。

版本标识 ``version_id = v_<config_digest[:16]>``，配置摘要覆盖全部
生成/装箱参数；同一配置重跑时在一个事务内按版本整体删除并重建
（幂等替换），不同配置的版本共存，因此可以回读旧版本并还原当时的
丢弃原因与段编号。SQLite 仅使用标准库 ``sqlite3``。
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from . import errors as ec
from .config import Config
from .mask import check_block_mask, mask_sha256
from .positions import check_position_sequence
from .samples import Manifest, ValidationResult
from .packing import PackingResult
from .reference import SegmentComparison


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS snapshot_versions (
        version_id TEXT PRIMARY KEY,
        config_digest TEXT NOT NULL,
        batch_plan_sha256 TEXT NOT NULL,
        manifest_sha256 TEXT NOT NULL,
        seed INTEGER NOT NULL,
        config_json TEXT NOT NULL,
        created_at_utc TEXT NOT NULL,
        run_id TEXT NOT NULL,
        n_samples INTEGER NOT NULL,
        n_batches INTEGER NOT NULL,
        status TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS batches (
        version_id TEXT NOT NULL,
        batch_id TEXT NOT NULL,
        batch_index INTEGER NOT NULL,
        budget INTEGER NOT NULL,
        budget_kind TEXT,
        used_tokens INTEGER NOT NULL,
        remaining_tokens INTEGER NOT NULL,
        sequence_length INTEGER NOT NULL,
        segment_count INTEGER NOT NULL,
        within_budget INTEGER NOT NULL,
        task_mix_json TEXT NOT NULL,
        capacity_event_json TEXT,
        PRIMARY KEY (version_id, batch_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS segments (
        version_id TEXT NOT NULL,
        batch_id TEXT NOT NULL,
        segment_index INTEGER NOT NULL,
        sample_id TEXT NOT NULL,
        source_loan_batch TEXT NOT NULL,
        task_type TEXT NOT NULL,
        tier TEXT,
        segment_length INTEGER NOT NULL,
        start_index INTEGER NOT NULL,
        end_index INTEGER NOT NULL,
        global_offset INTEGER NOT NULL,
        PRIMARY KEY (version_id, batch_id, segment_index)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS positions (
        version_id TEXT NOT NULL,
        batch_id TEXT NOT NULL,
        sequence_length INTEGER NOT NULL,
        position_ids_json TEXT NOT NULL,
        global_indices_json TEXT NOT NULL,
        position_check_json TEXT NOT NULL,
        PRIMARY KEY (version_id, batch_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS masks (
        version_id TEXT NOT NULL,
        batch_id TEXT NOT NULL,
        shape_json TEXT NOT NULL,
        dtype TEXT NOT NULL,
        mask_blob BLOB NOT NULL,
        mask_sha256 TEXT NOT NULL,
        mask_check_json TEXT NOT NULL,
        PRIMARY KEY (version_id, batch_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS attempt_events (
        version_id TEXT NOT NULL,
        event_seq INTEGER NOT NULL,
        sample_id TEXT NOT NULL,
        batch_id TEXT NOT NULL,
        batch_index INTEGER NOT NULL,
        attempt_index INTEGER NOT NULL,
        reason_code INTEGER NOT NULL,
        reason_name TEXT NOT NULL,
        reason TEXT NOT NULL,
        batch_budget INTEGER NOT NULL,
        remaining_budget INTEGER NOT NULL,
        sample_length INTEGER NOT NULL,
        outcome TEXT NOT NULL,
        terminal_kind TEXT,
        PRIMARY KEY (version_id, event_seq)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS unpacked_samples (
        version_id TEXT NOT NULL,
        sample_id TEXT NOT NULL,
        list_kind TEXT NOT NULL,
        task_type TEXT NOT NULL,
        source_loan_batch TEXT NOT NULL,
        tier TEXT,
        sample_length INTEGER NOT NULL,
        attempt_count INTEGER NOT NULL,
        last_batch_id TEXT,
        last_batch_index INTEGER,
        last_batch_budget INTEGER,
        last_remaining_budget INTEGER,
        reason_code INTEGER,
        reason_name TEXT,
        reason TEXT,
        terminal_kind TEXT,
        PRIMARY KEY (version_id, sample_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS illegal_samples (
        version_id TEXT NOT NULL,
        entry_index INTEGER NOT NULL,
        sample_id TEXT,
        error_code INTEGER NOT NULL,
        error_name TEXT NOT NULL,
        reason TEXT NOT NULL,
        raw_entry_json TEXT NOT NULL,
        PRIMARY KEY (version_id, entry_index)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS consistency_results (
        version_id TEXT NOT NULL,
        batch_id TEXT NOT NULL,
        batch_index INTEGER NOT NULL,
        segment_index INTEGER NOT NULL,
        sample_id TEXT NOT NULL,
        matched INTEGER NOT NULL,
        position_match INTEGER NOT NULL,
        mask_match INTEGER NOT NULL,
        output_match INTEGER NOT NULL,
        max_output_abs_diff REAL NOT NULL,
        first_diff_code INTEGER,
        first_diff_name TEXT,
        first_diff_field TEXT,
        first_diff_json TEXT,
        PRIMARY KEY (version_id, batch_id, segment_index)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS consistency_summary (
        version_id TEXT PRIMARY KEY,
        total_segments_compared INTEGER NOT NULL,
        matched_segments INTEGER NOT NULL,
        mismatched_segments INTEGER NOT NULL,
        all_match INTEGER NOT NULL,
        reference_samples_computed INTEGER NOT NULL,
        first_divergence_json TEXT,
        diff_code_counts_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS snapshot_meta (
        version_id TEXT NOT NULL,
        key TEXT NOT NULL,
        value TEXT NOT NULL,
        PRIMARY KEY (version_id, key)
    )
    """,
]

VERSIONED_TABLES = [
    "consistency_results",
    "consistency_summary",
    "illegal_samples",
    "unpacked_samples",
    "attempt_events",
    "masks",
    "positions",
    "segments",
    "batches",
    "snapshot_versions",
    "snapshot_meta",
]


@dataclass
class BatchArrayData:
    batch_id: str
    position_ids: np.ndarray
    global_indices: np.ndarray
    mask: np.ndarray
    position_check: dict[str, Any]
    mask_check: dict[str, Any]


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    for statement in SCHEMA_STATEMENTS:
        conn.execute(statement)
    conn.commit()
    return conn


def _sha256_json(payload: Any) -> str:
    return __import__("hashlib").sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
            "utf-8"
        )
    ).hexdigest()


def write_snapshot(
    db_path: str | Path,
    *,
    config: Config,
    manifest: Manifest,
    validation: ValidationResult,
    packing: PackingResult,
    comparisons: list[SegmentComparison],
    consistency_summary: dict[str, Any],
    batch_arrays: dict[str, BatchArrayData],
    created_at_utc: str,
    run_id: str,
    extra_meta: dict[str, str] | None = None,
) -> str:
    """整版本替换写入快照，返回 version_id。"""
    version_id = config.version_id
    conn = connect(db_path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        for table in VERSIONED_TABLES:
            conn.execute(f"DELETE FROM {table} WHERE version_id = ?", (version_id,))

        batch_plan_sha = _sha256_json([b.to_dict() for b in manifest.budgets])
        manifest_sha = _sha256_json(manifest.to_manifest_dict()["samples"])

        conn.execute(
            """
            INSERT INTO snapshot_versions
              (version_id, config_digest, batch_plan_sha256, manifest_sha256,
               seed, config_json, created_at_utc, run_id, n_samples, n_batches, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                config.digest(),
                batch_plan_sha,
                manifest_sha,
                config.seed,
                config.canonical_json(),
                created_at_utc,
                run_id,
                len(manifest.samples),
                len(manifest.budgets),
                "COMPLETE" if consistency_summary["all_match"] else "CONSISTENCY_DIFF",
            ),
        )

        for batch in packing.batches:
            mix = batch.task_mix(config)
            conn.execute(
                """
                INSERT INTO batches
                  (version_id, batch_id, batch_index, budget, budget_kind,
                   used_tokens, remaining_tokens, sequence_length, segment_count,
                   within_budget, task_mix_json, capacity_event_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    batch.budget.batch_id,
                    batch.budget.batch_index,
                    batch.budget.budget,
                    batch.budget.budget_kind,
                    batch.used_tokens,
                    batch.budget.budget - batch.used_tokens,
                    batch.sequence_length,
                    len(batch.segments),
                    1 if batch.used_tokens <= batch.budget.budget else 0,
                    json.dumps(mix, ensure_ascii=False),
                    json.dumps(batch.capacity_event.to_dict(), ensure_ascii=False)
                    if batch.capacity_event
                    else None,
                ),
            )
            for seg in batch.segments:
                conn.execute(
                    """
                    INSERT INTO segments
                      (version_id, batch_id, segment_index, sample_id,
                       source_loan_batch, task_type, tier, segment_length,
                       start_index, end_index, global_offset)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version_id,
                        seg.batch_id,
                        seg.segment_index,
                        seg.sample_id,
                        seg.source_batch_id,
                        seg.task_type,
                        seg.tier,
                        seg.length,
                        seg.start,
                        seg.end,
                        seg.global_offset,
                    ),
                )

        for batch_id, array_data in batch_arrays.items():
            conn.execute(
                """
                INSERT INTO positions
                  (version_id, batch_id, sequence_length, position_ids_json,
                   global_indices_json, position_check_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    batch_id,
                    int(array_data.position_ids.shape[0]),
                    json.dumps(array_data.position_ids.tolist()),
                    json.dumps(array_data.global_indices.tolist()),
                    json.dumps(array_data.position_check, ensure_ascii=False),
                ),
            )
            mask_bytes = np.ascontiguousarray(array_data.mask, dtype=np.uint8).tobytes()
            conn.execute(
                """
                INSERT INTO masks
                  (version_id, batch_id, shape_json, dtype, mask_blob,
                   mask_sha256, mask_check_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    batch_id,
                    json.dumps(list(array_data.mask.shape)),
                    "bool->uint8",
                    sqlite3.Binary(mask_bytes),
                    mask_sha256(array_data.mask),
                    json.dumps(array_data.mask_check, ensure_ascii=False),
                ),
            )

        for event in packing.events:
            conn.execute(
                """
                INSERT INTO attempt_events
                  (version_id, event_seq, sample_id, batch_id, batch_index,
                   attempt_index, reason_code, reason_name, reason, batch_budget,
                   remaining_budget, sample_length, outcome, terminal_kind)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    event.event_seq,
                    event.sample_id,
                    event.batch_id,
                    event.batch_index,
                    event.attempt_index,
                    event.reason_code,
                    event.reason_name,
                    event.reason,
                    event.batch_budget,
                    event.remaining_budget,
                    event.sample_length,
                    event.outcome,
                    event.terminal_kind,
                ),
            )

        for record in [*packing.dropped, *packing.deferred]:
            conn.execute(
                """
                INSERT INTO unpacked_samples
                  (version_id, sample_id, list_kind, task_type, source_loan_batch,
                   tier, sample_length, attempt_count, last_batch_id,
                   last_batch_index, last_batch_budget, last_remaining_budget,
                   reason_code, reason_name, reason, terminal_kind)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    record.sample_id,
                    record.list_kind,
                    record.task_type,
                    record.source_batch_id,
                    record.tier,
                    record.sample_length,
                    record.attempt_count,
                    record.last_batch_id,
                    record.last_batch_index,
                    record.last_batch_budget,
                    record.last_remaining_budget,
                    record.reason_code,
                    record.reason_name,
                    record.reason,
                    record.terminal_kind,
                ),
            )

        for illegal in validation.illegal:
            conn.execute(
                """
                INSERT INTO illegal_samples
                  (version_id, entry_index, sample_id, error_code, error_name,
                   reason, raw_entry_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    illegal.entry_index,
                    illegal.sample_id,
                    illegal.error_code,
                    illegal.error_name,
                    illegal.reason,
                    json.dumps(illegal.raw, ensure_ascii=False, default=str),
                ),
            )

        for comparison in comparisons:
            diff = comparison.first_diff
            conn.execute(
                """
                INSERT INTO consistency_results
                  (version_id, batch_id, batch_index, segment_index, sample_id,
                   matched, position_match, mask_match, output_match,
                   max_output_abs_diff, first_diff_code, first_diff_name,
                   first_diff_field, first_diff_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version_id,
                    comparison.batch_id,
                    comparison.batch_index,
                    comparison.segment_index,
                    comparison.sample_id,
                    1 if comparison.matched else 0,
                    1 if comparison.position_match else 0,
                    1 if comparison.mask_match else 0,
                    1 if comparison.output_match else 0,
                    comparison.max_output_abs_diff,
                    diff.get("code") if diff else None,
                    diff.get("code_name") if diff else None,
                    diff.get("field") if diff else None,
                    json.dumps(diff, ensure_ascii=False) if diff else None,
                ),
            )

        conn.execute(
            """
            INSERT INTO consistency_summary
              (version_id, total_segments_compared, matched_segments,
               mismatched_segments, all_match, reference_samples_computed,
               first_divergence_json, diff_code_counts_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                version_id,
                consistency_summary["total_segments_compared"],
                consistency_summary["matched_segments"],
                consistency_summary["mismatched_segments"],
                1 if consistency_summary["all_match"] else 0,
                consistency_summary["reference_samples_computed"],
                json.dumps(consistency_summary.get("first_divergence"), ensure_ascii=False),
                json.dumps(consistency_summary.get("diff_code_counts", {}), ensure_ascii=False),
            ),
        )

        meta_items = {
            "config_canonical_json": config.canonical_json(),
            "coverage_json": json.dumps(packing.coverage_check(), ensure_ascii=False),
            "packing_summary_json": json.dumps(packing.summary(config), ensure_ascii=False),
            **(extra_meta or {}),
        }
        for key, value in meta_items.items():
            conn.execute(
                "INSERT INTO snapshot_meta (version_id, key, value) VALUES (?, ?, ?)",
                (version_id, key, str(value)),
            )

        conn.commit()
        return version_id
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def list_versions(db_path: str | Path) -> list[dict[str, Any]]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            """
            SELECT version_id, config_digest, seed, created_at_utc, run_id,
                   n_samples, n_batches, status
            FROM snapshot_versions ORDER BY created_at_utc, version_id
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def readback_version(db_path: str | Path, version_id: str) -> dict[str, Any]:
    """回读指定版本并重建位置/掩码/清单，执行不变量复核。"""
    conn = connect(db_path)
    try:
        version_row = conn.execute(
            "SELECT * FROM snapshot_versions WHERE version_id = ?", (version_id,)
        ).fetchone()
        if version_row is None:
            raise KeyError(f"version {version_id!r} not found in {db_path}")
        version = dict(version_row)
        config = Config.from_dict(json.loads(version["config_json"]))

        batches: list[dict[str, Any]] = []
        readback_checks: list[dict[str, Any]] = []
        batch_rows = conn.execute(
            "SELECT * FROM batches WHERE version_id=? ORDER BY batch_index",
            (version_id,),
        ).fetchall()
        for batch_row in batch_rows:
            batch = dict(batch_row)
            seg_rows = conn.execute(
                "SELECT * FROM segments WHERE version_id=? AND batch_id=? "
                "ORDER BY segment_index",
                (version_id, batch["batch_id"]),
            ).fetchall()
            segments = [dict(row) for row in seg_rows]
            pos_row = conn.execute(
                "SELECT * FROM positions WHERE version_id=? AND batch_id=?",
                (version_id, batch["batch_id"]),
            ).fetchone()
            mask_row = conn.execute(
                "SELECT * FROM masks WHERE version_id=? AND batch_id=?",
                (version_id, batch["batch_id"]),
            ).fetchone()
            position_ids = np.asarray(json.loads(pos_row["position_ids_json"]), dtype=np.int64)
            shape = json.loads(mask_row["shape_json"])
            mask = np.frombuffer(mask_row["mask_blob"], dtype=np.uint8).reshape(shape).astype(bool)
            lengths = [seg["segment_length"] for seg in segments]
            pos_check = check_position_sequence(lengths, position_ids)
            mask_check = check_block_mask(lengths, mask)
            readback_checks.append(
                {
                    "batch_id": batch["batch_id"],
                    "position_all_reset_contiguous": pos_check["all_reset_contiguous"],
                    "mask_full_match_truth": mask_check["full_matrix_matches_truth"],
                    "mask_all_off_block_invisible": mask_check["all_off_block_invisible"],
                    "mask_sha256_match": mask_sha256(mask) == mask_row["mask_sha256"],
                }
            )
            batches.append(
                {
                    "batch": batch,
                    "segments": segments,
                    "position_ids": position_ids.tolist(),
                    "global_indices": json.loads(pos_row["global_indices_json"]),
                    "mask_shape": shape,
                    "mask": mask,
                    "mask_sha256": mask_row["mask_sha256"],
                    "position_check": pos_check,
                    "mask_check": mask_check,
                }
            )

        events = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM attempt_events WHERE version_id=? ORDER BY event_seq",
                (version_id,),
            ).fetchall()
        ]
        unpacked = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM unpacked_samples WHERE version_id=? ORDER BY list_kind, sample_id",
                (version_id,),
            ).fetchall()
        ]
        illegal = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM illegal_samples WHERE version_id=? ORDER BY entry_index",
                (version_id,),
            ).fetchall()
        ]
        consistency = [
            dict(row)
            for row in conn.execute(
                "SELECT * FROM consistency_results WHERE version_id=? "
                "ORDER BY batch_index, segment_index",
                (version_id,),
            ).fetchall()
        ]
        summary_row = conn.execute(
            "SELECT * FROM consistency_summary WHERE version_id=?", (version_id,)
        ).fetchone()
        consistency_summary = dict(summary_row) if summary_row else None
        meta = {
            row["key"]: row["value"]
            for row in conn.execute(
                "SELECT key, value FROM snapshot_meta WHERE version_id=?", (version_id,)
            ).fetchall()
        }

        dropped = [row for row in unpacked if row["list_kind"] == ec.LIST_DROPPED]
        deferred = [row for row in unpacked if row["list_kind"] == ec.LIST_DEFERRED]
        checks_ok = all(
            item["position_all_reset_contiguous"]
            and item["mask_full_match_truth"]
            and item["mask_all_off_block_invisible"]
            and item["mask_sha256_match"]
            for item in readback_checks
        )
        return {
            "version": version,
            "config": config.to_dict(),
            "batches": batches,
            "attempt_events": events,
            "dropped_samples": dropped,
            "deferred_samples": deferred,
            "illegal_samples": illegal,
            "consistency_results": consistency,
            "consistency_summary": consistency_summary,
            "meta": meta,
            "readback_checks": readback_checks,
            "readback_all_ok": checks_ok,
        }
    finally:
        conn.close()
