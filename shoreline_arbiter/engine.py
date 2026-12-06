"""End-to-end arbitration pipeline."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .availability import AvailabilityTimeline
from .election import appointment_version_id, negotiate_primaries
from .inputs import (
    build_shard_specs,
    input_fingerprint,
    load_json,
    load_json_or_jsonl,
    parse_events,
    parse_manifest,
    parse_reads,
    parse_replica_logs,
    validate_inputs,
)
from .persistence import build_state, validate_persisted_state, write_state_atomically
from .reads import execute_reads
from .repair import plan_repairs
from .util import canonical_json, public_record, sha256_text
from .versions import resolve_all_visibility


def _write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )


def _write_sequence(
    records: list[dict[str, Any]],
) -> dict[tuple[str, str, str], list[dict[str, Any]]]:
    sequence: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for record in sorted(
        records,
        key=lambda item: (
            item["segment_id"],
            item["epoch_id"],
            item["object_key"],
            item["commit_seq"],
            item["term"],
            item["replica_id"],
            item["event_index"],
            item["_input_index"],
        ),
    ):
        key = (record["segment_id"], record["epoch_id"], record["object_key"])
        sequence.setdefault(key, []).append(
            {
                **public_record(record),
                "version_id": record["_version_id"],
            }
        )
    return sequence


def _invalid_record_output(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "record_type": "replica_log",
        "input_index": record["_input_index"],
        "replica_id": record["replica_id"],
        "segment_id": record["segment_id"],
        "epoch_id": record["epoch_id"],
        "object_key": record["object_key"],
        "shard_id": record["shard_id"],
        "term": record["term"],
        "commit_seq": record["commit_seq"],
        "tombstone": record["tombstone"],
        "content_digest": record["content_digest"],
        "errors": record["_invalid_reasons"],
    }


def _manifest_invalid_outputs(manifest: dict[str, Any]) -> list[dict[str, Any]]:
    outputs = []
    for key in sorted(manifest.get("duplicate_keys", set())):
        entries = [
            obj
            for obj in manifest["objects"]
            if (obj["segment_id"], obj["epoch_id"], obj["object_key"]) == key
        ]
        outputs.append(
            {
                "record_type": "manifest_registration",
                "input_index": None,
                "replica_id": None,
                "segment_id": key[0],
                "epoch_id": key[1],
                "object_key": key[2],
                "shard_id": entries[0]["shard_id"] if entries else "",
                "term": None,
                "commit_seq": None,
                "tombstone": False,
                "content_digest": None,
                "registration_indexes": sorted(entry["_index"] for entry in entries),
                "errors": (
                    entries[0]["_invalid_reasons"]
                    if entries
                    else [
                        {
                            "code": "E_KEY_INVALID",
                            "reason": "OBJECT_KEY_DUPLICATE_REGISTRATION",
                        }
                    ]
                ),
            }
        )
    return outputs


def _repair_watermarks(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "shard_id": item["shard_id"],
            "replica_id": item["replica_id"],
            "segment_id": item["segment_id"],
            "epoch_id": item["epoch_id"],
            "object_key": item["object_key"],
            "baseline_version_id": item["baseline_version_id"],
            "status": item["status"],
            "retry_required": item["retry_required"],
        }
        for item in items
    ]


def run_arbitration(
    manifest_path: str | Path,
    logs_path: str | Path,
    events_path: str | Path,
    reads_path: str | Path,
    output_dir: str | Path,
    state_path: str | Path | None = None,
    truth_path: str | Path | None = None,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if state_path is None:
        state_path = output_dir / "state.json"

    manifest_document = load_json(manifest_path)
    log_document = load_json_or_jsonl(logs_path)
    event_document = load_json(events_path)
    read_document = load_json(reads_path)

    fingerprint = input_fingerprint(
        manifest_document, log_document, event_document, read_document
    )
    manifest = parse_manifest(manifest_document)
    records = parse_replica_logs(log_document)
    events = parse_events(event_document)
    requests = parse_reads(read_document)

    shard_specs = build_shard_specs(manifest, records, events)
    valid_records, invalid_records = validate_inputs(manifest, records, shard_specs)
    timeline = AvailabilityTimeline(events)
    primaries = negotiate_primaries(shard_specs, events, timeline)
    candidates, visibility, write_confirmations, rejected_writes = resolve_all_visibility(
        manifest, valid_records, shard_specs, primaries, timeline
    )
    repairs = plan_repairs(
        manifest,
        valid_records,
        visibility,
        candidates,
        shard_specs,
        primaries,
        timeline,
    )

    baseline_map = repairs["baseline_version_ids"]
    for shard_result in primaries["shards"].values():
        for appointment in shard_result["appointments"]:
            appointment["baseline_version_ids"] = baseline_map.get(
                appointment["shard_id"], {}
            )
            appointment["appointment_version_id"] = appointment_version_id(
                fingerprint, appointment, appointment["baseline_version_ids"]
            )
        current = shard_result.get("current_primary")
        if current:
            current["baseline_version_ids"] = baseline_map.get(
                current["shard_id"], {}
            )
            current["appointment_version_id"] = appointment_version_id(
                fingerprint, current, current["baseline_version_ids"]
            )
            for denied in shard_result.get("denied_candidates", []):
                denied["term_delta_to_current"] = (
                    current["term"] - (denied.get("term") or 0)
                )

    end_tick = max(
        [timeline.last_event_index]
        + [record["event_index"] for record in records]
        + [request["at_event"] or 0 for request in requests]
        + [0]
    )
    reads = execute_reads(
        requests,
        manifest,
        visibility,
        primaries,
        shard_specs,
        timeline,
        end_tick,
    )

    sequences = _write_sequence(valid_records)
    key_candidates = []
    for obj in visibility:
        key = (obj["segment_id"], obj["epoch_id"], obj["object_key"])
        key_candidates.append(
            {
                **obj,
                "write_sequence": sequences.get(key, []),
            }
        )

    appointment_records = []
    denied_records = []
    for shard_id, shard_result in sorted(primaries["shards"].items()):
        appointment_records.extend(shard_result["appointments"])
        denied_records.extend(
            {**item, "shard_id": shard_id}
            for item in shard_result["denied_candidates"]
        )

    watermarks = _repair_watermarks(repairs["items"])
    expected_state = build_state(fingerprint, appointment_records, watermarks)
    state_report = validate_persisted_state(
        state_path,
        fingerprint,
        appointment_records,
        watermarks,
    )
    write_state_atomically(state_path, expected_state)
    state_report["written_state_version_id"] = expected_state["state_version_id"]
    state_report["state_after_run"] = "RECOMPUTED_VALIDATED_STATE"

    invalid_record_output = (
        [_invalid_record_output(record) for record in invalid_records]
        + _manifest_invalid_outputs(manifest)
    )
    core_result = {
        "schema_version": 1,
        "input_fingerprint": fingerprint,
        "shard_specs": shard_specs,
        "primary_arbitration": primaries,
        "key_candidates": key_candidates,
        "visibility": visibility,
        "write_confirmations": write_confirmations,
        "rejected_writes": rejected_writes,
        "repairs": repairs,
        "reads": reads,
        "invalid_records": invalid_record_output,
        "persisted_state": {
            "state_version_id": expected_state["state_version_id"],
            "appointment_version_ids": sorted(
                item["appointment_version_id"] for item in appointment_records
            ),
            "repair_watermark_count": len(watermarks),
        },
    }
    deterministic_core = core_result
    core_fingerprint = (
        "result-" + sha256_text(canonical_json(deterministic_core))[:32]
    )
    report = {
        **core_result,
        "result_fingerprint": core_fingerprint,
        "run_summary": {
            "object_count": len(visibility),
            "candidate_count": len(candidates),
            "invalid_record_count": len(invalid_record_output),
            "rejected_write_count": len(rejected_writes),
            "conflict_count": len(repairs["conflicts"]),
            "repair_retry_count": len(repairs["retry_replica_ids"]),
            "read_request_count": len(reads),
            "degraded_read_count": sum(1 for read in reads if read["degraded"]),
        },
    }

    if truth_path is not None:
        truth = load_json(truth_path)
        truth_check = compare_with_truth(report, truth)
        report["truth_check"] = truth_check
        _write_json(output_dir / "truth_check.json", truth_check)

    _write_json(output_dir / "key_candidates.json", key_candidates)
    _write_json(output_dir / "primary_appointments.json", {
        "appointments": appointment_records,
        "denied_candidates": denied_records,
        "current_primaries": {
            shard_id: item.get("current_primary")
            for shard_id, item in sorted(primaries["shards"].items())
        },
    })
    _write_json(output_dir / "visibility.json", visibility)
    _write_json(output_dir / "write_confirmations.json", {
        "confirmations": write_confirmations,
        "rejected_writes": rejected_writes,
    })
    _write_json(output_dir / "repairs.json", repairs)
    _write_json(output_dir / "reads.json", reads)
    _write_json(output_dir / "invalid_records.json", report["invalid_records"])
    _write_json(output_dir / "state_recovery.json", state_report)
    _write_json(output_dir / "arbitration_result.json", report)
    _write_json(output_dir / "run_summary.json", report["run_summary"])
    return report


def compare_with_truth(report: dict[str, Any], truth: dict[str, Any]) -> dict[str, Any]:
    failures: list[dict[str, Any]] = []

    expected_shards = truth.get("current_primaries", {})
    actual_shards = {
        shard_id: (item.get("current_primary") or {})
        for shard_id, item in report["primary_arbitration"]["shards"].items()
    }
    for shard_id, expected in expected_shards.items():
        actual = actual_shards.get(shard_id)
        if actual is None:
            failures.append({"check": "primary", "shard_id": shard_id, "error": "missing"})
            continue
        for field in ("term", "primary_id", "commit_seq"):
            if expected.get(field) != actual.get(field):
                failures.append(
                    {
                        "check": "primary",
                        "shard_id": shard_id,
                        "field": field,
                        "expected": expected.get(field),
                        "actual": actual.get(field),
                    }
                )

    actual_visibility = {
        f"{item['segment_id']}|{item['epoch_id']}|{item['object_key']}": item
        for item in report["visibility"]
    }
    for key, expected in truth.get("visible_versions", {}).items():
        actual = actual_visibility.get(key)
        if actual is None:
            failures.append({"check": "visibility", "key": key, "error": "missing"})
            continue
        if expected.get("status") != actual.get("status"):
            failures.append(
                {
                    "check": "visibility",
                    "key": key,
                    "field": "status",
                    "expected": expected.get("status"),
                    "actual": actual.get("status"),
                }
            )
        visible = actual.get("visible_version") or {}
        tombstone = actual.get("effective_tombstone") or {}
        for field in ("content_digest", "commit_seq", "term"):
            expected_value = expected.get(field)
            actual_value = visible.get(field, tombstone.get(field))
            if expected_value is not None and expected_value != actual_value:
                failures.append(
                    {
                        "check": "visibility",
                        "key": key,
                        "field": field,
                        "expected": expected_value,
                        "actual": actual_value,
                    }
                )
        if expected.get("tombstone") is not None:
            if bool(expected.get("tombstone")) != bool(actual.get("tombstone_effective")):
                failures.append(
                    {
                        "check": "visibility",
                        "key": key,
                        "field": "tombstone",
                        "expected": expected.get("tombstone"),
                        "actual": actual.get("tombstone_effective"),
                    }
                )

    actual_rejected = {
        (
            item["segment_id"],
            item["epoch_id"],
            item["object_key"],
            item["term"],
            item["commit_seq"],
        )
        for item in report["rejected_writes"]
    }
    for expected in truth.get("rejected_writes", []):
        identity = (
            expected["segment_id"],
            expected["epoch_id"],
            expected["object_key"],
            expected["term"],
            expected["commit_seq"],
        )
        if identity not in actual_rejected:
            failures.append(
                {
                    "check": "rejected_write",
                    "identity": list(identity),
                    "error": "not rejected",
                }
            )

    actual_reads = {item["request_id"]: item for item in report["reads"]}
    for expected in truth.get("reads", []):
        actual = actual_reads.get(expected["request_id"])
        if actual is None:
            failures.append(
                {
                    "check": "read",
                    "request_id": expected["request_id"],
                    "error": "missing",
                }
            )
            continue
        if expected.get("status") is not None and expected["status"] != actual["status"]:
            failures.append(
                {
                    "check": "read",
                    "request_id": expected["request_id"],
                    "field": "status",
                    "expected": expected["status"],
                    "actual": actual["status"],
                }
            )
        if expected.get("deleted") is not None and expected["deleted"] != actual["deleted"]:
            failures.append(
                {
                    "check": "read",
                    "request_id": expected["request_id"],
                    "field": "deleted",
                    "expected": expected["deleted"],
                    "actual": actual["deleted"],
                }
            )
        expected_objects = expected.get("objects", {})
        actual_objects = {item["object_key"]: item for item in actual["objects"]}
        for object_key, object_expected in expected_objects.items():
            object_actual = actual_objects.get(object_key)
            if object_actual is None:
                failures.append(
                    {
                        "check": "read_object",
                        "request_id": expected["request_id"],
                        "object_key": object_key,
                        "error": "missing",
                    }
                )
                continue
            for field in ("status", "deleted"):
                if (
                    object_expected.get(field) is not None
                    and object_expected[field] != object_actual.get(field)
                ):
                    failures.append(
                        {
                            "check": "read_object",
                            "request_id": expected["request_id"],
                            "object_key": object_key,
                            "field": field,
                            "expected": object_expected[field],
                            "actual": object_actual.get(field),
                        }
                    )

    actual_repairs = {
        (
            item["shard_id"],
            item["replica_id"],
            item["object_key"],
        ): item
        for item in report["repairs"]["items"]
    }
    for expected in truth.get("repairs", []):
        identity = (
            expected["shard_id"],
            expected["replica_id"],
            expected["object_key"],
        )
        actual = actual_repairs.get(identity)
        if actual is None:
            failures.append(
                {
                    "check": "repair",
                    "identity": list(identity),
                    "error": "missing",
                }
            )
            continue
        for field in ("status", "retry_required", "after_content_digest"):
            if (
                expected.get(field) is not None
                and expected[field] != actual.get(field)
            ):
                failures.append(
                    {
                        "check": "repair",
                        "identity": list(identity),
                        "field": field,
                        "expected": expected[field],
                        "actual": actual.get(field),
                    }
                )
    for expected in truth.get("retry_replica_ids", []):
        if expected not in report["repairs"]["retry_replica_ids"]:
            failures.append(
                {
                    "check": "retry_replica",
                    "replica_id": expected,
                    "error": "not present",
                }
            )
    for expected_key in truth.get("conflict_keys", []):
        if expected_key not in {
            f"{item['segment_id']}|{item['epoch_id']}|{item['object_key']}"
            for item in report["repairs"]["conflicts"]
        }:
            failures.append(
                {"check": "conflict", "key": expected_key, "error": "not present"}
            )
    for expected in truth.get("invalid_records", []):
        matches = [
            item
            for item in report["invalid_records"]
            if item.get("replica_id") == expected.get("replica_id")
            and item.get("object_key") == expected.get("object_key")
            and (
                expected.get("record_type") is None
                or item.get("record_type") == expected.get("record_type")
            )
            and any(
                error.get("reason") == expected.get("reason")
                for error in item.get("errors", [])
            )
        ]
        if not matches:
            failures.append(
                {
                    "check": "invalid_record",
                    "expected": expected,
                    "error": "not present",
                }
            )

    return {
        "passed": not failures,
        "failure_count": len(failures),
        "failures": failures,
        "checked_current_primaries": len(expected_shards),
        "checked_visible_versions": len(truth.get("visible_versions", {})),
        "checked_rejected_writes": len(truth.get("rejected_writes", [])),
        "checked_reads": len(truth.get("reads", [])),
        "checked_repairs": len(truth.get("repairs", [])),
        "checked_conflicts": len(truth.get("conflict_keys", [])),
        "checked_invalid_records": len(truth.get("invalid_records", [])),
    }
