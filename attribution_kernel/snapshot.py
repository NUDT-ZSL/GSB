"""Persistent per-request segment snapshots and append-only attribution history."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .common import deterministic_id, load_json, write_json, write_jsonl

SNAPSHOT_SCHEMA = "request-segment-snapshot/v1"
HISTORY_FILENAME = "attribution_history.jsonl"
LATEST_SNAPSHOT_NAME = "segment_snapshot.json"


class SnapshotVersionConflictError(RuntimeError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def build_segment_snapshot(
    analysis_result: dict[str, Any],
    topology_path: Path | str | None,
    snapshot_id: str | None = None,
) -> dict[str, Any]:
    topology_validation = analysis_result.get("topology_validation", {})
    snapshot_requests: dict[str, Any] = {}
    for result in analysis_result.get("requests", []):
        request_id = str(result["request_id"])
        segment_snapshots = []
        for segment in result.get("segment_details", []):
            segment_snapshots.append(
                {
                    "edge_id": segment["edge_id"],
                    "edge_order": segment["edge_order"],
                    "direction": segment["direction"],
                    "source": segment["source"],
                    "target": segment["target"],
                    "accounting_status": segment["accounting_status"],
                    "setup_ms": segment["setup_ms"],
                    "transfer_ms": segment["transfer_ms"],
                    "latency_ms": segment["latency_ms"],
                    "payload_bytes": segment["payload_bytes"],
                    "dropped_bytes": segment["dropped_bytes"],
                    "drop_ratio": segment["drop_ratio"],
                    "segment_start_ms": segment["segment_start_ms"],
                    "segment_end_ms": segment["segment_end_ms"],
                    "frozen_at_ms": segment.get("frozen_at_ms"),
                }
            )
        pre_interruption = None
        if result.get("interruption"):
            pre_interruption = {
                "interruption": result["interruption"],
                "status": result["status"],
                "frozen_at_ms": result["end_ms"],
                "segment_snapshots": segment_snapshots,
                "path_edge_ids": result["path_edge_ids"],
            }
        snapshot_requests[request_id] = {
            "request_id": request_id,
            "teacher_id": result.get("teacher_id"),
            "status": result["status"],
            "arrival_ms": result["arrival_ms"],
            "persisted_at_ms": result["end_ms"],
            "path_edge_ids": result["path_edge_ids"],
            "segment_snapshots": segment_snapshots,
            "pre_interruption_state": pre_interruption,
            "attribution": result.get("attribution"),
        }

    run_id = analysis_result.get("result_id") or deterministic_id(
        "RUN",
        analysis_result.get("topology_version"),
        analysis_result.get("seed"),
    )
    snapshot = {
        "snapshot_schema": SNAPSHOT_SCHEMA,
        "snapshot_id": snapshot_id or deterministic_id("SS", run_id, "segment-snapshot"),
        "run_id": run_id,
        "created_at_utc": _utc_now_iso(),
        "kernel_version": analysis_result.get("kernel_version"),
        "seed": analysis_result.get("seed"),
        "topology_version": analysis_result.get("topology_version"),
        "topology_file_sha256": analysis_result.get("topology_file_sha256"),
        "topology_source_path": str(topology_path) if topology_path else None,
        "replacement_policy": "atomic_whole_file_replace",
        "request_count": len(snapshot_requests),
        "requests": snapshot_requests,
    }
    return snapshot


def save_snapshot(
    output_dir: Path | str,
    snapshot: dict[str, Any],
) -> tuple[Path, Path]:
    output = Path(output_dir)
    snapshot_dir = output / "snapshots"
    runs_dir = snapshot_dir / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    latest_path = snapshot_dir / LATEST_SNAPSHOT_NAME

    previous_id = None
    previous_version = None
    if latest_path.exists():
        try:
            previous = load_json(latest_path)
            previous_id = previous.get("snapshot_id")
            previous_version = previous.get("topology_version")
        except (json.JSONDecodeError, OSError):
            previous_id = "unreadable_previous_snapshot"

    snapshot["replacement"] = {
        "mode": "atomic_full_replace",
        "previous_snapshot_id": previous_id,
        "previous_topology_version": previous_version,
        "version_changed": previous_version not in (None, snapshot["topology_version"]),
    }

    run_path = runs_dir / f"{snapshot['snapshot_id']}.json"
    write_json(run_path, snapshot)
    write_json(latest_path, snapshot)
    return latest_path, run_path


def load_snapshot(path: Path | str) -> dict[str, Any]:
    return load_json(path)


def check_snapshot_topology_compatibility(
    snapshot: dict[str, Any],
    topology_version: str,
    topology_sha256: str | None,
    *,
    raise_on_conflict: bool = True,
) -> dict[str, Any]:
    conflicts: list[dict[str, Any]] = []
    if snapshot.get("snapshot_schema") != SNAPSHOT_SCHEMA:
        conflicts.append(
            {
                "field": "snapshot_schema",
                "snapshot_value": snapshot.get("snapshot_schema"),
                "expected_value": SNAPSHOT_SCHEMA,
                "reason_code": "snapshot_schema_mismatch",
            }
        )
    if snapshot.get("topology_version") != topology_version:
        conflicts.append(
            {
                "field": "topology_version",
                "snapshot_value": snapshot.get("topology_version"),
                "current_value": topology_version,
                "reason_code": "topology_version_conflict",
                "message": "旧版本快照不得与新拓扑混用",
            }
        )
    if topology_sha256 and snapshot.get("topology_file_sha256") not in (None, topology_sha256):
        conflicts.append(
            {
                "field": "topology_file_sha256",
                "snapshot_value": snapshot.get("topology_file_sha256"),
                "current_value": topology_sha256,
                "reason_code": "topology_hash_conflict",
                "message": "拓扑文件内容指纹与快照不一致",
            }
        )
    report = {
        "compatible": not conflicts,
        "conflicts": conflicts,
        "snapshot_id": snapshot.get("snapshot_id"),
        "snapshot_topology_version": snapshot.get("topology_version"),
        "current_topology_version": topology_version,
    }
    if conflicts and raise_on_conflict:
        raise SnapshotVersionConflictError(
            "snapshot/topology version conflict; refusing mixed recovery", report
        )
    return report


def append_attribution_history(
    output_dir: Path | str,
    analysis_result: dict[str, Any],
    *,
    mode: str = "full_run",
    extra_records: list[dict[str, Any]] | None = None,
) -> Path:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    history_path = output / HISTORY_FILENAME
    existing_keys: set[str] = set()
    if history_path.exists():
        for line in history_path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            key = row.get("history_key")
            if key:
                existing_keys.add(str(key))

    run_id = analysis_result.get("result_id") or "unknown-run"
    records: list[dict[str, Any]] = []
    for result in analysis_result.get("requests", []):
        attribution = result.get("attribution") or {}
        key = f"{mode}:{run_id}:{result['request_id']}"
        if key in existing_keys:
            continue
        records.append(
            {
                "history_key": key,
                "history_record_id": deterministic_id("HIST", key),
                "recorded_at_utc": _utc_now_iso(),
                "mode": mode,
                "run_id": run_id,
                "seed": analysis_result.get("seed"),
                "topology_version": analysis_result.get("topology_version"),
                "topology_file_sha256": analysis_result.get("topology_file_sha256"),
                "snapshot_id": analysis_result.get("snapshot_id"),
                "request_id": result["request_id"],
                "teacher_id": result.get("teacher_id"),
                "request_status": result.get("status"),
                "attribution_status": attribution.get("attribution_status"),
                "primary_edge_id": attribution.get("primary_edge_id"),
                "primary_direction": attribution.get("primary_direction"),
                "primary_interval_ids": attribution.get("primary_interval_ids", []),
                "score": attribution.get("score"),
                "candidate_edge_ids": [
                    candidate.get("edge_id") for candidate in attribution.get("ranking", [])
                ],
                "segment_state_trace": [
                    {
                        "edge_id": segment["edge_id"],
                        "direction": segment["direction"],
                        "latency_ms": segment["latency_ms"],
                        "dropped_bytes": segment["dropped_bytes"],
                        "accounting_status": segment["accounting_status"],
                        "frozen_at_ms": segment.get("frozen_at_ms"),
                    }
                    for segment in result.get("segment_details", [])
                ],
                "source_artifact": "analysis_result.json" if mode == "full_run" else "recovery_result.json",
            }
        )
    for extra in extra_records or []:
        key = str(extra.get("history_key") or "")
        if key and key in existing_keys:
            continue
        records.append(extra)

    if records:
        with history_path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")) + "\n")
    return history_path


def write_retention_policy(output_dir: Path | str, policy: dict[str, Any]) -> Path:
    retention = policy.get("history_retention", {})
    document = {
        "schema": "history-retention-policy/v1",
        "attribution_history_file": HISTORY_FILENAME,
        "snapshot_latest_file": LATEST_SNAPSHOT_NAME,
        "snapshot_run_directory": "snapshots/runs/",
        "policy": retention,
        "recovery_traceability": (
            "Each interrupted request's pre-interruption segment state is stored in "
            "snapshot.requests[request_id].pre_interruption_state and mirrored in the "
            "append-only attribution history segment_state_trace."
        ),
        "version_rule": (
            "Snapshots carry topology_version and topology_file_sha256; recovery refuses "
            "to mix an old snapshot with a changed topology."
        ),
    }
    return write_json(Path(output_dir) / "history_retention.json", document)
