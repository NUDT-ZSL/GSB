"""Read-only projection and per-device query API."""

from __future__ import annotations

import json
from typing import Any

from .storage import Storage, canonical_json


E_KEY_UNKNOWN = "E_KEY_UNKNOWN"


class QueryError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _loads(value: str | None, default: Any) -> Any:
    if value is None:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


def run_metadata(storage: Storage) -> dict[str, Any]:
    state = storage.row("SELECT * FROM run_state WHERE singleton = 1")
    if state is None:
        raise QueryError("E_RUN_NOT_INITIALIZED", "run_state has not been initialized")
    rejection_counts = {}
    for row in storage.rows(
        "SELECT code, COUNT(*) AS count FROM input_rejections GROUP BY code ORDER BY code"
    ):
        rejection_counts[row["code"]] = row["count"]
    return {
        "status": state["status"],
        "seed": state["seed"],
        "max_state_version": state["max_state_version"],
        "input_fingerprint": state["input_fingerprint"],
        "timeline_digest": state["timeline_digest"],
        "processed_event_seq": state["processed_event_seq"],
        "processed_message_seq": state["processed_message_seq"],
        "processed_logical_time": state["processed_logical_time"],
        "total_events": state["total_events"],
        "total_messages": state["total_messages"],
        "rejection_counts": rejection_counts,
    }


def _visible_state(storage: Storage, row: Any, processed_through: int | None) -> dict[str, Any]:
    payload = _loads(row["payload_json"], {})
    image = storage.row(
        """
        SELECT * FROM inspection_images
        WHERE device_key = ? AND version = ?
        """,
        (row["device_key"], row["visible_version"]),
    )
    remaining = 0
    if processed_through is not None:
        remaining = max(0, row["window_end"] - processed_through)
    return {
        "device_key": row["device_key"],
        "version": row["visible_version"],
        "produced_at": row["produced_at"],
        "visible_logical_time": row["visible_logical_time"],
        "message_seq": row["message_seq"],
        "target_terminal": row["target_terminal"],
        "payload": payload,
        "window_end": row["window_end"],
        "window_active": bool(row["window_active"]),
        "remaining_window_seconds": remaining,
        "image": _loads(image["metadata_json"], None) if image else None,
    }


def _suppression(row: Any) -> dict[str, Any]:
    return {
        "device_key": row["device_key"],
        "message_seq": row["message_seq"],
        "event_seq": row["event_seq"],
        "logical_time": row["logical_time"],
        "version": row["version"],
        "produced_at": row["produced_at"],
        "current_visible_version": row["current_version"],
        "current_visible_message_seq": row["current_message_seq"],
        "trigger_window_end": row["window_end"],
        "candidate_window_end": row["candidate_window_end"],
        "reason": row["reason"],
        "details": _loads(row["details_json"], {}),
    }


def _resend(row: Any, processed_through: int | None) -> dict[str, Any]:
    remaining = 0
    if processed_through is not None:
        remaining = max(0, row["window_end"] - processed_through)
    return {
        "resend_id": row["resend_id"],
        "device_key": row["device_key"],
        "version": row["version"],
        "target_terminal": row["target_terminal"],
        "message_seq": row["message_seq"],
        "created_logical_time": row["created_logical_time"],
        "earliest_send_at": row["earliest_send_at"],
        "window_end": row["window_end"],
        "remaining_window_seconds": remaining,
        "initial_remaining_seconds": row["initial_remaining_seconds"],
        "status": row["status"],
        "closed_logical_time": row["closed_logical_time"],
        "closed_event_seq": row["closed_event_seq"],
        "close_reason": row["close_reason"],
        "details": _loads(row["details_json"], {}),
    }


def _archive(row: Any) -> dict[str, Any]:
    return {
        "archive_id": row["archive_id"],
        "device_key": row["device_key"],
        "version_min": row["version_min"],
        "version_max": row["version_max"],
        "versions": _loads(row["versions_json"], []),
        "message_seq_min": row["message_seq_min"],
        "message_seq_max": row["message_seq_max"],
        "archived_at": row["archived_at"],
        "expiration_time": row["expiration_time"],
        "retained_visible_version": row["retained_version"],
        "retained_visible_message_seq": row["retained_message_seq"],
        "resendable_max_version": row["resendable_max_version"],
        "resendable_window_end": row["resendable_window_end"],
        "resendable_versions": _loads(row["resendable_versions_json"], []),
        "details": _loads(row["details_json"], {}),
    }


def _ledger(row: Any) -> dict[str, Any]:
    return {
        "ledger_seq": row["ledger_seq"],
        "device_key": row["device_key"],
        "action": row["action"],
        "logical_time": row["logical_time"],
        "event_seq": row["event_seq"],
        "message_seq": row["message_seq"],
        "version": row["version"],
        "target_terminal": row["target_terminal"],
        "resend_id": row["resend_id"],
        "reason": row["reason"],
        "details": _loads(row["details_json"], {}),
    }


def query_device(storage: Storage, device_key: str) -> dict[str, Any]:
    device = storage.row(
        "SELECT * FROM devices WHERE device_key = ?",
        (device_key,),
    )
    if device is None:
        raise QueryError(E_KEY_UNKNOWN, f"unknown device_key: {device_key}")
    meta = run_metadata(storage)
    processed_through = meta["processed_logical_time"]
    state = storage.row(
        "SELECT * FROM device_state WHERE device_key = ?",
        (device_key,),
    )
    suppressions = [
        _suppression(row)
        for row in storage.rows(
            """
            SELECT * FROM suppressions
            WHERE device_key = ?
            ORDER BY message_seq, suppression_id
            """,
            (device_key,),
        )
    ]
    resend_account = [
        _resend(row, processed_through)
        for row in storage.rows(
            """
            SELECT * FROM resend_entries
            WHERE device_key = ?
            ORDER BY resend_id
            """,
            (device_key,),
        )
    ]
    pending_resends = [
        item
        for item in resend_account
        if item["status"] == "pending" and item["remaining_window_seconds"] > 0
    ]
    archives = [
        _archive(row)
        for row in storage.rows(
            "SELECT * FROM archives WHERE device_key = ? ORDER BY archive_id",
            (device_key,),
        )
    ]
    dedup = [
        {
            "version": row["version"],
            "first_message_seq": row["first_message_seq"],
            "first_logical_time": row["first_logical_time"],
            "target_terminal": row["target_terminal"],
            "delivery_count": row["delivery_count"],
            "last_message_seq": row["last_message_seq"],
            "last_logical_time": row["last_logical_time"],
            "last_target_terminal": row["last_target_terminal"],
        }
        for row in storage.rows(
            "SELECT * FROM dedup_versions WHERE device_key = ? ORDER BY version",
            (device_key,),
        )
    ]
    ledger = [
        _ledger(row)
        for row in storage.rows(
            "SELECT * FROM ledger WHERE device_key = ? ORDER BY ledger_seq",
            (device_key,),
        )
    ]
    archive_summary = {
        "archive_count": len(archives),
        "archived_version_ranges": [
            {
                "version_min": item["version_min"],
                "version_max": item["version_max"],
                "versions": item["versions"],
                "archived_at": item["archived_at"],
            }
            for item in archives
        ],
        "last_archived_at": archives[-1]["archived_at"] if archives else None,
        "resendable_boundary": {
            "versions": sorted(
                {
                    item["version"]
                    for item in pending_resends
                }
            ),
            "resendable_max_version": max(
                (item["version"] for item in pending_resends), default=None
            ),
            "resendable_window_end": max(
                (item["window_end"] for item in pending_resends), default=None
            ),
        },
    }
    return {
        "ok": True,
        "device": {
            "device_key": device["device_key"],
            "name": device["name"],
            "retention_seconds": device["retention_seconds"],
            "resend_delay_seconds": device["resend_delay_seconds"],
            "terminal_ids": _loads(device["terminal_ids_json"], []),
        },
        "processed_through": processed_through,
        "run": meta,
        "visible_state": _visible_state(storage, state, processed_through) if state else None,
        "suppressed_records": suppressions,
        "pending_resends": pending_resends,
        "resend_account": resend_account,
        "archive_summary": archive_summary,
        "archives": archives,
        "dedup_versions": dedup,
        "ledger": ledger,
    }


def query_unknown(device_key: str) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "code": E_KEY_UNKNOWN,
            "message": f"unknown device_key: {device_key}",
            "device_key": device_key,
        },
    }


def snapshot(storage: Storage) -> dict[str, Any]:
    meta = run_metadata(storage)
    visible = []
    for row in storage.rows("SELECT * FROM device_state ORDER BY device_key"):
        visible.append(_visible_state(storage, row, meta["processed_logical_time"]))
    suppressions = [
        _suppression(row)
        for row in storage.rows(
            "SELECT * FROM suppressions ORDER BY device_key, message_seq, suppression_id"
        )
    ]
    resend_entries = [
        _resend(row, meta["processed_logical_time"])
        for row in storage.rows("SELECT * FROM resend_entries ORDER BY resend_id")
    ]
    archives = [
        _archive(row)
        for row in storage.rows("SELECT * FROM archives ORDER BY archive_id")
    ]
    ledger = [_ledger(row) for row in storage.rows("SELECT * FROM ledger ORDER BY ledger_seq")]
    rejections = [
        {
            "rejection_id": row["rejection_id"],
            "stream": row["stream"],
            "source_index": row["source_index"],
            "record_id": row["record_id"],
            "code": row["code"],
            "reason": row["reason"],
            "raw_record": row["raw_record"],
        }
        for row in storage.rows("SELECT * FROM input_rejections ORDER BY rejection_id")
    ]
    processed_events = [
        {
            "event_seq": row["event_seq"],
            "kind": row["kind"],
            "record_id": row["record_id"],
            "logical_time": row["logical_time"],
            "message_seq": row["message_seq"],
            "device_key": row["device_key"],
            "version": row["version"],
        }
        for row in storage.rows("SELECT * FROM processed_events ORDER BY event_seq")
    ]
    return {
        "run": meta,
        "visible_states": visible,
        "suppressions": suppressions,
        "resend_entries": resend_entries,
        "pending_resends": [
            item
            for item in resend_entries
            if item["status"] == "pending" and item["remaining_window_seconds"] > 0
        ],
        "archives": archives,
        "ledger": ledger,
        "rejections": rejections,
        "processed_events": processed_events,
    }


def comparable_snapshot(storage: Storage) -> dict[str, Any]:
    data = snapshot(storage)
    return {
        "checkpoint": {
            "processed_event_seq": data["run"]["processed_event_seq"],
            "processed_message_seq": data["run"]["processed_message_seq"],
            "processed_logical_time": data["run"]["processed_logical_time"],
            "timeline_digest": data["run"]["timeline_digest"],
            "input_fingerprint": data["run"]["input_fingerprint"],
        },
        "visible_states": data["visible_states"],
        "suppressions": data["suppressions"],
        "resend_entries": data["resend_entries"],
        "archives": data["archives"],
        "ledger": data["ledger"],
        "rejections": data["rejections"],
        "processed_events": data["processed_events"],
    }


def canonical_snapshot_payload(data: dict[str, Any]) -> str:
    run = data.get("run", {})
    checkpoint = data.get("checkpoint", run)
    return canonical_json(
        {
            "checkpoint": {
                "processed_event_seq": checkpoint["processed_event_seq"],
                "processed_message_seq": checkpoint["processed_message_seq"],
                "processed_logical_time": checkpoint["processed_logical_time"],
                "timeline_digest": checkpoint["timeline_digest"],
                "input_fingerprint": checkpoint["input_fingerprint"],
            },
            "visible_states": data["visible_states"],
            "suppressions": data["suppressions"],
            "resend_entries": data["resend_entries"],
            "archives": data["archives"],
            "ledger": data["ledger"],
            "rejections": data["rejections"],
            "processed_events": data.get("processed_events", []),
        }
    )


def snapshot_digest(storage: Storage) -> str:
    import hashlib

    payload = canonical_snapshot_payload(comparable_snapshot(storage)).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

