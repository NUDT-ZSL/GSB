from __future__ import annotations

import json
import os
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .db import (
    apply_page_images,
    committed_play_events_between,
    compare_stats,
    copy_database,
    quick_check,
    sha256_file,
    stats_from_path,
    write_json,
)
from .wal import (
    RECORD_BEGIN,
    RECORD_COMMIT,
    RECORD_PAGE,
    RECORD_ROLLBACK,
    WalCatalog,
    WalRecord,
    parse_wal_directory,
)


class RecoveryError(RuntimeError):
    pass


@dataclass
class ActiveTransaction:
    txn_id: int
    label: str
    begin_time: int
    begin_segment_id: int
    pages: dict[int, bytes] = field(default_factory=dict)
    page_records: int = 0

    def report(self) -> dict[str, Any]:
        return {
            "txn_id": self.txn_id,
            "label": self.label,
            "begin_logical_time": self.begin_time,
            "begin_segment_id": self.begin_segment_id,
            "buffered_pages": sorted(self.pages),
            "page_record_count": self.page_records,
        }


def parse_target_time(operation_log: dict[str, Any], value: str | int | None) -> int:
    if value is None or str(value).lower() == "auto":
        return int(operation_log["recovery_target_time"]["logical_time"])
    text = str(value).strip()
    try:
        return int(text)
    except ValueError:
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError as exc:
        raise RecoveryError(
            f"target must be an integer logical time or ISO-8601 timestamp: {value}"
        ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    base_text = str(operation_log["base_epoch_utc"]).replace("Z", "+00:00")
    base = datetime.fromisoformat(base_text)
    return int((parsed - base).total_seconds() * 1000)


def _load_json(path: Path) -> dict[str, Any]:
    try:
        with path.open("r", encoding="utf-8") as handle:
            value = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise RecoveryError(f"cannot read {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RecoveryError(f"{path} does not contain a JSON object")
    return value


def _reserve_run_directory(recoveries_dir: Path) -> tuple[str, Path]:
    recoveries_dir.mkdir(parents=True, exist_ok=True)
    index = 1
    while True:
        run_id = f"run-{index:04d}"
        run_dir = recoveries_dir / run_id
        try:
            run_dir.mkdir()
        except FileExistsError:
            index += 1
            continue
        return run_id, run_dir


def _record_recovery(
    recoveries_dir: Path,
    report: dict[str, Any],
) -> None:
    registry_path = recoveries_dir / "registry.jsonl"
    entry = {
        "run_id": report["run_id"],
        "recorded_at_utc": datetime.now(timezone.utc)
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z"),
        "target_logical_time": report["target"]["logical_time"],
        "wal_end_segment_id": report["replay"]["last_applied_segment_id"],
        "source_backup_sha256": report["source_backup"]["sha256"],
        "snapshot_path": report["snapshot"]["path"],
        "snapshot_sha256": report["snapshot"]["sha256"],
        "all_tables_match": report["validation"]["all_tables_match"],
        "deleted_event_count": len(report["deleted_events"]),
    }
    with registry_path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(
            json.dumps(entry, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
            + "\n"
        )
        handle.flush()
        os.fsync(handle.fileno())
    write_json(
        recoveries_dir / "latest.json",
        {
            "run_id": report["run_id"],
            "report_path": report["report_path"],
            "snapshot_path": report["snapshot"]["path"],
        },
    )


def _transaction_reports(
    active_at_stop: dict[int, ActiveTransaction],
    committed: list[dict[str, Any]],
    rolled_back: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "committed_transactions": committed,
        "rolled_back_transactions": rolled_back,
        "discarded_open_transactions": [
            active_at_stop[txn_id].report() for txn_id in sorted(active_at_stop)
        ],
    }


def _validate_timeline_continuity(
    catalog: WalCatalog,
    last_applied: WalRecord | None,
) -> list[str]:
    warnings: list[str] = []
    if last_applied is None:
        return warnings
    for segment in catalog.unusable_segments:
        if segment.segment_id <= last_applied.segment_id:
            warnings.append(
                f"unusable segment {segment.segment_id} precedes or overlaps "
                f"last applied segment {last_applied.segment_id}"
            )
    return warnings


def recover_scenario(
    scenario: str | os.PathLike[str],
    *,
    target: str | int | None = None,
    allow_timeline_gaps: bool = False,
) -> dict[str, Any]:
    root = Path(scenario).resolve()
    manifest = _load_json(root / "manifest.json")
    operation_log = _load_json(root / "operation_log.json")
    expected = _load_json(root / "expected_recovery.json")

    page_size = int(manifest["database"]["page_size"])
    page_limit = int(manifest["database"]["page_limit"])
    base_path = root / str(manifest["source_backup"]["path"])
    if not base_path.exists():
        raise RecoveryError(f"base backup is missing: {base_path}")
    source_digest = sha256_file(base_path)
    if source_digest != manifest["source_backup"]["sha256"]:
        raise RecoveryError("base backup checksum does not match manifest")
    with sqlite3.connect(base_path) as base_conn:
        actual_page_size = int(
            base_conn.execute("PRAGMA page_size").fetchone()[0]
        )
        base_page_count = int(
            base_conn.execute("PRAGMA page_count").fetchone()[0]
        )
        base_integrity = str(
            base_conn.execute("PRAGMA quick_check").fetchone()[0]
        )
    if actual_page_size != page_size:
        raise RecoveryError(
            f"base backup page size {actual_page_size} does not match "
            f"manifest {page_size}"
        )
    if base_page_count > page_limit:
        raise RecoveryError(
            f"base backup page count {base_page_count} exceeds WAL page limit "
            f"{page_limit}"
        )
    if base_integrity != "ok":
        raise RecoveryError(
            f"base backup failed SQLite integrity check: {base_integrity}"
        )

    target_time = parse_target_time(operation_log, target)
    deletion_time = int(operation_log["deletion_time"]["logical_time"])

    catalog = parse_wal_directory(
        root / "wal",
        base_page_size=page_size,
        page_limit=page_limit,
    )
    if not catalog.timeline:
        raise RecoveryError("no usable WAL records were found")

    recoveries_dir = root / "recoveries"
    run_id, run_dir = _reserve_run_directory(recoveries_dir)
    snapshot_path = run_dir / "snapshot.sqlite3"
    copy_database(base_path, snapshot_path)

    active: dict[int, ActiveTransaction] = {}
    committed: list[dict[str, Any]] = []
    rolled_back: list[dict[str, Any]] = []
    last_applied: WalRecord | None = None
    overflow: WalRecord | None = None
    records_examined = 0
    records_processed = 0

    try:
        for record in catalog.timeline:
            if record.logical_time > target_time:
                overflow = record
                break
            records_examined += 1
            metadata = record.metadata()
            if record.record_type == RECORD_BEGIN:
                if record.txn_id in active:
                    raise RecoveryError(
                        f"duplicate BEGIN for transaction {record.txn_id} "
                        f"in segment {record.segment_id}"
                    )
                active[record.txn_id] = ActiveTransaction(
                    txn_id=record.txn_id,
                    label=str(metadata.get("label", "")),
                    begin_time=record.logical_time,
                    begin_segment_id=record.segment_id,
                )
            elif record.record_type == RECORD_PAGE:
                transaction = active.get(record.txn_id)
                if transaction is None:
                    raise RecoveryError(
                        f"PAGE for transaction {record.txn_id} without active BEGIN "
                        f"in segment {record.segment_id}"
                    )
                transaction.pages[record.page_no] = record.payload
                transaction.page_records += 1
            elif record.record_type == RECORD_COMMIT:
                transaction = active.pop(record.txn_id, None)
                if transaction is None:
                    raise RecoveryError(
                        f"COMMIT for transaction {record.txn_id} without active BEGIN"
                    )
                apply_page_images(snapshot_path, transaction.pages, page_size)
                committed.append(
                    {
                        "txn_id": transaction.txn_id,
                        "label": transaction.label,
                        "begin_logical_time": transaction.begin_time,
                        "commit_logical_time": record.logical_time,
                        "commit_segment_id": record.segment_id,
                        "page_count": len(transaction.pages),
                    }
                )
            elif record.record_type == RECORD_ROLLBACK:
                transaction = active.pop(record.txn_id, None)
                if transaction is None:
                    raise RecoveryError(
                        f"ROLLBACK for transaction {record.txn_id} without active BEGIN"
                    )
                rolled_back.append(
                    {
                        "txn_id": transaction.txn_id,
                        "label": transaction.label,
                        "begin_logical_time": transaction.begin_time,
                        "rollback_logical_time": record.logical_time,
                        "discarded_pages": sorted(transaction.pages),
                    }
                )
            else:
                raise RecoveryError(
                    f"unsupported record type {record.record_type}"
                )
            last_applied = record
            records_processed += 1
    except Exception:
        failure = {
            "run_id": run_id,
            "target": target_time,
            "error": "recovery failed; snapshot is incomplete",
        }
        write_json(run_dir / "failure.json", failure)
        raise

    timeline_warnings = _validate_timeline_continuity(catalog, last_applied)
    if timeline_warnings and not allow_timeline_gaps:
        failure = {
            "run_id": run_id,
            "target": target_time,
            "error": "WAL timeline gap before the applied endpoint",
            "warnings": timeline_warnings,
        }
        write_json(run_dir / "failure.json", failure)
        raise RecoveryError("; ".join(timeline_warnings))

    snapshot_integrity = quick_check(snapshot_path)
    if snapshot_integrity != "ok":
        raise RecoveryError(f"snapshot failed SQLite integrity check: {snapshot_integrity}")
    snapshot_digest = sha256_file(snapshot_path)

    actual_stats = stats_from_path(snapshot_path)
    expected_stats = {
        table: {
            "table": table,
            "row_count": int(values["row_count"]),
            "checksum": str(values["checksum"]),
        }
        for table, values in expected["tables"].items()
    }
    table_comparisons = compare_stats(actual_stats, expected_stats)
    all_tables_match = all(item["match"] for item in table_comparisons)

    deleted_events = committed_play_events_between(
        snapshot_path, deletion_time, target_time
    )
    expected_deleted_events = expected["deleted_events"]
    deleted_events_match = deleted_events == expected_deleted_events
    truth_cross_check: dict[str, Any] | None = None
    truth_path = root / "truth_target.sqlite3"
    if truth_path.exists():
        truth_stats = stats_from_path(truth_path)
        truth_cross_check = {
            "path": "truth_target.sqlite3",
            "sha256": sha256_file(truth_path),
            "matches_expected": truth_stats == expected_stats,
        }

    replay_report = {
        "target_logical_time": target_time,
        "records_examined": records_examined,
        "records_processed": records_processed,
        "records_not_applied_after_target": len(catalog.timeline) - records_examined,
        "last_applied_logical_time": (
            last_applied.logical_time if last_applied else None
        ),
        "last_applied_logical_time_iso": (
            _tick_to_iso(
                str(operation_log["base_epoch_utc"]),
                last_applied.logical_time,
            )
            if last_applied
            else None
        ),
        "last_applied_record_type": last_applied.type_name if last_applied else None,
        "last_applied_segment_id": (
            last_applied.segment_id if last_applied else None
        ),
        "last_applied_segment_file": (
            f"segment-{last_applied.segment_id:04d}.wal"
            if last_applied
            else None
        ),
        "wal_end_segment_id": last_applied.segment_id if last_applied else None,
        "hit_segment_id": last_applied.segment_id if last_applied else None,
        "stop_reason": (
            "first_record_after_target"
            if overflow is not None
            else "end_of_usable_wal"
        ),
        "overflow_record": overflow.index_entry() if overflow is not None else None,
        "overflow_segment_id": overflow.segment_id if overflow is not None else None,
        "timeline_warnings": timeline_warnings,
        "usable_segment_count": len(catalog.usable_segments),
        "unusable_segment_count": len(catalog.unusable_segments),
        **_transaction_reports(active, committed, rolled_back),
    }

    report = {
        "format_version": 1,
        "run_id": run_id,
        "scenario": str(root),
        "source_backup": {
            "path": str(base_path),
            "sha256": source_digest,
            "bytes": base_path.stat().st_size,
        },
        "target": {
            "logical_time": target_time,
            "logical_time_iso": _tick_to_iso(
                str(operation_log["base_epoch_utc"]), target_time
            ),
        },
        "deletion": {
            "logical_time": deletion_time,
            "logical_time_iso": _tick_to_iso(
                str(operation_log["base_epoch_utc"]), deletion_time
            ),
        },
        "replay": replay_report,
        "snapshot": {
            "path": str(snapshot_path),
            "sha256": snapshot_digest,
            "bytes": snapshot_path.stat().st_size,
            "integrity_check": snapshot_integrity,
            "immutable_new_file": True,
        },
        "tables": table_comparisons,
        "deleted_events": deleted_events,
        "deleted_events_match_expected": deleted_events_match,
        "invalid_segments": [
            segment.unusable_entry() for segment in catalog.unusable_segments
        ],
        "validation": {
            "all_tables_match": all_tables_match,
            "all_checksums_match": all(
                item["checksum_match"] for item in table_comparisons
            ),
            "all_row_counts_match": all(
                item["row_count_match"] for item in table_comparisons
            ),
            "deleted_events_match_expected": deleted_events_match,
            "snapshot_integrity_ok": snapshot_integrity == "ok",
            "timeline_continuity_ok": not timeline_warnings,
            "can_continue_analysis": (
                all_tables_match
                and deleted_events_match
                and snapshot_integrity == "ok"
                and not timeline_warnings
            ),
        },
        "truth_cross_check": truth_cross_check,
    }
    report_path = run_dir / "recovery_report.json"
    report["report_path"] = str(report_path)
    write_json(report_path, report)
    _record_recovery(recoveries_dir, report)
    return report


def _tick_to_iso(base_epoch_utc: str, tick_ms: int) -> str:
    base = datetime.fromisoformat(str(base_epoch_utc).replace("Z", "+00:00"))
    return (
        (base + timedelta(milliseconds=tick_ms))
        .isoformat(timespec="milliseconds")
        .replace("+00:00", "Z")
    )
