"""Immutable versioned snapshots and cross-version comparison."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .scenario import stable_hash

SNAPSHOT_PATTERN = re.compile(r"^v(\d{4,})\.json$")


class SnapshotStore:
    def __init__(self, root: str | Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def versions(self) -> list[int]:
        versions: list[int] = []
        for path in self.root.glob("v*.json"):
            match = SNAPSHOT_PATTERN.match(path.name)
            if match:
                versions.append(int(match.group(1)))
        return sorted(versions)

    def next_version(self) -> int:
        versions = self.versions()
        return versions[-1] + 1 if versions else 1

    def path_for(self, version: int) -> Path:
        return self.root / f"v{version:04d}.json"

    def load(self, version: int) -> dict[str, Any]:
        with self.path_for(version).open("r", encoding="utf-8") as handle:
            return json.load(handle)

    def load_previous(self) -> dict[str, Any] | None:
        versions = self.versions()
        if not versions:
            return None
        return self.load(versions[-1])

    def write(self, payload: dict[str, Any]) -> Path:
        version = int(payload["snapshot_version"])
        path = self.path_for(version)
        if path.exists():
            raise FileExistsError(f"snapshot already exists: {path}")
        temp_path = path.with_suffix(".json.tmp")
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(
                payload,
                handle,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            )
            handle.write("\n")
        temp_path.replace(path)
        self._write_manifest()
        return path

    def _write_manifest(self) -> None:
        manifest = {
            "versions": self.versions(),
            "latest_version": self.versions()[-1] if self.versions() else None,
        }
        temp_path = self.root / "manifest.json.tmp"
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(manifest, handle, ensure_ascii=False, sort_keys=True, indent=2)
            handle.write("\n")
        temp_path.replace(self.root / "manifest.json")


def build_snapshot_payload(
    *,
    version: int,
    engine_version: str,
    config: Any,
    scenario: dict[str, Any],
    result: dict[str, Any],
    validation: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema_version": "1.0",
        "engine_version": engine_version,
        "snapshot_version": version,
        "config_hash": stable_hash(config.to_dict()),
        "config": config.to_dict(),
        "scenario_fingerprint": scenario["fingerprint"],
        "event_signature": scenario["event_signature"],
        "event_timeline": scenario["event_timeline"],
        "summary": result["summary"],
        "slot_decisions": result["slot_decisions"],
        "rate_curve": result["rate_curve"],
        "latency_ledger": result["latency_ledger"],
        "underruns": result["underruns"],
        "sync_warnings": result["sync_warnings"],
        "validation": validation,
    }


def _event_metrics(
    snapshot: dict[str, Any], event_id: str
) -> dict[str, Any]:
    decisions = snapshot["slot_decisions"]
    ledger = snapshot["latency_ledger"]
    underruns = snapshot["underruns"]
    warnings = snapshot["sync_warnings"]
    indices = [
        index
        for index, row in enumerate(decisions)
        if event_id in row["double_talk_ids"]
    ]
    if not indices:
        return {
            "slot_indices": [],
            "min_target_buffer_ms": None,
            "mean_target_buffer_ms": None,
            "min_observed_water_ms": None,
            "underrun_count": 0,
            "delay_at_end_ms": None,
            "sync_warning_count": 0,
        }
    targets = [float(decisions[index]["target_buffer_ms"]) for index in indices]
    waters = [float(ledger[index]["min_water_ms"]) for index in indices]
    last_index = indices[-1]
    event_underruns = [
        row for row in underruns if int(row["slot_index"]) in indices
    ]
    event_warnings = [
        row for row in warnings if row["double_talk_id"] == event_id
    ]
    return {
        "slot_indices": indices,
        "min_target_buffer_ms": round(min(targets), 6),
        "mean_target_buffer_ms": round(sum(targets) / len(targets), 6),
        "min_observed_water_ms": round(min(waters), 6),
        "underrun_count": len(event_underruns),
        "delay_at_end_ms": round(float(ledger[last_index]["end_delay_ms"]), 6),
        "sync_warning_count": len(event_warnings),
    }


def _delta(current: Any, previous: Any) -> Any:
    if current is None or previous is None:
        return None
    return round(float(current) - float(previous), 6)


def compare_snapshots(
    previous: dict[str, Any] | None, current: dict[str, Any]
) -> dict[str, Any]:
    if previous is None:
        return {
            "has_previous": False,
            "previous_version": None,
            "current_version": current["snapshot_version"],
            "double_talk_segments": [],
            "changed_water_decisions_with_unchanged_events": [],
            "changed_water_decision_count": 0,
            "event_signature_changed": None,
            "summary": {
                "compared_double_talk_segments": 0,
                "unchanged_double_talk_segments": 0,
                "decision_changes_on_unchanged_events": 0,
                "note": "no previous snapshot",
            },
        }

    previous_events = {
        event["id"]: event
        for event in previous.get("event_timeline", {}).get("double_talk_events", [])
    }
    current_events = {
        event["id"]: event
        for event in current.get("event_timeline", {}).get("double_talk_events", [])
    }
    segments: list[dict[str, Any]] = []
    for event_id, event in sorted(current_events.items()):
        previous_event = previous_events.get(event_id)
        same_event = (
            previous_event is not None
            and previous_event.get("signature") == event.get("signature")
        )
        current_metrics = _event_metrics(current, event_id)
        previous_metrics = (
            _event_metrics(previous, event_id) if same_event else None
        )
        segment: dict[str, Any] = {
            "double_talk_id": event_id,
            "signature": event.get("signature"),
            "event_unchanged": same_event,
            "start_ms": event.get("start_ms"),
            "end_ms": event.get("end_ms"),
            "previous": previous_metrics,
            "current": current_metrics,
            "delta": None,
        }
        if previous_metrics is not None:
            segment["delta"] = {
                "min_target_buffer_ms": _delta(
                    current_metrics["min_target_buffer_ms"],
                    previous_metrics["min_target_buffer_ms"],
                ),
                "mean_target_buffer_ms": _delta(
                    current_metrics["mean_target_buffer_ms"],
                    previous_metrics["mean_target_buffer_ms"],
                ),
                "min_observed_water_ms": _delta(
                    current_metrics["min_observed_water_ms"],
                    previous_metrics["min_observed_water_ms"],
                ),
                "underrun_count": current_metrics["underrun_count"]
                - previous_metrics["underrun_count"],
                "delay_at_end_ms": _delta(
                    current_metrics["delay_at_end_ms"],
                    previous_metrics["delay_at_end_ms"],
                ),
                "sync_warning_count": current_metrics["sync_warning_count"]
                - previous_metrics["sync_warning_count"],
            }
        segments.append(segment)

    previous_decisions = previous.get("slot_decisions", [])
    current_decisions = current.get("slot_decisions", [])
    changed: list[dict[str, Any]] = []
    comparable = min(len(previous_decisions), len(current_decisions))
    for index in range(comparable):
        old = previous_decisions[index]
        new = current_decisions[index]
        if old.get("event_signature") != new.get("event_signature"):
            continue
        fields = (
            "minimum_buffer_ms",
            "lower_buffer_ms",
            "upper_buffer_ms",
            "target_buffer_ms",
            "status",
        )
        changed_fields = {
            field: {"previous": old.get(field), "current": new.get(field)}
            for field in fields
            if old.get(field) != new.get(field)
        }
        if changed_fields:
            changed.append(
                {
                    "slot_index": index,
                    "start_ms": new.get("start_ms"),
                    "end_ms": new.get("end_ms"),
                    "event_signature": new.get("event_signature"),
                    "double_talk_ids": new.get("double_talk_ids", []),
                    "changed_fields": changed_fields,
                }
            )

    return {
        "has_previous": True,
        "previous_version": previous.get("snapshot_version"),
        "current_version": current.get("snapshot_version"),
        "event_signature_changed": previous.get("event_signature")
        != current.get("event_signature"),
        "double_talk_segments": segments,
        "changed_water_decisions_with_unchanged_events": changed,
        "changed_water_decision_count": len(changed),
        "summary": {
            "compared_double_talk_segments": len(segments),
            "unchanged_double_talk_segments": sum(
                1 for segment in segments if segment["event_unchanged"]
            ),
            "decision_changes_on_unchanged_events": len(changed),
        },
    }


def comparison_csv_rows(comparison: dict[str, Any]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for segment in comparison.get("double_talk_segments", []):
        delta = segment.get("delta") or {}
        current = segment.get("current") or {}
        previous = segment.get("previous") or {}
        rows.append(
            {
                "double_talk_id": segment["double_talk_id"],
                "event_unchanged": segment["event_unchanged"],
                "start_ms": segment["start_ms"],
                "end_ms": segment["end_ms"],
                "previous_min_target_ms": previous.get("min_target_buffer_ms"),
                "current_min_target_ms": current.get("min_target_buffer_ms"),
                "min_target_delta_ms": delta.get("min_target_buffer_ms"),
                "previous_underruns": previous.get("underrun_count"),
                "current_underruns": current.get("underrun_count"),
                "underrun_delta": delta.get("underrun_count"),
                "previous_delay_ms": previous.get("delay_at_end_ms"),
                "current_delay_ms": current.get("delay_at_end_ms"),
                "delay_delta_ms": delta.get("delay_at_end_ms"),
                "previous_sync_warnings": previous.get("sync_warning_count"),
                "current_sync_warnings": current.get("sync_warning_count"),
                "sync_warning_delta": delta.get("sync_warning_count"),
            }
        )
    return rows


def snapshot_canonical_hash(payload: dict[str, Any]) -> str:
    return stable_hash(payload)
