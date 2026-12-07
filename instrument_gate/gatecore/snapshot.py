"""Snapshot persistence, historical lookup, and re-admission comparison."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import SCHEMA_VERSION, GateError, read_json, write_json
from .engine import build_blindspot_report, latest_decisions_by_task
from .timeline import UNKNOWN


def new_snapshot() -> dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "snapshot_version": 0,
        "updated_logical_ms": 0,
        "datasets": [],
        "graph": None,
        "decisions": [],
        "latest_decision_ids": {},
        "blindspots": None,
    }


def load_snapshot(path: str | Path) -> dict[str, Any]:
    snapshot_path = Path(path)
    if not snapshot_path.is_file():
        return new_snapshot()
    snapshot = read_json(snapshot_path)
    if not isinstance(snapshot, dict):
        raise GateError(f"Snapshot {snapshot_path} must be a JSON object")
    if snapshot.get("schema_version") != SCHEMA_VERSION:
        raise GateError(
            f"Snapshot schema version {snapshot.get('schema_version')} is not supported"
        )
    snapshot.setdefault("decisions", [])
    snapshot.setdefault("latest_decision_ids", {})
    snapshot.setdefault("datasets", [])
    snapshot.setdefault("snapshot_version", 0)
    snapshot.setdefault("updated_logical_ms", 0)
    return snapshot


def save_snapshot(path: str | Path, snapshot: dict[str, Any]) -> None:
    write_json(path, snapshot)


def _dep_signature(dep: dict[str, Any]) -> dict[str, Any]:
    source = dep.get("observation_source", {})
    inference = dep.get("inference") or {}
    return {
        "observed_status": dep.get("observed_status"),
        "effective_status": dep.get("effective_status"),
        "confidence": dep.get("confidence"),
        "source_kind": source.get("kind"),
        "endpoint_id": source.get("endpoint_id"),
        "visible_winner_record_ids": source.get("visible_winner_record_ids", []),
        "visible_upload_ids": source.get("visible_upload_ids", []),
        "covered_record_count": source.get("covered_record_count", 0),
        "task_dependency_status": source.get("upstream_dependency_status", []),
        "inference_mode": inference.get("mode"),
        "support_type": inference.get("support_type"),
        "inference_status": inference.get("inferred_status"),
        "inference_confidence": inference.get("confidence"),
        "inference_source_endpoint_id": inference.get("source_endpoint_id"),
        "inference_relation_id": inference.get("relation_id"),
        "inference_applied": inference.get("inference_applied", False),
    }


def compare_decisions(
    previous: dict[str, Any] | None,
    current: dict[str, Any],
) -> dict[str, Any]:
    if previous is None:
        return {
            "status": "FIRST_DECISION",
            "previous_decision_id": None,
            "changed": True,
            "conclusion_changed": True,
            "source_changed": True,
            "changes": [],
        }
    before_map = {dep["dep_id"]: dep for dep in previous.get("dependencies", [])}
    after_map = {dep["dep_id"]: dep for dep in current.get("dependencies", [])}
    changes = []
    for dep_id in sorted(set(before_map) | set(after_map)):
        before_dep = before_map.get(dep_id)
        after_dep = after_map.get(dep_id)
        before_sig = _dep_signature(before_dep) if before_dep else None
        after_sig = _dep_signature(after_dep) if after_dep else None
        if before_sig != after_sig:
            changes.append(
                {
                    "dep_id": dep_id,
                    "before": before_sig,
                    "after": after_sig,
                    "source_changed": (
                        (before_sig or {}).get("visible_winner_record_ids")
                        != (after_sig or {}).get("visible_winner_record_ids")
                        or (before_sig or {}).get("visible_upload_ids")
                        != (after_sig or {}).get("visible_upload_ids")
                        or (before_sig or {}).get("covered_record_count")
                        != (after_sig or {}).get("covered_record_count")
                        or (before_sig or {}).get("inference_mode")
                        != (after_sig or {}).get("inference_mode")
                    ),
                }
            )
    conclusion_changed = any(
        previous.get(field) != current.get(field)
        for field in ("result", "reason_code", "decided_at_ms")
    )
    source_changed = bool(changes)
    return {
        "status": "RE_ADMISSION",
        "previous_decision_id": previous.get("decision_id"),
        "changed": conclusion_changed or source_changed,
        "conclusion_changed": conclusion_changed,
        "source_changed": source_changed,
        "changes": changes,
    }


def append_decision(
    snapshot: dict[str, Any],
    decision: dict[str, Any],
) -> dict[str, Any]:
    task_id = decision["task_id"]
    previous = None
    for item in reversed(snapshot["decisions"]):
        if item["task_id"] == task_id:
            previous = item
            break
    revision = 1 + sum(
        1 for item in snapshot["decisions"] if item["task_id"] == task_id
    )
    stored = dict(decision)
    stored["decision_sequence"] = len(snapshot["decisions"]) + 1
    stored["revision"] = revision
    stored["decision_id"] = (
        f"{task_id}@admission={decision['admission_ms']}#rev={revision}"
    )
    stored["previous_decision_id"] = (
        previous.get("decision_id") if previous is not None else None
    )
    stored["comparison"] = compare_decisions(previous, stored)
    snapshot["decisions"].append(stored)
    snapshot["latest_decision_ids"][task_id] = stored["decision_id"]
    return stored


def finalize_snapshot(
    snapshot: dict[str, Any],
    bundle: dict[str, Any],
    dataset_fingerprint: str | None = None,
    data_dir: str | None = None,
) -> dict[str, Any]:
    latest = latest_decisions_by_task(snapshot["decisions"])
    snapshot["snapshot_version"] = int(snapshot.get("snapshot_version", 0)) + 1
    snapshot["updated_logical_ms"] = max(
        [snapshot.get("updated_logical_ms", 0)]
        + [decision["decided_at_ms"] for decision in snapshot["decisions"]]
        + [decision["deadline_ms"] for decision in snapshot["decisions"]]
    )
    snapshot["graph"] = bundle["graph"]
    snapshot["blindspots"] = build_blindspot_report(bundle, latest)
    allowed = []
    blocked = []
    for task_id, decision in latest.items():
        task = bundle["reservations_by_task"].get(task_id, decision.get("reservation", {}))
        summary = {
            "task_id": task_id,
            "decision_id": decision["decision_id"],
            "instrument_id": task.get("instrument_id"),
            "admission_ms": decision["admission_ms"],
            "decided_at_ms": decision["decided_at_ms"],
            "reason_code": decision["reason_code"],
        }
        if decision["result"] == "ALLOWED":
            allowed.append(summary)
        else:
            first = decision.get("first_blocking_dependency") or {}
            summary["first_blocking_dependency_id"] = first.get("dep_id")
            summary["first_blocking_endpoint_id"] = first.get("endpoint_id")
            summary["first_blocking_effective_status"] = first.get("effective_status")
            blocked.append(summary)
    allowed.sort(key=lambda item: (item["instrument_id"] or "", item["task_id"]))
    blocked.sort(key=lambda item: (item["instrument_id"] or "", item["task_id"]))
    snapshot["gate_summary"] = {
        "allowed_task_count": len(allowed),
        "blocked_task_count": len(blocked),
        "allowed_tasks": allowed,
        "blocked_tasks": blocked,
    }
    snapshot["latest_decision_ids"] = {
        task_id: decision["decision_id"] for task_id, decision in latest.items()
    }
    if dataset_fingerprint:
        datasets = [
            item for item in snapshot.get("datasets", [])
            if item.get("fingerprint") != dataset_fingerprint
        ]
        datasets.append(
            {
                "fingerprint": dataset_fingerprint,
                "data_dir": data_dir,
                "last_seen_logical_ms": snapshot["updated_logical_ms"],
            }
        )
        datasets.sort(key=lambda item: (item.get("fingerprint", ""), item.get("data_dir") or ""))
        snapshot["datasets"] = datasets
    return snapshot


def find_decision(
    snapshot: dict[str, Any],
    task_id: str | None = None,
    at_ms: int | None = None,
    decision_id: str | None = None,
) -> dict[str, Any] | None:
    if decision_id:
        for decision in snapshot["decisions"]:
            if decision["decision_id"] == decision_id:
                return decision
        return None
    candidates = list(snapshot["decisions"])
    if task_id:
        candidates = [item for item in candidates if item["task_id"] == task_id]
    if at_ms is not None:
        candidates = [item for item in candidates if item["decided_at_ms"] <= at_ms]
    if not candidates:
        return None
    return max(candidates, key=lambda item: item["decision_sequence"])


def decision_summary(decision: dict[str, Any]) -> dict[str, Any]:
    required = [dep for dep in decision["dependencies"] if dep["required"]]
    return {
        "decision_id": decision["decision_id"],
        "task_id": decision["task_id"],
        "revision": decision["revision"],
        "result": decision["result"],
        "reason_code": decision["reason_code"],
        "admission_ms": decision["admission_ms"],
        "deadline_ms": decision["deadline_ms"],
        "decided_at_ms": decision["decided_at_ms"],
        "wait_time_ms": decision["wait_time_ms"],
        "required_dependency_count": len(required),
        "not_ready_dependency_count": sum(
            dep["effective_status"] == "NOT_READY" for dep in required
        ),
        "unknown_dependency_count": sum(
            dep["effective_status"] == UNKNOWN for dep in required
        ),
        "comparison": decision.get("comparison"),
    }
