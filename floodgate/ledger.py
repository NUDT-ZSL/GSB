"""Append-only, idempotent decision audit ledger."""

from __future__ import annotations

import os
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from . import ENGINE_VERSION
from .util import (
    append_json_line,
    canonical_json,
    ensure_newline_terminated,
    read_json_lines_lenient,
    sha256_bytes,
    stable_text,
)


def compute_run_id(
    events_hash: str, scaling_hash: str, *, engine_version: str = ENGINE_VERSION
) -> str:
    payload = canonical_json(
        {
            "engine_version": engine_version,
            "events_sha256": events_hash,
            "scaling_sha256": scaling_hash,
        }
    ).encode("utf-8")
    return sha256_bytes(payload)


def ledger_entry(
    *,
    run_id: str,
    events_hash: str,
    scaling_hash: str,
    decision: dict[str, Any],
) -> dict[str, Any]:
    ledger_id = stable_text(
        "ledger-entry", run_id, decision["service_id"], decision["logical_tick"]
    )
    indicators = [
        {
            "station_id": indicator["station_id"],
            "metric": indicator["metric"],
            "endpoint": indicator.get("endpoint"),
            "value": indicator.get("value"),
            "observed": indicator.get("observed"),
            "source": indicator["source"],
            "confidence": indicator["confidence"],
            "value_is_estimate": indicator["value_is_estimate"],
            "missing_interval_id": indicator.get("missing_interval_id"),
            "relation_id": indicator.get("relation_id"),
            "basis_station_ids": indicator.get("basis_station_ids", []),
            "event_id": indicator.get("event_id"),
            "basis_event_ids": indicator.get("basis_event_ids", []),
            "threshold_matched": indicator.get("threshold_matched"),
            "indicator_expected_replicas": indicator.get(
                "indicator_expected_replicas"
            ),
        }
        for indicator in decision["indicators"]
    ]
    return {
        "schema_version": 1,
        "engine_version": ENGINE_VERSION,
        "ledger_id": ledger_id,
        "run_id": run_id,
        "events_sha256": events_hash,
        "scaling_sha256": scaling_hash,
        "service_id": decision["service_id"],
        "role": decision["role"],
        "logical_tick": decision["logical_tick"],
        "logical_time": decision["logical_time"],
        "direction": decision["direction"],
        "direction_requested": decision["direction_requested"],
        "replicas_before": decision["replicas_before"],
        "replicas_after": decision["replicas_after"],
        "desired_replicas": decision["desired_replicas"],
        "desired_after_retention_floor": decision[
            "desired_after_retention_floor"
        ],
        "retention_floor": decision["retention_floor"],
        "retention_floor_applied": decision["retention_floor_applied"],
        "estimated_metric_used": decision["estimated_metric_used"],
        "indicators": indicators,
        "cool_down_blocked": decision["cool_down"]["blocked"],
        "cool_down": decision["cool_down"],
        "step_limited": decision["step_control"]["limited"],
        "step_control": decision["step_control"],
        "suppressed": decision["suppressed"],
        "suppression_codes": decision["suppression_codes"],
        "suppression_reason": decision["suppression_reason"],
        "blind_spot_hold": decision["blind_spot_hold"],
        "low_confidence_hold": decision["low_confidence_hold"],
        "blind_spot_reinforced": decision["blind_spot_reinforced"],
        "reason_code": decision["reason_code"],
        "decision_reason": decision["decision_reason"],
        "trigger_classification": decision.get("trigger_classification"),
        "capacity": decision["capacity"],
    }


@contextmanager
def _exclusive_file_lock(path: Path) -> Iterator[None]:
    """Serialize appends using the standard-library fcntl lock on Linux."""
    lock_path = path.with_suffix(path.suffix + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+", encoding="utf-8")
    try:
        try:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
        except ImportError:  # pragma: no cover - Linux is the required runtime
            pass
        yield
    finally:
        try:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except ImportError:  # pragma: no cover
            pass
        handle.close()


def append_ledger(
    path: str | os.PathLike[str],
    *,
    run_id: str,
    events_hash: str,
    scaling_hash: str,
    decisions: list[dict[str, Any]],
) -> dict[str, Any]:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with _exclusive_file_lock(destination):
        if not destination.exists():
            destination.touch()
        ensure_newline_terminated(destination)
        existing, skipped_corrupt_lines = read_json_lines_lenient(destination)
        existing_ids = {
            str(record.get("ledger_id"))
            for record in existing
            if record.get("ledger_id")
        }
        existing_for_run = [
            record for record in existing if str(record.get("run_id")) == run_id
        ]
        service_resume: dict[str, dict[str, Any]] = {}
        for record in existing_for_run:
            service_id = str(record.get("service_id"))
            current = service_resume.get(service_id)
            if current is None or int(record.get("logical_tick", -1)) >= int(
                current.get("logical_tick", -1)
            ):
                service_resume[service_id] = {
                    "logical_tick": record.get("logical_tick"),
                    "replicas_after": record.get("replicas_after"),
                }

        appended = 0
        with open(destination, "a", encoding="utf-8", newline="\n") as handle:
            for decision in decisions:
                entry = ledger_entry(
                    run_id=run_id,
                    events_hash=events_hash,
                    scaling_hash=scaling_hash,
                    decision=decision,
                )
                if entry["ledger_id"] in existing_ids:
                    continue
                append_json_line(handle, entry)
                existing_ids.add(entry["ledger_id"])
                appended += 1

    final_records, _ = read_json_lines_lenient(destination)
    final_for_run = [
        record
        for record in final_records
        if str(record.get("run_id")) == run_id
    ]
    keys = {
        (record.get("service_id"), record.get("logical_tick"))
        for record in final_for_run
    }
    return {
        "path": str(destination),
        "run_id": run_id,
        "appended_entries": appended,
        "existing_entries_for_run": len(existing_for_run),
        "total_entries_for_run": len(final_for_run),
        "unique_service_tick_keys": len(keys),
        "duplicate_service_tick_keys": len(final_for_run) - len(keys),
        "resumed_from": service_resume,
        "resumed_from_tick": (
            max(
                int(record.get("logical_tick", -1))
                for record in existing_for_run
            )
            if existing_for_run
            else None
        ),
        "ignored_corrupt_lines": skipped_corrupt_lines,
        "append_only": True,
    }

