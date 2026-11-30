"""Append, verify, and recover operations for the audit chain."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Mapping

from .canonical import (
    ALGORITHM,
    EVENT_FIELDS,
    GENESIS_HASH,
    compute_chain_hash,
    event_sort_key,
    make_record,
    normalize_event,
)
from .errors import AuditError
from .storage import (
    LogLoad,
    archive_checkpoint,
    atomic_write_bytes,
    connect,
    delete_checkpoint,
    get_metadata,
    insert_checkpoint,
    insert_recovery_operation,
    latest_recovery_operation,
    load_checkpoints,
    read_log,
    restore_path,
    serialize_log,
    set_metadata,
    update_checkpoint,
    update_checkpoint_status,
    utc_now,
)

CONCLUSION_LABELS = {
    "complete": "完整",
    "truncated": "截断",
    "tampered": "篡改",
    "recovery_success": "恢复成功",
}


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise AuditError("E_AUDIT_BATCH_SIZE", f"{name} must be a positive integer")
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise AuditError("E_AUDIT_BATCH_SIZE", f"{name} must be a positive integer") from exc
    if parsed < 1 or str(parsed) != str(value).strip():
        raise AuditError("E_AUDIT_BATCH_SIZE", f"{name} must be a positive integer")
    return parsed


def load_event_input(path: str | Path) -> tuple[list[dict[str, str]], int | None]:
    """Load and normalize an event sequence JSON file."""

    input_path = Path(path)
    try:
        raw = input_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise AuditError("E_AUDIT_INPUT_IO", f"cannot read input {input_path}: {exc}") from exc
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise AuditError(
            "E_AUDIT_INPUT_JSON",
            f"invalid input JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}",
        ) from exc

    batch_size: int | None = None
    if isinstance(document, list):
        events = document
    elif isinstance(document, dict):
        events = document.get("events")
        if not isinstance(events, list):
            raise AuditError("E_AUDIT_INPUT_SHAPE", "input object must contain an events array")
        batch_values: list[int] = []
        for key in ("batch_size", "checkpoint_interval"):
            if key in document:
                batch_values.append(_positive_int(document[key], key))
        if batch_values:
            if len(set(batch_values)) != 1:
                raise AuditError(
                    "E_AUDIT_BATCH_CONFIG",
                    "batch_size and checkpoint_interval must be identical",
                )
            batch_size = batch_values[0]
    else:
        raise AuditError("E_AUDIT_INPUT_SHAPE", "input must be an event array or object")

    normalized: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for index, event in enumerate(events):
        item = normalize_event(event, index)
        event_id = item["event_id"]
        if event_id in seen_ids:
            raise AuditError("E_AUDIT_DUPLICATE_EVENT", f"duplicate event_id in input: {event_id}")
        seen_ids.add(event_id)
        normalized.append(item)
    if not normalized:
        raise AuditError("E_AUDIT_INPUT_SHAPE", "input event sequence must not be empty")
    normalized.sort(key=event_sort_key)
    return normalized, batch_size


def resolve_batch_size(
    cli_batch_size: int | None,
    cli_interval: int | None,
    input_batch_size: int | None,
    db_batch_size: int | None,
) -> int:
    cli_values = [
        _positive_int(value, name)
        for value, name in ((cli_batch_size, "batch_size"), (cli_interval, "checkpoint_interval"))
        if value is not None
    ]
    if len(set(cli_values)) > 1:
        raise AuditError(
            "E_AUDIT_BATCH_CONFIG", "batch_size and checkpoint_interval must be identical"
        )
    requested = cli_values[0] if cli_values else (input_batch_size or db_batch_size)
    if requested is None:
        requested = 3
    requested = _positive_int(requested, "batch_size")
    if db_batch_size is not None and requested != db_batch_size:
        raise AuditError(
            "E_AUDIT_BATCH_CONFIG",
            f"batch size {requested} conflicts with existing database batch size {db_batch_size}",
        )
    return requested


def _metadata_batch_size(metadata: Mapping[str, str]) -> int | None:
    raw = metadata.get("batch_size")
    if raw is None:
        return None
    return _positive_int(raw, "database batch_size")


def _checkpoint_for_batch(
    records: list[dict[str, Any]], batch_seq: int, batch_size: int
) -> dict[str, Any]:
    first_seq = (batch_seq - 1) * batch_size + 1
    last_seq = min(batch_seq * batch_size, len(records))
    hashes = [record["chain_hash"] for record in records[first_seq - 1 : last_seq]]
    return {
        "batch_seq": batch_seq,
        "first_seq": first_seq,
        "last_seq": last_seq,
        "cumulative_count": last_seq,
        "end_chain_hash": hashes[-1],
        "chain_hashes": hashes,
    }


def _recompute_records(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recompute the complete chain from genesis without trusting stored hashes."""

    result: list[dict[str, Any]] = []
    previous = GENESIS_HASH
    for record in records:
        rebuilt = dict(record)
        rebuilt["chain_hash"] = compute_chain_hash(previous, rebuilt)
        result.append(rebuilt)
        previous = rebuilt["chain_hash"]
    return result


def _status_label(status: str) -> str:
    return {"valid": "有效", "invalid": "失效", "missing": "缺失"}.get(status, status)


def _checkpoint_status(
    batch_seq: int,
    batch_size: int,
    checkpoint: dict[str, Any] | None,
    expected_hashes: dict[int, str],
    actual_count: int,
    blocked: bool,
) -> dict[str, Any]:
    expected_first = (batch_seq - 1) * batch_size + 1
    if checkpoint is None:
        return {
            "batch_seq": batch_seq,
            "first_seq": expected_first,
            "last_seq": None,
            "status": "missing",
            "matches": False,
            "all_records_present": False,
            "any_records_present": expected_first <= actual_count,
            "reason": "checkpoint row is missing",
            "first_bad_seq": expected_first,
        }

    first_seq = int(checkpoint["first_seq"])
    last_seq = int(checkpoint["last_seq"])
    expected_seqs = list(range(first_seq, last_seq + 1))
    present = [seq in expected_hashes for seq in expected_seqs]
    any_present = any(present)
    all_present = bool(expected_seqs) and all(present)
    first_bad: int | None = None
    reasons: list[str] = []

    if first_seq != expected_first:
        reasons.append(
            f"first_seq={first_seq} does not match batch boundary {expected_first}"
        )
        first_bad = expected_first
    if int(checkpoint["cumulative_count"]) != last_seq:
        reasons.append(
            f"cumulative_count={checkpoint['cumulative_count']} does not match last_seq={last_seq}"
        )
        if first_bad is None:
            first_bad = first_seq

    if all_present and not blocked:
        expected_list = [expected_hashes[seq] for seq in expected_seqs]
        if len(checkpoint["chain_hashes"]) != len(expected_list):
            reasons.append("checkpoint chain_hashes length does not match batch size")
            first_bad = first_bad or first_seq
        else:
            for seq, stored, expected in zip(
                expected_seqs, checkpoint["chain_hashes"], expected_list
            ):
                if stored != expected:
                    reasons.append(f"chain hash mismatch at record {seq}")
                    first_bad = first_bad or seq
                    break
        if checkpoint["end_chain_hash"] != expected_list[-1]:
            reasons.append("checkpoint end_chain_hash does not match recomputed batch head")
            first_bad = first_bad or last_seq

    if not any_present:
        status = "missing"
        reason = "all records for this batch are absent from the log"
        first_bad = first_bad or first_seq
    elif not all_present:
        status = "invalid"
        reason = "only part of this batch exists in the log"
        first_bad = first_bad or first_seq
    elif reasons:
        status = "invalid"
        reason = "; ".join(reasons)
    else:
        status = "valid"
        reason = "checkpoint matches recomputed chain"

    return {
        "batch_seq": batch_seq,
        "first_seq": first_seq,
        "last_seq": last_seq,
        "status": status,
        "matches": status == "valid",
        "all_records_present": all_present,
        "any_records_present": any_present,
        "reason": reason,
        "first_bad_seq": first_bad,
    }


def _latest_matching_recovery(
    conn: sqlite3.Connection, record_count: int, chain_head: str, all_valid: bool
) -> dict[str, Any] | None:
    operation = latest_recovery_operation(conn)
    if operation is None or not all_valid:
        return None
    if (
        int(operation["record_count"]) == record_count
        and operation["after_chain_head"] == chain_head
    ):
        return operation
    return None


def analyze_state(
    conn: sqlite3.Connection,
    loaded: LogLoad,
    batch_size: int,
) -> dict[str, Any]:
    """Recompute and compare all records and checkpoints without modifying storage."""

    checkpoints = load_checkpoints(conn)
    records = loaded.records
    expected_hashes: dict[int, str] = {}
    local_hash_mismatches: list[dict[str, Any]] = []
    sequence_issues: list[dict[str, Any]] = []
    previous_hash = GENESIS_HASH
    expected_next = 1
    blocked = False
    blocked_at: int | None = None

    for record in records:
        seq = int(record["record_seq"])
        if seq != expected_next:
            sequence_issues.append(
                {
                    "record_seq": expected_next,
                    "found_record_seq": seq,
                    "field": "record_seq",
                    "reason": (
                        f"expected record_seq {expected_next}, found {seq}"
                        if seq > expected_next
                        else f"duplicate or out-of-order record_seq {seq}"
                    ),
                }
            )
            blocked = True
            blocked_at = expected_next if blocked_at is None else blocked_at
            continue

        if blocked:
            continue

        expected = compute_chain_hash(previous_hash, record)
        expected_hashes[seq] = expected
        if record["chain_hash"] != expected:
            local_hash_mismatches.append(
                {
                    "record_seq": seq,
                    "field": "chain_hash",
                    "stored": record["chain_hash"],
                    "recomputed": expected,
                }
            )
        previous_hash = expected
        expected_next = seq + 1

    if loaded.malformed:
        non_partial = [
            issue for issue in loaded.malformed if issue["kind"] != "partial_tail"
        ]
        if non_partial:
            sequence_issues.append(
                {
                    "record_seq": expected_next,
                    "field": "record",
                    "reason": (
                        f"malformed log line {non_partial[0]['line']}: "
                        f"{non_partial[0]['reason']}"
                    ),
                }
            )
            blocked = True
            blocked_at = expected_next if blocked_at is None else blocked_at

    # A contiguous prefix is the portion that can be trusted as "present".
    actual_count = 0
    for record in records:
        if int(record["record_seq"]) == actual_count + 1:
            actual_count += 1
        else:
            break

    expected_total = max(
        [int(item["cumulative_count"]) for item in checkpoints.values()] or [actual_count]
    )
    max_checkpoint_batch = max(checkpoints) if checkpoints else 0
    max_batch = max(
        max_checkpoint_batch,
        (expected_total + batch_size - 1) // batch_size,
        (actual_count + batch_size - 1) // batch_size,
    )

    statuses: dict[int, dict[str, Any]] = {}
    for batch_seq in range(1, max_batch + 1):
        statuses[batch_seq] = _checkpoint_status(
            batch_seq,
            batch_size,
            checkpoints.get(batch_seq),
            expected_hashes,
            actual_count,
            blocked,
        )

    truncation_detected = expected_total > actual_count
    missing_start = actual_count + 1 if truncation_detected else None
    missing_end = expected_total if truncation_detected else None
    truncated_inside_batch = bool(
        truncation_detected and actual_count > 0 and actual_count % batch_size != 0
    )
    unusable_batch_seq: int | None = None
    recovery_pending_range: dict[str, int] | None = None
    if truncation_detected and actual_count % batch_size != 0:
        unusable_batch_seq = (actual_count // batch_size) + 1
        pending_start = (unusable_batch_seq - 1) * batch_size + 1
        if pending_start <= actual_count:
            recovery_pending_range = {
                "start_seq": pending_start,
                "end_seq": actual_count,
                "record_count": actual_count - pending_start + 1,
            }

    trust_batch = 0
    trust_seq = 0
    trust_hash = GENESIS_HASH
    for batch_seq in range(1, max_checkpoint_batch + 1):
        checkpoint = checkpoints.get(batch_seq)
        info = statuses.get(batch_seq)
        if checkpoint is None or info is None:
            break
        if not info["matches"] or not info["all_records_present"]:
            break
        if int(checkpoint["last_seq"]) > actual_count:
            break
        trust_batch = batch_seq
        trust_seq = int(checkpoint["cumulative_count"])
        trust_hash = checkpoint["end_chain_hash"]

    complete_checkpoint_mismatches = [
        info
        for info in statuses.values()
        if info["all_records_present"] and not info["matches"]
    ]
    checkpoint_rows_missing_for_existing_records = [
        info
        for info in statuses.values()
        if info["status"] == "missing"
        and info["any_records_present"]
        and (checkpoints.get(info["batch_seq"]) is None or not info["all_records_present"])
    ]
    extra_records = actual_count > expected_total

    tamper_candidates: list[dict[str, Any]] = []
    for mismatch in local_hash_mismatches:
        tamper_candidates.append(
            {
                "record_seq": mismatch["record_seq"],
                "field": "chain_hash",
                "kind": "record_hash",
            }
        )
    for issue in sequence_issues:
        tamper_candidates.append(
            {
                "record_seq": int(issue["record_seq"]),
                "field": issue.get("field", "record"),
                "kind": "sequence",
            }
        )
    for info in complete_checkpoint_mismatches:
        seq = int(info["first_bad_seq"] or info["first_seq"])
        # A checkpoint mismatch caused solely by a short log is truncation, not tampering.
        if seq <= actual_count:
            tamper_candidates.append(
                {
                    "record_seq": seq,
                    "field": "checkpoint_chain_hash",
                    "kind": "checkpoint",
                }
            )
    for info in checkpoint_rows_missing_for_existing_records:
        seq = min(int(info["first_seq"]), actual_count)
        tamper_candidates.append(
            {"record_seq": seq, "field": "checkpoint", "kind": "missing_checkpoint"}
        )
    if extra_records:
        tamper_candidates.append(
            {
                "record_seq": expected_total + 1,
                "field": "checkpoint",
                "kind": "uncommitted_records",
            }
        )

    tamper_candidates.sort(
        key=lambda item: (int(item["record_seq"]), str(item["field"]), str(item["kind"]))
    )
    tamper_detected = bool(tamper_candidates)
    first_anomaly = tamper_candidates[0] if tamper_candidates else None
    if first_anomaly is None and truncation_detected:
        first_anomaly = {
            "record_seq": missing_start,
            "field": "record",
            "kind": "truncation",
        }
    invalidated_batches = sorted(
        info["batch_seq"] for info in statuses.values() if info["status"] != "valid"
    )

    affected_interval: dict[str, int] | None = None
    if first_anomaly is not None:
        start_seq = int(first_anomaly["record_seq"])
        if first_anomaly["kind"] == "truncation":
            affected_interval = {
                "start_seq": start_seq,
                "end_seq": expected_total,
                "record_count": expected_total - start_seq + 1,
            }
        else:
            end_seq = max(start_seq, actual_count)
            affected_interval = {
                "start_seq": start_seq,
                "end_seq": end_seq,
                "record_count": end_seq - start_seq + 1 if actual_count >= start_seq else 0,
            }

    if not tamper_detected and not truncation_detected and all(
        info["status"] == "valid" for info in statuses.values()
    ):
        # No rows means a valid empty chain.
        if checkpoints or actual_count == 0:
            chain_head = records[-1]["chain_hash"] if records else GENESIS_HASH
        else:
            chain_head = previous_hash
    else:
        chain_head = previous_hash if actual_count else GENESIS_HASH

    stored_chain_head = records[-1]["chain_hash"] if records else GENESIS_HASH
    all_valid = bool(statuses) and all(info["status"] == "valid" for info in statuses.values())
    if not checkpoints:
        all_valid = actual_count == 0
    recovery = _latest_matching_recovery(
        conn, actual_count, chain_head if not tamper_detected else stored_chain_head, all_valid
    )

    if tamper_detected:
        conclusion = "tampered"
    elif truncation_detected:
        conclusion = "truncated"
    elif recovery is not None:
        conclusion = "recovery_success"
    elif all_valid:
        conclusion = "complete"
    else:
        conclusion = "tampered"

    truncation_report: dict[str, Any] | None = None
    if truncation_detected:
        truncation_report = {
            "detected": True,
            "last_present_record_seq": actual_count,
            "truncation_position_record_seq": actual_count,
            "missing_record_seq": {
                "start_seq": missing_start,
                "end_seq": missing_end,
                "record_count": expected_total - actual_count,
            },
            "truncated_inside_batch": truncated_inside_batch,
            "unusable_batch_seq": unusable_batch_seq,
            "last_trusted_record_seq": trust_seq,
            "recovery_pending_range": recovery_pending_range,
        }

    tampering_report: dict[str, Any] | None = None
    if tamper_detected and first_anomaly is not None:
        first_seq = int(first_anomaly["record_seq"])
        batch_seq = ((first_seq - 1) // batch_size) + 1
        tampering_report = {
            "detected": True,
            "first_mismatch_record_seq": first_seq,
            "first_mismatch_field": first_anomaly["field"],
            "first_mismatch_kind": first_anomaly["kind"],
            "affected_range": affected_interval,
            "batch_boundary_rewrite": bool(
                (first_seq - 1) % batch_size == 0 or first_seq % batch_size == 0
            ),
            "affected_batch_seq": batch_seq,
            "invalidated_checkpoint_batches": invalidated_batches,
        }

    batch_status_list: list[dict[str, Any]] = []
    for batch_seq in sorted(statuses):
        info = statuses[batch_seq]
        batch_status_list.append(
            {
                "batch_seq": batch_seq,
                "first_seq": info["first_seq"],
                "last_seq": info["last_seq"],
                "status": info["status"],
                "status_label": _status_label(info["status"]),
                "reason": info["reason"],
                "first_bad_seq": info["first_bad_seq"],
            }
        )

    recovery_summary = None
    if recovery is not None:
        recovery_summary = {
            "operation_id": recovery["operation_id"],
            "performed": True,
            "reason": recovery["reason"],
            "trusted_checkpoint_batch_seq": recovery["trusted_checkpoint_batch_seq"],
            "trusted_record_seq": recovery["trusted_record_seq"],
            "start_record_seq": recovery["start_record_seq"],
            "record_count": recovery["record_count"],
            "before_chain_head": recovery["before_chain_head"],
            "after_chain_head": recovery["after_chain_head"],
            "affected_start_seq": recovery["affected_start_seq"],
            "affected_end_seq": recovery["affected_end_seq"],
            "affected_record_count": recovery["affected_record_count"],
            "missing_record_seq": (
                {
                    "start_seq": recovery["missing_seq_start"],
                    "end_seq": recovery["missing_seq_end"],
                }
                if recovery["missing_seq_start"] is not None
                else None
            ),
            "checkpoint_batches": recovery["checkpoint_batches"],
        }

    return {
        "loaded": loaded,
        "checkpoints": checkpoints,
        "statuses": statuses,
        "batch_size": batch_size,
        "batch_status_list": batch_status_list,
        "actual_count": actual_count,
        "expected_total": expected_total,
        "max_batch": max_batch,
        "chain_head": chain_head,
        "stored_chain_head": stored_chain_head,
        "trust_batch": trust_batch,
        "trust_seq": trust_seq,
        "trust_hash": trust_hash,
        "first_anomaly": first_anomaly,
        "affected_interval": affected_interval,
        "tamper_detected": tamper_detected,
        "truncation_detected": truncation_detected,
        "truncation": truncation_report,
        "tampering": tampering_report,
        "invalidated_batches": invalidated_batches,
        "recovery": recovery_summary,
        "conclusion": conclusion,
        "all_valid": all_valid,
        "local_hash_mismatches": local_hash_mismatches,
        "sequence_issues": sequence_issues,
        "partial_tail": loaded.partial_tail,
    }


def build_report(analysis: dict[str, Any]) -> dict[str, Any]:
    """Build the deterministic evidence report for a completed verification."""

    conclusion = analysis["conclusion"]
    first_anomaly = analysis["first_anomaly"]
    recovery = analysis["recovery"]
    return {
        "schema_version": "1",
        "algorithm": ALGORITHM,
        "audit_evidence": {
            "total_record_count": analysis["actual_count"],
            "expected_record_count": analysis["expected_total"],
            "batch_size": analysis["batch_size"],
            "batch_count": analysis["max_batch"],
            "stored_chain_head": analysis["stored_chain_head"],
            "recomputed_chain_head": analysis["chain_head"],
            "last_trusted_record_seq": analysis["trust_seq"],
        },
        "checkpoint_summary": {
            "checkpoint_count": len(analysis["checkpoints"]),
            "statuses": analysis["batch_status_list"],
        },
        "verification": {
            "passed": conclusion in {"complete", "recovery_success"},
            "tamper_detected": analysis["tamper_detected"],
            "truncation_detected": analysis["truncation_detected"],
            "first_anomaly": first_anomaly,
        },
        "truncation": analysis["truncation"],
        "tampering": analysis["tampering"],
        "first_anomaly": first_anomaly,
        "affected_interval": analysis["affected_interval"],
        "recovery": recovery,
        "chain_head_before_recovery": (
            recovery["before_chain_head"] if recovery is not None else None
        ),
        "chain_head_after_recovery": (
            recovery["after_chain_head"] if recovery is not None else None
        ),
        "final_conclusion": conclusion,
        "final_conclusion_label": CONCLUSION_LABELS[conclusion],
    }


def write_report(path: str | Path, report: Mapping[str, Any]) -> None:
    data = (
        json.dumps(
            report,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            indent=2,
            separators=(",", ": "),
        )
        + "\n"
    ).encode("utf-8")
    atomic_write_bytes(path, data)


def persist_checkpoint_statuses(conn: sqlite3.Connection, analysis: dict[str, Any]) -> None:
    """Persist valid/invalid/missing state without touching checkpoint evidence."""

    checkpoints = analysis["checkpoints"]
    statuses = analysis["statuses"]
    try:
        conn.execute("BEGIN IMMEDIATE")
        for batch_seq, checkpoint in checkpoints.items():
            info = statuses.get(batch_seq)
            if info is None:
                continue
            desired = info["status"]
            desired_reason = None if desired == "valid" else info["reason"]
            if checkpoint["status"] == desired and checkpoint["invalidation_reason"] == desired_reason:
                continue
            update_checkpoint_status(
                conn,
                batch_seq=batch_seq,
                status=desired,
                invalidation_reason=desired_reason,
            )
        conn.commit()
    except (sqlite3.Error, AuditError) as exc:
        conn.rollback()
        if isinstance(exc, AuditError):
            raise
        raise AuditError("E_AUDIT_SQLITE", f"cannot persist checkpoint statuses: {exc}") from exc


def open_existing_state(
    db_path: str | Path,
    log_path: str | Path,
    requested_batch_size: int | None,
    *,
    persist_statuses: bool = False,
) -> tuple[sqlite3.Connection, LogLoad, int, dict[str, Any]]:
    conn = connect(db_path)
    try:
        metadata = get_metadata(conn)
        db_batch_size = _metadata_batch_size(metadata)
        batch_size = resolve_batch_size(None, None, None, db_batch_size or requested_batch_size)
        loaded = read_log(log_path)
        analysis = analyze_state(conn, loaded, batch_size)
        if persist_statuses:
            persist_checkpoint_statuses(conn, analysis)
        return conn, loaded, batch_size, analysis
    except Exception:
        conn.close()
        raise


def verify(
    db_path: str | Path,
    log_path: str | Path,
    report_path: str | Path,
) -> dict[str, Any]:
    report_file = Path(report_path)
    if report_file.resolve() in {Path(db_path).resolve(), Path(log_path).resolve()}:
        raise AuditError("E_AUDIT_PATH", "report path must differ from database and log paths")
    conn = connect(db_path)
    try:
        metadata = get_metadata(conn)
        batch_size = _metadata_batch_size(metadata)
        if batch_size is None:
            raise AuditError(
                "E_AUDIT_DB_STATE",
                "database has no batch_size metadata; append an event sequence first",
            )
        loaded = read_log(log_path)
        analysis = analyze_state(conn, loaded, batch_size)
        persist_checkpoint_statuses(conn, analysis)
        report = build_report(analysis)
        write_report(report_path, report)
        return report
    finally:
        conn.close()


def _validate_existing_for_append(
    conn: sqlite3.Connection,
    loaded: LogLoad,
    batch_size: int,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    analysis = analyze_state(conn, loaded, batch_size)
    records = loaded.records
    if not records:
        if analysis["checkpoints"]:
            raise AuditError(
                "E_AUDIT_STATE", "checkpoints exist but the audit log is empty"
            )
        return analysis, records
    if analysis["tamper_detected"] or analysis["truncation_detected"]:
        raise AuditError(
            "E_AUDIT_STATE",
            "existing log/checkpoint state is not trustworthy; run recover before appending",
        )
    if not analysis["all_valid"]:
        raise AuditError(
            "E_AUDIT_STATE",
            "existing log/checkpoint state is not fully valid; run verify/recover first",
        )
    return analysis, records


def append_events(
    db_path: str | Path,
    log_path: str | Path,
    input_path: str | Path,
    *,
    cli_batch_size: int | None = None,
    cli_checkpoint_interval: int | None = None,
    reset: bool = False,
    report_path: str | Path | None = None,
) -> dict[str, Any]:
    """Validate, sort, chain, and atomically persist a new event sequence."""

    events, input_batch_size = load_event_input(input_path)

    db_file = Path(db_path)
    log_file = Path(log_path)
    if db_file.resolve() == log_file.resolve():
        raise AuditError("E_AUDIT_PATH", "database and log paths must be different")
    report_file = Path(report_path) if report_path is not None else None
    if report_file is not None and report_file.resolve() in {
        db_file.resolve(),
        log_file.resolve(),
    }:
        raise AuditError("E_AUDIT_PATH", "report path must differ from database and log paths")

    reset_backups: dict[Path, bytes] = {}
    if reset:
        reset_targets = (log_file, db_file, Path(f"{db_file}-wal"), Path(f"{db_file}-shm"))
        for path in reset_targets:
            if path.exists():
                try:
                    reset_backups[path] = path.read_bytes()
                except OSError as exc:
                    raise AuditError("E_AUDIT_IO", f"cannot back up {path} before reset: {exc}") from exc
        for path in reset_targets:
            try:
                path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                raise AuditError("E_AUDIT_IO", f"cannot reset {path}: {exc}") from exc

    db_existed = db_file.exists()
    conn: sqlite3.Connection | None
    try:
        conn = connect(db_file)
    except Exception:
        if reset:
            for path in (log_file, db_file, Path(f"{db_file}-wal"), Path(f"{db_file}-shm")):
                restore_path(path, reset_backups.get(path))
        raise
    previous_log: bytes | None = None
    previous_report: bytes | None = None
    report_touched = False
    transaction_started = False
    try:
        metadata = get_metadata(conn)
        db_batch_size = _metadata_batch_size(metadata)
        batch_size = resolve_batch_size(
            cli_batch_size,
            cli_checkpoint_interval,
            input_batch_size,
            db_batch_size,
        )
        loaded = read_log(log_file)
        previous_log = loaded.raw_bytes if loaded.exists else None
        if loaded.has_issues:
            issue = loaded.malformed[0]
            raise AuditError(
                "E_AUDIT_LOG_FORMAT",
                f"existing log is malformed at line {issue['line']}: {issue['reason']}",
            )
        analysis, existing_records = _validate_existing_for_append(conn, loaded, batch_size)

        existing_ids = {record["event_id"] for record in existing_records}
        incoming_ids = {event["event_id"] for event in events}
        duplicates = sorted(existing_ids & incoming_ids)
        if duplicates:
            raise AuditError(
                "E_AUDIT_DUPLICATE_EVENT",
                f"event_id already exists in the log: {duplicates[0]}",
            )
        if existing_records:
            last_key = event_sort_key(existing_records[-1])
            incoming_key = event_sort_key(events[0])
            if incoming_key < last_key:
                raise AuditError(
                    "E_AUDIT_ORDER",
                    "new events precede the existing log tail in logical order",
                )

        new_records: list[dict[str, Any]] = []
        previous_hash = analysis["stored_chain_head"]
        for offset, event in enumerate(events, start=1):
            record_seq = len(existing_records) + offset
            record = make_record(record_seq, event, previous_hash)
            new_records.append(record)
            previous_hash = record["chain_hash"]
        all_records = existing_records + new_records

        old_count = len(existing_records)
        new_count = len(all_records)
        first_new_batch = (old_count // batch_size) + 1
        last_new_batch = (new_count + batch_size - 1) // batch_size
        new_checkpoints: list[dict[str, Any]] = []
        for batch_seq in range(first_new_batch, last_new_batch + 1):
            new_checkpoints.append(_checkpoint_for_batch(all_records, batch_seq, batch_size))

        generated_at = utc_now()
        log_bytes = serialize_log(all_records)
        summary = {
            "status": "appended",
            "appended_record_count": len(new_records),
            "record_seq_start": len(existing_records) + 1,
            "record_seq_end": len(all_records),
            "total_record_count": len(all_records),
            "batch_size": batch_size,
            "batch_seq_start": first_new_batch,
            "batch_seq_end": last_new_batch,
            "chain_head": all_records[-1]["chain_hash"],
        }
        if report_file is not None:
            try:
                previous_report = report_file.read_bytes() if report_file.exists() else None
            except OSError as exc:
                raise AuditError(
                    "E_AUDIT_IO", f"cannot read existing append report {report_file}: {exc}"
                ) from exc
        conn.execute("BEGIN IMMEDIATE")
        transaction_started = True
        for checkpoint in new_checkpoints:
            old = analysis["checkpoints"].get(checkpoint["batch_seq"])
            if old is not None:
                archive_checkpoint(
                    conn,
                    old,
                    archived_at=generated_at,
                    archive_reason="extended_partial_batch",
                )
                update_checkpoint(
                    conn,
                    batch_seq=checkpoint["batch_seq"],
                    first_seq=checkpoint["first_seq"],
                    last_seq=checkpoint["last_seq"],
                    cumulative_count=checkpoint["cumulative_count"],
                    end_chain_hash=checkpoint["end_chain_hash"],
                    chain_hashes=checkpoint["chain_hashes"],
                    generated_at=generated_at,
                    status="valid",
                )
            else:
                insert_checkpoint(
                    conn,
                    batch_seq=checkpoint["batch_seq"],
                    first_seq=checkpoint["first_seq"],
                    last_seq=checkpoint["last_seq"],
                    cumulative_count=checkpoint["cumulative_count"],
                    end_chain_hash=checkpoint["end_chain_hash"],
                    chain_hashes=checkpoint["chain_hashes"],
                    generated_at=generated_at,
                    status="valid",
                )
        set_metadata(
            conn,
            {
                "batch_size": str(batch_size),
                "algorithm": ALGORITHM,
                "format_version": "1",
            },
        )
        atomic_write_bytes(log_file, log_bytes)
        if report_file is not None:
            report_touched = True
            write_report(report_file, summary)
        conn.commit()
        transaction_started = False
        return summary
    except Exception:
        if transaction_started and conn is not None:
            conn.rollback()
        if reset:
            if conn is not None:
                conn.close()
                conn = None
            for path in (log_file, db_file, Path(f"{db_file}-wal"), Path(f"{db_file}-shm")):
                restore_path(path, reset_backups.get(path))
            if report_file is not None and report_touched:
                restore_path(report_file, previous_report)
        else:
            if previous_log is not None or log_file.exists():
                restore_path(log_file, previous_log)
            if report_file is not None and report_touched:
                restore_path(report_file, previous_report)
        raise
    finally:
        if conn is not None:
            conn.close()
        if not db_existed and not reset:
            # Validation and append failures must not leave a newly-created non-empty DB.
            try:
                check = sqlite3.connect(str(db_file))
                try:
                    rows = check.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0]
                    ops = check.execute("SELECT COUNT(*) FROM recovery_operations").fetchone()[0]
                finally:
                    check.close()
                if rows == 0 and ops == 0:
                    db_file.unlink()
                    for suffix in ("-wal", "-shm"):
                        sidecar = Path(f"{db_file}{suffix}")
                        try:
                            sidecar.unlink()
                        except OSError:
                            pass
            except sqlite3.Error:
                pass


def recover(
    db_path: str | Path,
    log_path: str | Path,
    report_path: str | Path,
) -> dict[str, Any]:
    """Repair hashes and checkpoints from the latest trusted checkpoint."""

    conn = connect(db_path)
    previous_log: bytes | None = None
    previous_report: bytes | None = None
    report_touched = False
    transaction_started = False
    report_file = Path(report_path)
    if report_file.resolve() in {Path(db_path).resolve(), Path(log_path).resolve()}:
        conn.close()
        raise AuditError("E_AUDIT_PATH", "report path must differ from database and log paths")
    try:
        metadata = get_metadata(conn)
        batch_size = _metadata_batch_size(metadata)
        if batch_size is None:
            raise AuditError(
                "E_AUDIT_DB_STATE",
                "database has no batch_size metadata; append an event sequence first",
            )
        loaded = read_log(log_path)
        previous_log = loaded.raw_bytes if loaded.exists else None
        try:
            previous_report = report_file.read_bytes() if report_file.exists() else None
        except OSError as exc:
            raise AuditError(
                "E_AUDIT_IO", f"cannot read existing recovery report {report_file}: {exc}"
            ) from exc
        analysis = analyze_state(conn, loaded, batch_size)

        needs_repair = bool(
            analysis["tamper_detected"]
            or analysis["truncation_detected"]
            or not analysis["all_valid"]
            or loaded.has_issues
        )
        if not needs_repair:
            persist_checkpoint_statuses(conn, analysis)
            report = build_report(analysis)
            write_report(report_path, report)
            return report

        records = loaded.records
        for index, record in enumerate(records, start=1):
            if int(record["record_seq"]) != index:
                raise AuditError(
                    "E_AUDIT_RECOVERY_GAP",
                    f"cannot recover a non-contiguous log at record_seq {index}",
                )

        repaired_records = _recompute_records(records)
        new_count = len(repaired_records)
        new_last_batch = (new_count + batch_size - 1) // batch_size
        old_checkpoints = analysis["checkpoints"]
        trust_batch = analysis["trust_batch"]
        trust_seq = analysis["trust_seq"]

        new_checkpoints = {
            batch_seq: _checkpoint_for_batch(repaired_records, batch_seq, batch_size)
            for batch_seq in range(1, new_last_batch + 1)
        }
        before_head = records[-1]["chain_hash"] if records else GENESIS_HASH
        after_head = repaired_records[-1]["chain_hash"] if repaired_records else GENESIS_HASH
        reason = analysis["conclusion"]
        if reason not in {"tampered", "truncated"}:
            reason = "checkpoint_repair"
        affected_start: int | None
        affected_end: int | None
        if analysis["tamper_detected"] and analysis["first_anomaly"] is not None:
            affected_start = int(analysis["first_anomaly"]["record_seq"])
            affected_end = max(affected_start, new_count)
        else:
            affected_start = trust_seq + 1 if trust_seq < new_count else None
            affected_end = new_count if affected_start is not None else None
        affected_count = (
            affected_end - affected_start + 1
            if affected_start is not None and affected_end is not None
            else None
        )
        missing = analysis["truncation"]
        missing_start = missing["missing_record_seq"]["start_seq"] if missing else None
        missing_end = missing["missing_record_seq"]["end_seq"] if missing else None
        checkpoint_batches = sorted(
            set(
                range(
                    trust_batch + 1,
                    max(max(old_checkpoints, default=0), new_last_batch) + 1,
                )
            )
        )
        generated_at = utc_now()

        conn.execute("BEGIN IMMEDIATE")
        transaction_started = True
        operation_id = insert_recovery_operation(
            conn,
            created_at=generated_at,
            reason=reason,
            start_record_seq=trust_seq + 1,
            start_batch_seq=trust_batch + 1,
            trusted_checkpoint_batch_seq=trust_batch,
            trusted_record_seq=trust_seq,
            before_chain_head=before_head,
            after_chain_head=after_head,
            record_count=new_count,
            affected_start_seq=affected_start,
            affected_end_seq=affected_end,
            affected_record_count=affected_count,
            missing_seq_start=missing_start,
            missing_seq_end=missing_end,
            checkpoint_batches=checkpoint_batches,
        )

        for batch_seq in sorted(old_checkpoints):
            if batch_seq <= trust_batch:
                continue
            old = old_checkpoints[batch_seq]
            old_status = analysis["statuses"].get(batch_seq, {}).get("status", old["status"])
            old_reason = analysis["statuses"].get(batch_seq, {}).get(
                "reason", old["invalidation_reason"]
            )
            archive_checkpoint(
                conn,
                old,
                archived_at=generated_at,
                archive_reason="pre_recovery",
                status="invalid" if old_status != "missing" else "missing",
                invalidation_reason=old_reason,
            )
            if batch_seq > new_last_batch:
                delete_checkpoint(conn, batch_seq)

        for batch_seq in range(trust_batch + 1, new_last_batch + 1):
            checkpoint = new_checkpoints[batch_seq]
            if batch_seq in old_checkpoints:
                update_checkpoint(
                    conn,
                    batch_seq=batch_seq,
                    first_seq=checkpoint["first_seq"],
                    last_seq=checkpoint["last_seq"],
                    cumulative_count=checkpoint["cumulative_count"],
                    end_chain_hash=checkpoint["end_chain_hash"],
                    chain_hashes=checkpoint["chain_hashes"],
                    generated_at=generated_at,
                    status="valid",
                    recovery_operation_id=operation_id,
                )
            else:
                insert_checkpoint(
                    conn,
                    batch_seq=batch_seq,
                    first_seq=checkpoint["first_seq"],
                    last_seq=checkpoint["last_seq"],
                    cumulative_count=checkpoint["cumulative_count"],
                    end_chain_hash=checkpoint["end_chain_hash"],
                    chain_hashes=checkpoint["chain_hashes"],
                    generated_at=generated_at,
                    status="valid",
                    recovery_operation_id=operation_id,
                )

        for batch_seq, checkpoint in old_checkpoints.items():
            if batch_seq <= trust_batch and checkpoint["status"] != "valid":
                update_checkpoint_status(
                    conn,
                    batch_seq=batch_seq,
                    status="valid",
                    invalidation_reason=None,
                )

        repaired_bytes = serialize_log(repaired_records)
        preview = LogLoad(
            path=Path(log_path),
            exists=True,
            raw_bytes=repaired_bytes,
            records=repaired_records,
        )
        preview_analysis = analyze_state(conn, preview, batch_size)
        report = build_report(preview_analysis)

        atomic_write_bytes(log_path, repaired_bytes)
        report_touched = True
        write_report(report_file, report)
        conn.commit()
        transaction_started = False
        return report
    except Exception:
        if transaction_started:
            conn.rollback()
        if previous_log is not None:
            restore_path(log_path, previous_log)
        if report_touched:
            restore_path(report_file, previous_report)
        raise
    finally:
        conn.close()
