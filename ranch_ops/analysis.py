"""Offline event-chain analysis, attribution, impact, and ranking."""

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from .config import (
    BANDWIDTH_DEGRADED_MBPS,
    CONSECUTIVE_FAILURE_THRESHOLD,
    DATA_FAULT,
    DEVICE_FAULT,
    EVENT_WINDOW_TICKS,
    FAULT_LABELS,
    HEARTBEAT_MISSING_THRESHOLD_TICKS,
    LATENCY_DEGRADED_MS,
    LINK_DEGRADED,
    LINK_DOWN,
    LINK_NORMAL,
    LINK_UNKNOWN,
    LOSS_DEGRADED_PCT,
    LOSS_DOWN_PCT,
    NETWORK_FAULT,
    NO_FAULT,
    STATE_WINDOW_BUCKETS,
    TICK_MINUTES,
)
from .topology import validate_topology
from .util import clamp, json_array, nearest_rank, rounded, stable_json
from .validation import IssueCollector, read_jsonl


FILES = {
    "identity_records": "identity_records.jsonl",
    "feeding_events": "feeding_events.jsonl",
    "probe_samples": "probe_samples.jsonl",
    "device_heartbeats": "device_heartbeats.jsonl",
}

EVENT_REQUIRED = (
    "event_id",
    "individual_id",
    "barn_id",
    "feed_batch_id",
    "planned_at",
    "started_at",
    "ended_at",
    "reader_device_id",
    "feeder_device_id",
    "link_id",
)

IDENTITY_REQUIRED = (
    "record_id",
    "individual_id",
    "barn_id",
    "recognized_at",
    "feed_batch_id",
    "confidence",
)


def _number(value: Any) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    return None


def _integer(value: Any) -> int | None:
    number = _number(value)
    if number is None:
        return None
    if int(number) != number:
        return None
    return int(number)


def _missing(row: dict[str, Any], fields: Iterable[str]) -> list[str]:
    return [
        field for field in fields if field not in row or row[field] is None or row[field] == ""
    ]


def _append_code(row: dict[str, Any], code: str) -> None:
    values = set(row.get("_issue_codes", []))
    values.add(code)
    row["_issue_codes"] = sorted(values)


def _load_input(
    samples_dir: Path,
    name: str,
    collector: IssueCollector,
) -> list[dict[str, Any]]:
    path = samples_dir / FILES[name]
    if not path.exists():
        collector.add(
            "E_INPUT_MISSING",
            f"required input file {path.name!r} does not exist",
            source_file=path.name,
            source_locator="$",
            entity_type=name,
            handled=False,
        )
        return []
    return read_jsonl(path, collector, expected_kind=name).rows


def _normalize_identities(
    raw_rows: list[dict[str, Any]],
    topology: dict[str, Any],
    collector: IssueCollector,
) -> list[dict[str, Any]]:
    source = FILES["identity_records"]
    seen: set[str] = set()
    last_recognized_by_individual: dict[str, int] = {}
    normalized: list[dict[str, Any]] = []
    for wrapped in raw_rows:
        line = wrapped["__line__"]
        row = dict(wrapped["__value__"])
        locator = f"line:{line}"
        row["_source_file"] = source
        row["_source_line"] = line
        row["_source_locator"] = locator
        row["_issue_codes"] = []
        row["_processable"] = True

        missing = _missing(row, IDENTITY_REQUIRED)
        if missing:
            row["_processable"] = False
            _append_code(row, "E_REQUIRED_FIELD")
            collector.add(
                "E_REQUIRED_FIELD",
                f"identity record missing required fields: {', '.join(missing)}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=str(row.get("record_id", "")) or f"line-{line}",
                entity_type="identity_record",
                field=",".join(missing),
            )
        if "reader_device_id" not in row or row.get("reader_device_id") in (None, ""):
            _append_code(row, "E_REQUIRED_FIELD")
            collector.add(
                "E_REQUIRED_FIELD",
                "identity record is missing reader_device_id",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=str(row.get("record_id", "")) or f"line-{line}",
                entity_type="identity_record",
                field="reader_device_id",
            )

        record_id = str(row.get("record_id", ""))
        if record_id and record_id in seen:
            row["_processable"] = False
            _append_code(row, "E_DUPLICATE_ID")
            collector.add(
                "E_DUPLICATE_ID",
                f"duplicate identity record_id {record_id!r}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=record_id,
                entity_type="identity_record",
                field="record_id",
            )
        elif record_id:
            seen.add(record_id)

        recognized = _number(row.get("recognized_at"))
        confidence = _number(row.get("confidence"))
        if recognized is None and "recognized_at" not in missing:
            row["_processable"] = False
            _append_code(row, "E_BAD_TYPE")
            collector.add(
                "E_BAD_TYPE",
                "recognized_at must be numeric logical time",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=record_id or f"line-{line}",
                entity_type="identity_record",
                field="recognized_at",
            )
        if confidence is None and "confidence" not in missing:
            _append_code(row, "E_BAD_TYPE")
            collector.add(
                "E_BAD_TYPE",
                "confidence must be numeric",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=record_id or f"line-{line}",
                entity_type="identity_record",
                field="confidence",
            )
        elif isinstance(confidence, (int, float)) and confidence < 0.75:
            _append_code(row, "E_LOW_CONFIDENCE")
            collector.add(
                "E_LOW_CONFIDENCE",
                f"identity confidence {confidence:.3f} is below 0.750",
                source_file=source,
                source_locator=locator,
                source_line=line,
                severity="warning",
                record_id=record_id or f"line-{line}",
                entity_type="identity_record",
                field="confidence",
            )

        individual_id = row.get("individual_id")
        topology_individual = topology["individuals"].get(individual_id)
        if individual_id and topology_individual is None:
            _append_code(row, "E_DANGLING_REF")
            collector.add(
                "E_DANGLING_REF",
                f"identity individual {individual_id!r} is missing from normalized topology",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=record_id or f"line-{line}",
                entity_type="identity_record",
                field="individual_id",
                related_record=str(individual_id),
            )
        elif topology_individual is not None:
            if row.get("barn_id") != topology_individual.get("barn_id"):
                _append_code(row, "E_BARN_CONFLICT")
                collector.add(
                    "E_BARN_CONFLICT",
                    f"identity barn {row.get('barn_id')!r} conflicts with topology "
                    f"individual barn {topology_individual.get('barn_id')!r}",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=record_id or f"line-{line}",
                    entity_type="identity_record",
                    field="barn_id",
                    related_record=str(individual_id),
                )
            reader = row.get("reader_device_id")
            if reader and reader != topology_individual.get("reader_device_id"):
                _append_code(row, "E_READER_CONFLICT")
                collector.add(
                    "E_READER_CONFLICT",
                    f"identity reader {reader!r} conflicts with registered reader "
                    f"{topology_individual.get('reader_device_id')!r}",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=record_id or f"line-{line}",
                    entity_type="identity_record",
                    field="reader_device_id",
                    related_record=str(individual_id),
                )

        if individual_id and recognized is not None:
            previous = last_recognized_by_individual.get(str(individual_id))
            if previous is not None and int(recognized) < previous:
                _append_code(row, "E_TIME_ORDER")
                collector.add(
                    "E_TIME_ORDER",
                    f"identity recognized_at {recognized} precedes a later record "
                    f"at tick {previous} in file order for individual "
                    f"{individual_id!r}",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=record_id or f"line-{line}",
                    entity_type="identity_record",
                    field="recognized_at",
                    related_record=str(individual_id),
                )
            else:
                last_recognized_by_individual[str(individual_id)] = int(recognized)

        row["recognized_at"] = recognized
        row["confidence"] = confidence
        normalized.append(row)
    return normalized


def _normalize_events(
    raw_rows: list[dict[str, Any]],
    topology: dict[str, Any],
    collector: IssueCollector,
) -> list[dict[str, Any]]:
    source = FILES["feeding_events"]
    seen_ids: set[str] = set()
    last_start_by_individual: dict[str, int] = {}
    normalized: list[dict[str, Any]] = []

    for wrapped in raw_rows:
        line = wrapped["__line__"]
        row = dict(wrapped["__value__"])
        locator = f"line:{line}"
        row["_source_file"] = source
        row["_source_line"] = line
        row["_source_locator"] = locator
        row["_issue_codes"] = []
        row["_processable"] = True
        row["_processing_status"] = "accepted"

        missing = _missing(row, EVENT_REQUIRED)
        if missing:
            row["_processable"] = False
            row["_processing_status"] = "rejected"
            _append_code(row, "E_REQUIRED_FIELD")
            collector.add(
                "E_REQUIRED_FIELD",
                f"feeding event missing required fields: {', '.join(missing)}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=str(row.get("event_id", "")) or f"line-{line}",
                entity_type="feeding_event",
                field=",".join(missing),
            )

        source_event_id = str(row.get("event_id", ""))
        event_id = source_event_id or f"ROW-{line:05d}"
        internal_event_id = event_id
        if event_id in seen_ids:
            row["_processable"] = False
            row["_processing_status"] = "rejected"
            _append_code(row, "E_DUPLICATE_ID")
            collector.add(
                "E_DUPLICATE_ID",
                f"duplicate feeding event_id {event_id!r}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=event_id,
                entity_type="feeding_event",
                field="event_id",
            )
            internal_event_id = f"ROW-DUP-{line:05d}"
        else:
            seen_ids.add(event_id)

        numeric_fields = ("planned_at", "started_at", "ended_at")
        parsed: dict[str, int | None] = {}
        for field in numeric_fields:
            value = _integer(row.get(field))
            parsed[field] = value
            if field not in missing and value is None:
                row["_processable"] = False
                row["_processing_status"] = "rejected"
                _append_code(row, "E_BAD_TYPE")
                collector.add(
                    "E_BAD_TYPE",
                    f"{field} must be an integer logical tick",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=event_id,
                    entity_type="feeding_event",
                    field=field,
                )
        row["planned_at"] = parsed["planned_at"]
        row["started_at"] = parsed["started_at"]
        row["ended_at"] = parsed["ended_at"]

        if (
            parsed["started_at"] is not None
            and parsed["ended_at"] is not None
            and parsed["ended_at"] < parsed["started_at"]
        ):
            _append_code(row, "E_TIME_ORDER")
            collector.add(
                "E_TIME_ORDER",
                "feeding event ended_at precedes started_at",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=event_id,
                entity_type="feeding_event",
                field="ended_at",
            )

        individual_id = row.get("individual_id")
        topology_individual = topology["individuals"].get(individual_id)
        if individual_id and topology_individual is None:
            _append_code(row, "E_DANGLING_REF")
            row["_processing_status"] = "partial"
            collector.add(
                "E_DANGLING_REF",
                f"feeding individual {individual_id!r} is missing from normalized topology",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=event_id,
                entity_type="feeding_event",
                field="individual_id",
                related_record=str(individual_id),
            )
        elif topology_individual is not None:
            if (
                row.get("barn_id") is not None
                and row.get("barn_id") != topology_individual.get("barn_id")
            ):
                _append_code(row, "E_BARN_CONFLICT")
                if row["_processable"]:
                    row["_processing_status"] = "partial"
                collector.add(
                    "E_BARN_CONFLICT",
                    f"feeding barn {row.get('barn_id')!r} conflicts with topology "
                    f"individual barn {topology_individual.get('barn_id')!r}",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=event_id,
                    entity_type="feeding_event",
                    field="barn_id",
                    related_record=str(individual_id),
                )
            if row.get("link_id") != topology_individual.get("link_id"):
                _append_code(row, "E_TOPOLOGY_CONFLICT")
                collector.add(
                    "E_TOPOLOGY_CONFLICT",
                    f"feeding link {row.get('link_id')!r} conflicts with registered "
                    f"link {topology_individual.get('link_id')!r}",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=event_id,
                    entity_type="feeding_event",
                    field="link_id",
                    related_record=str(individual_id),
                )
            feeder = row.get("feeder_device_id")
            if feeder and feeder != topology_individual.get("feeder_device_id"):
                _append_code(row, "E_TOPOLOGY_CONFLICT")
                collector.add(
                    "E_TOPOLOGY_CONFLICT",
                    f"feeding feeder {feeder!r} conflicts with registered feeder "
                    f"{topology_individual.get('feeder_device_id')!r}",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=event_id,
                    entity_type="feeding_event",
                    field="feeder_device_id",
                    related_record=str(individual_id),
                )

        started_at = parsed["started_at"]
        if individual_id and started_at is not None:
            previous = last_start_by_individual.get(str(individual_id))
            if previous is not None and started_at < previous:
                _append_code(row, "E_TIME_ORDER")
                collector.add(
                    "E_TIME_ORDER",
                    f"feeding event starts at tick {started_at} after a later event "
                    f"at tick {previous} for individual {individual_id!r}",
                    source_file=source,
                    source_locator=locator,
                    source_line=line,
                    record_id=event_id,
                    entity_type="feeding_event",
                    field="started_at",
                    related_record=str(individual_id),
                )
            else:
                last_start_by_individual[str(individual_id)] = started_at

        row["event_id"] = internal_event_id
        row["source_event_id"] = source_event_id
        normalized.append(row)
    return normalized


def _normalize_probes(
    raw_rows: list[dict[str, Any]],
    topology: dict[str, Any],
    collector: IssueCollector,
) -> list[dict[str, Any]]:
    source = FILES["probe_samples"]
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for wrapped in raw_rows:
        line = wrapped["__line__"]
        row = dict(wrapped["__value__"])
        locator = f"line:{line}"
        row["_source_file"] = source
        row["_source_line"] = line
        row["_source_locator"] = locator
        row["_issue_codes"] = []
        row["_valid"] = True

        missing = _missing(row, ("sample_id", "link_id", "logical_time", "success"))
        if missing:
            row["_valid"] = False
            _append_code(row, "E_REQUIRED_FIELD")
            collector.add(
                "E_REQUIRED_FIELD",
                f"probe sample missing required fields: {', '.join(missing)}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=str(row.get("sample_id", "")) or f"line-{line}",
                entity_type="probe_sample",
                field=",".join(missing),
            )

        sample_id = str(row.get("sample_id", ""))
        if sample_id and sample_id in seen:
            row["_valid"] = False
            _append_code(row, "E_DUPLICATE_ID")
            collector.add(
                "E_DUPLICATE_ID",
                f"duplicate probe sample_id {sample_id!r}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=sample_id,
                entity_type="probe_sample",
                field="sample_id",
            )
        elif sample_id:
            seen.add(sample_id)

        logical_time = _integer(row.get("logical_time"))
        success = _integer(row.get("success"))
        rtt = _number(row.get("rtt_ms"))
        loss_pct = _number(row.get("packet_loss_pct"))
        bandwidth = _number(row.get("bandwidth_mbps"))
        if logical_time is None and "logical_time" not in missing:
            row["_valid"] = False
            _append_code(row, "E_BAD_TYPE")
            collector.add(
                "E_BAD_TYPE",
                "probe logical_time must be an integer logical tick",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=sample_id or f"line-{line}",
                entity_type="probe_sample",
                field="logical_time",
            )
        if success not in (0, 1) and "success" not in missing:
            row["_valid"] = False
            _append_code(row, "E_BAD_TYPE")
            collector.add(
                "E_BAD_TYPE",
                "probe success must be 0 or 1",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=sample_id or f"line-{line}",
                entity_type="probe_sample",
                field="success",
            )
        if success == 1 and (rtt is None or bandwidth is None):
            row["_valid"] = False
            _append_code(row, "E_REQUIRED_FIELD")
            collector.add(
                "E_REQUIRED_FIELD",
                "successful probe sample requires rtt_ms and bandwidth_mbps",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=sample_id or f"line-{line}",
                entity_type="probe_sample",
                field="rtt_ms/bandwidth_mbps",
            )
        link_id = row.get("link_id")
        if link_id and link_id not in topology["links"]:
            row["_valid"] = False
            _append_code(row, "E_DANGLING_REF")
            collector.add(
                "E_DANGLING_REF",
                f"probe link {link_id!r} is missing from normalized topology",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=sample_id or f"line-{line}",
                entity_type="probe_sample",
                field="link_id",
                related_record=str(link_id),
            )

        row["sample_id"] = sample_id
        row["logical_time"] = logical_time
        row["success"] = success
        row["rtt_ms"] = rtt
        row["packet_loss_pct"] = loss_pct
        row["bandwidth_mbps"] = bandwidth
        normalized.append(row)
    return normalized


def _normalize_heartbeats(
    raw_rows: list[dict[str, Any]],
    topology: dict[str, Any],
    collector: IssueCollector,
) -> list[dict[str, Any]]:
    source = FILES["device_heartbeats"]
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for wrapped in raw_rows:
        line = wrapped["__line__"]
        row = dict(wrapped["__value__"])
        locator = f"line:{line}"
        row["_source_file"] = source
        row["_source_line"] = line
        row["_source_locator"] = locator
        row["_issue_codes"] = []
        row["_valid"] = True

        missing = _missing(
            row, ("heartbeat_id", "device_id", "logical_time", "status")
        )
        if missing:
            row["_valid"] = False
            _append_code(row, "E_REQUIRED_FIELD")
            collector.add(
                "E_REQUIRED_FIELD",
                f"heartbeat missing required fields: {', '.join(missing)}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=str(row.get("heartbeat_id", "")) or f"line-{line}",
                entity_type="device_heartbeat",
                field=",".join(missing),
            )
        heartbeat_id = str(row.get("heartbeat_id", ""))
        if heartbeat_id and heartbeat_id in seen:
            row["_valid"] = False
            _append_code(row, "E_DUPLICATE_ID")
            collector.add(
                "E_DUPLICATE_ID",
                f"duplicate heartbeat_id {heartbeat_id!r}",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=heartbeat_id,
                entity_type="device_heartbeat",
                field="heartbeat_id",
            )
        elif heartbeat_id:
            seen.add(heartbeat_id)
        logical_time = _integer(row.get("logical_time"))
        if logical_time is None and "logical_time" not in missing:
            row["_valid"] = False
            _append_code(row, "E_BAD_TYPE")
            collector.add(
                "E_BAD_TYPE",
                "heartbeat logical_time must be an integer logical tick",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=heartbeat_id or f"line-{line}",
                entity_type="device_heartbeat",
                field="logical_time",
            )
        device_id = row.get("device_id")
        if device_id and device_id not in topology["devices"]:
            row["_valid"] = False
            _append_code(row, "E_DANGLING_REF")
            collector.add(
                "E_DANGLING_REF",
                f"heartbeat device {device_id!r} is missing from normalized topology",
                source_file=source,
                source_locator=locator,
                source_line=line,
                record_id=heartbeat_id or f"line-{line}",
                entity_type="device_heartbeat",
                field="device_id",
                related_record=str(device_id),
            )
        row["heartbeat_id"] = heartbeat_id
        row["device_id"] = device_id
        row["logical_time"] = logical_time
        normalized.append(row)
    return normalized


def _build_identity_index(
    identities: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    index: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for identity in identities:
        if identity.get("_processable") and identity.get("individual_id"):
            index[str(identity["individual_id"])].append(identity)
    for rows in index.values():
        rows.sort(key=lambda row: (row.get("recognized_at") or 0, row.get("record_id", "")))
    return index


def _select_identity(
    identities: list[dict[str, Any]],
    started_at: int | None,
) -> dict[str, Any] | None:
    if not identities or started_at is None:
        return None
    return min(
        identities,
        key=lambda row: (
            abs(int(row["recognized_at"]) - started_at),
            0 if int(row["recognized_at"]) <= started_at else 1,
            str(row.get("record_id", "")),
        ),
    )


def _build_event_chains(
    events: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for event in events:
        if not event["_processable"]:
            continue
        grouped[(event["individual_id"], event["barn_id"])].append(event)

    chains: list[dict[str, Any]] = []
    members: list[dict[str, Any]] = []
    for (individual_id, barn_id), events_for_chain in sorted(grouped.items()):
        ordered = sorted(
            events_for_chain,
            key=lambda row: (int(row["started_at"]), str(row["event_id"])),
        )
        chain_id = f"{individual_id}@{barn_id}"
        chains.append(
            {
                "chain_id": chain_id,
                "individual_id": individual_id,
                "barn_id": barn_id,
                "event_count": len(ordered),
                "first_tick": int(ordered[0]["started_at"]),
                "last_tick": int(ordered[-1]["started_at"]),
                "event_ids_json": json_array(row["event_id"] for row in ordered),
            }
        )
        for ordinal, event in enumerate(ordered, start=1):
            members.append(
                {
                    "chain_id": chain_id,
                    "event_id": event["event_id"],
                    "ordinal": ordinal,
                    "started_at": int(event["started_at"]),
                }
            )
    return chains, members


def _probe_buckets(
    probes: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for probe in probes:
        if not probe["_valid"]:
            continue
        grouped[(str(probe["link_id"]), int(probe["logical_time"]))].append(probe)

    by_link: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for (link_id, logical_time), rows in sorted(grouped.items()):
        ordered = sorted(rows, key=lambda row: str(row["sample_id"]))
        successes = [row for row in ordered if row["success"] == 1]
        failures = [row for row in ordered if row["success"] != 1]
        by_link[link_id].append(
            {
                "logical_time": logical_time,
                "samples": ordered,
                "sample_ids": [str(row["sample_id"]) for row in ordered],
                "sample_count": len(ordered),
                "success_count": len(successes),
                "failure_count": len(failures),
                "loss_pct": rounded(len(failures) / len(ordered) * 100.0),
                "latency_p95_ms": nearest_rank(
                    (row["rtt_ms"] for row in successes), 95
                ),
                "bandwidth_p05_mbps": nearest_rank(
                    (row["bandwidth_mbps"] for row in successes), 5
                ),
            }
        )
    return by_link


def _trigger_sample(
    window: list[dict[str, Any]],
    reason: str,
) -> tuple[str, list[str]]:
    current = window[-1]
    if "consecutive" in reason:
        rows = list(current["samples"])
    elif "latency" in reason:
        rows = sorted(
            (
                row
                for bucket in window
                for row in bucket["samples"]
                if row["success"] == 1 and row["rtt_ms"] is not None
            ),
            key=lambda row: (-float(row["rtt_ms"]), str(row["sample_id"])),
        )
    elif "loss" in reason:
        failed = [
            row
            for bucket in window
            for row in bucket["samples"]
            if row["success"] != 1
        ]
        rows = failed or list(current["samples"])
    elif "bandwidth" in reason:
        rows = sorted(
            (
                row
                for bucket in window
                for row in bucket["samples"]
                if row["success"] == 1 and row["bandwidth_mbps"] is not None
            ),
            key=lambda row: (float(row["bandwidth_mbps"]), str(row["sample_id"])),
        )
    else:
        rows = list(current["samples"])
    sample_ids = sorted(str(row["sample_id"]) for row in rows)
    return sample_ids[0] if sample_ids else "", sample_ids


def _compute_link_states(
    buckets_by_link: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    states: list[dict[str, Any]] = []
    transitions: list[dict[str, Any]] = []
    transition_number = 0

    for link_id in sorted(buckets_by_link):
        buckets = buckets_by_link[link_id]
        previous_state = LINK_UNKNOWN
        consecutive_failures = 0
        for index, current in enumerate(buckets):
            window = buckets[max(0, index - STATE_WINDOW_BUCKETS + 1) : index + 1]
            samples = [row for bucket in window for row in bucket["samples"]]
            failed = [row for row in samples if row["success"] != 1]
            successful = [row for row in samples if row["success"] == 1]
            loss_pct = rounded(len(failed) / len(samples) * 100.0) if samples else None
            latency_p95 = nearest_rank((row["rtt_ms"] for row in successful), 95)
            bandwidth_p05 = nearest_rank(
                (row["bandwidth_mbps"] for row in successful), 5
            )

            consecutive_failures = 0
            for bucket in reversed(window):
                if bucket["failure_count"] == bucket["sample_count"]:
                    consecutive_failures += 1
                else:
                    break

            reason = "healthy"
            if consecutive_failures >= CONSECUTIVE_FAILURE_THRESHOLD:
                state = LINK_DOWN
                reason = "consecutive_failure_threshold"
            elif (
                loss_pct is not None
                and loss_pct >= LOSS_DOWN_PCT
                and latency_p95 is not None
                and latency_p95 >= 450.0
            ):
                state = LINK_DOWN
                reason = "loss_and_latency_down_threshold"
            elif (
                (loss_pct is not None and loss_pct >= LOSS_DEGRADED_PCT)
                or (latency_p95 is not None and latency_p95 >= LATENCY_DEGRADED_MS)
                or (
                    bandwidth_p05 is not None
                    and bandwidth_p05 <= BANDWIDTH_DEGRADED_MBPS
                )
            ):
                state = LINK_DEGRADED
                if latency_p95 is not None and latency_p95 >= LATENCY_DEGRADED_MS:
                    reason = "latency_quantile_threshold"
                elif loss_pct is not None and loss_pct >= LOSS_DEGRADED_PCT:
                    reason = "loss_threshold"
                else:
                    reason = "bandwidth_threshold"
            else:
                state = LINK_NORMAL
                reason = "healthy"

            trigger_id, trigger_ids = _trigger_sample(window, reason)
            state_row = {
                "link_id": link_id,
                "logical_time": int(current["logical_time"]),
                "window_start": int(window[0]["logical_time"]),
                "window_end": int(current["logical_time"]),
                "sample_count": len(samples),
                "bucket_sample_count": current["sample_count"],
                "successful_samples": len(successful),
                "failed_samples": len(failed),
                "sample_ids_json": json_array(
                    str(row["sample_id"]) for row in sorted(samples, key=lambda row: str(row["sample_id"]))
                ),
                "current_sample_ids_json": json_array(current["sample_ids"]),
                "loss_pct": loss_pct,
                "latency_p95_ms": latency_p95,
                "bandwidth_p05_mbps": bandwidth_p05,
                "consecutive_failures": consecutive_failures,
                "state": state,
                "trigger_sample_id": trigger_id,
                "trigger_samples_json": json_array(trigger_ids),
                "trigger_reason": reason,
            }
            states.append(state_row)
            if state != previous_state:
                transition_number += 1
                transitions.append(
                    {
                        "transition_id": f"TRN-{transition_number:05d}",
                        "link_id": link_id,
                        "logical_time": int(current["logical_time"]),
                        "from_state": previous_state,
                        "to_state": state,
                        "trigger_sample_id": trigger_id,
                        "trigger_samples_json": json_array(trigger_ids),
                        "reason": reason,
                        "window_start": int(window[0]["logical_time"]),
                        "window_end": int(current["logical_time"]),
                        "sample_count": len(samples),
                        "loss_pct": loss_pct,
                        "latency_p95_ms": latency_p95,
                        "bandwidth_p05_mbps": bandwidth_p05,
                        "consecutive_failures": consecutive_failures,
                    }
                )
            previous_state = state
    return states, transitions


def _state_at_event(
    states_for_link: list[dict[str, Any]],
    started_at: int | None,
) -> dict[str, Any] | None:
    if not states_for_link or started_at is None:
        return None
    eligible = [
        state for state in states_for_link if int(state["logical_time"]) <= started_at
    ]
    if eligible:
        return eligible[-1]
    return states_for_link[0]


def _heartbeat_index(
    heartbeats: list[dict[str, Any]],
) -> dict[str, list[int]]:
    result: dict[str, list[int]] = defaultdict(list)
    for heartbeat in heartbeats:
        if not heartbeat["_valid"]:
            continue
        if str(heartbeat.get("status", "")).lower() != "online":
            continue
        if heartbeat.get("logical_time") is None:
            continue
        result[str(heartbeat["device_id"])].append(int(heartbeat["logical_time"]))
    for values in result.values():
        values.sort()
    return result


def _heartbeat_gap(
    heartbeat_times: dict[str, list[int]],
    device_id: str | None,
    event_tick: int | None,
) -> int | None:
    if not device_id or event_tick is None:
        return None
    times = heartbeat_times.get(device_id, [])
    eligible = [value for value in times if value <= event_tick]
    if not eligible:
        return None
    return event_tick - eligible[-1]


def _event_measurement(
    event: dict[str, Any],
    identity: dict[str, Any] | None,
    buckets_by_link: dict[str, list[dict[str, Any]]],
    states_by_link: dict[str, list[dict[str, Any]]],
    topology: dict[str, Any],
) -> dict[str, Any]:
    started_at = event.get("started_at")
    link_id = event.get("link_id")
    if not event["_processable"] or started_at is None:
        return {
            "event_id": event["event_id"],
            "measurement_status": "event_rejected",
            "window_start": None,
            "window_end": None,
            "sample_count": 0,
            "successful_samples": 0,
            "failed_samples": 0,
            "sample_ids_json": "[]",
            "loss_pct": None,
            "latency_p95_ms": None,
            "bandwidth_p05_mbps": None,
            "identity_record_id": None,
            "identity_delay_ms": None,
            "end_to_end_latency_ms": None,
            "link_state": LINK_UNKNOWN,
            "state_window_start": None,
            "state_window_end": None,
            "state_sample_count": 0,
            "state_trigger_sample_id": None,
            "state_trigger_reason": None,
            "identity_complete": 0,
        }

    window_start = int(started_at) - EVENT_WINDOW_TICKS
    window_end = int(started_at)
    samples = [
        sample
        for sample in buckets_by_link.get(str(link_id), [])
        if window_start <= int(sample["logical_time"]) <= window_end
    ]
    flattened = [row for bucket in samples for row in bucket["samples"]]
    flattened.sort(key=lambda row: (int(row["logical_time"]), str(row["sample_id"])))
    successes = [row for row in flattened if row["success"] == 1]
    failures = [row for row in flattened if row["success"] != 1]
    loss_pct = (
        rounded(len(failures) / len(flattened) * 100.0) if flattened else None
    )
    latency_p95 = nearest_rank((row["rtt_ms"] for row in successes), 95)
    bandwidth_p05 = nearest_rank((row["bandwidth_mbps"] for row in successes), 5)
    state_row = _state_at_event(
        states_by_link.get(str(link_id), []),
        int(started_at),
    )
    link_state = state_row["state"] if state_row else LINK_UNKNOWN

    identity_delay_ms: int | None = None
    end_to_end_ms: float | None = None
    if identity is not None and identity.get("recognized_at") is not None:
        identity_delay_ms = max(
            0,
            (
                int(started_at) - int(identity["recognized_at"])
            )
            * TICK_MINUTES
            * 60_000,
        )
        if latency_p95 is not None:
            end_to_end_ms = rounded(identity_delay_ms + latency_p95)

    relevant_codes = set(event["_issue_codes"])
    identity_complete = 0
    if identity is not None:
        relevant_codes.update(identity.get("_issue_codes", []))
        identity_complete = int(not relevant_codes)

    return {
        "event_id": event["event_id"],
        "measurement_status": "ok" if flattened else "no_samples",
        "window_start": window_start,
        "window_end": window_end,
        "sample_count": len(flattened),
        "successful_samples": len(successes),
        "failed_samples": len(failures),
        "sample_ids_json": json_array(
            str(row["sample_id"]) for row in flattened
        ),
        "loss_pct": loss_pct,
        "latency_p95_ms": latency_p95,
        "bandwidth_p05_mbps": bandwidth_p05,
        "identity_record_id": identity.get("record_id") if identity else None,
        "identity_delay_ms": identity_delay_ms,
        "end_to_end_latency_ms": end_to_end_ms,
        "link_state": link_state,
        "state_window_start": state_row["window_start"] if state_row else None,
        "state_window_end": state_row["window_end"] if state_row else None,
        "state_sample_count": state_row["sample_count"] if state_row else 0,
        "state_trigger_sample_id": state_row["trigger_sample_id"] if state_row else None,
        "state_trigger_reason": state_row["trigger_reason"] if state_row else None,
        "identity_complete": identity_complete,
    }


def _attribution(
    event: dict[str, Any],
    measurement: dict[str, Any],
    identity: dict[str, Any] | None,
    heartbeat_times: dict[str, list[int]],
    topology: dict[str, Any],
) -> dict[str, Any]:
    started_at = event.get("started_at")
    event_codes = set(event.get("_issue_codes", []))
    identity_codes = set(identity.get("_issue_codes", [])) if identity else set()
    data_codes = sorted(
        code
        for code in event_codes | identity_codes
        if code
        in {
            "E_IDENTITY_MISSING",
            "E_IDENTITY_INCOMPLETE",
            "E_BARN_CONFLICT",
            "E_TIME_ORDER",
            "E_READER_CONFLICT",
            "E_REQUIRED_FIELD",
            "E_DUPLICATE_ID",
            "E_LOW_CONFIDENCE",
        }
    )
    if not event["_processable"]:
        data_codes = sorted(set(data_codes) | event_codes)

    event_barn = event.get("barn_id")
    relevant_devices = sorted(
        device_id
        for device_id, device in topology["devices"].items()
        if device.get("barn_id") == event_barn
    )
    gaps = {
        device_id: _heartbeat_gap(heartbeat_times, device_id, started_at)
        for device_id in relevant_devices
    }
    missing_devices = sorted(
        device_id
        for device_id, gap in gaps.items()
        if gap is None or gap >= HEARTBEAT_MISSING_THRESHOLD_TICKS
    )
    reader_id = event.get("reader_device_id")
    feeder_id = event.get("feeder_device_id")
    reader_gap = (
        _heartbeat_gap(heartbeat_times, reader_id, started_at)
        if reader_id in topology["devices"]
        else None
    )
    feeder_gap = (
        _heartbeat_gap(heartbeat_times, feeder_id, started_at)
        if feeder_id in topology["devices"]
        else None
    )
    link_state = measurement.get("link_state", LINK_UNKNOWN)
    loss_pct = measurement.get("loss_pct")
    latency_p95 = measurement.get("latency_p95_ms")
    bandwidth_p05 = measurement.get("bandwidth_p05_mbps")

    network_score = 0.0
    if link_state == LINK_DOWN:
        network_score += 0.65
    elif link_state == LINK_DEGRADED:
        network_score += 0.40
    if loss_pct is not None:
        network_score += min(float(loss_pct), 100.0) / 100.0 * 0.20
    if latency_p95 is not None and float(latency_p95) >= LATENCY_DEGRADED_MS:
        network_score += 0.10
    if (
        bandwidth_p05 is not None
        and float(bandwidth_p05) <= BANDWIDTH_DEGRADED_MBPS
    ):
        network_score += 0.10
    if link_state != LINK_NORMAL:
        if len(missing_devices) >= 2:
            network_score += 0.10
        elif not missing_devices:
            network_score += 0.10
    network_score = clamp(network_score)

    device_score = 0.0
    if reader_gap is None or reader_gap >= HEARTBEAT_MISSING_THRESHOLD_TICKS:
        if reader_id in topology["devices"]:
            device_score += 0.45
    if feeder_gap is None or feeder_gap >= HEARTBEAT_MISSING_THRESHOLD_TICKS:
        if feeder_id in topology["devices"]:
            device_score += 0.45
    other_missing = [
        device_id
        for device_id in missing_devices
        if device_id not in {reader_id, feeder_id}
    ]
    device_score += min(0.20, len(other_missing) * 0.05)
    if missing_devices and link_state == LINK_NORMAL:
        device_score += 0.20
    if link_state != LINK_NORMAL and len(missing_devices) >= 2:
        device_score = min(device_score, 0.30)
    device_score = clamp(device_score)

    data_score = 0.0
    if "E_IDENTITY_MISSING" in data_codes:
        data_score += 0.35
    if "E_REQUIRED_FIELD" in data_codes or "E_IDENTITY_INCOMPLETE" in data_codes:
        data_score += 0.55
    if "E_BARN_CONFLICT" in data_codes:
        data_score += 0.65
    if "E_TIME_ORDER" in data_codes:
        data_score += 0.60
    if "E_READER_CONFLICT" in data_codes:
        data_score += 0.35
    if "E_DUPLICATE_ID" in data_codes:
        data_score += 0.45
    if "E_LOW_CONFIDENCE" in data_codes:
        data_score += 0.35
    if link_state == LINK_NORMAL and not missing_devices:
        data_score += 0.10
    data_score = clamp(data_score)

    if not event["_processable"]:
        fault_type = DATA_FAULT
        confidence = 0.99
        primary_cause = "event_record_rejected_by_validation"
    elif data_score >= 0.65:
        fault_type = DATA_FAULT
        confidence = data_score
        primary_cause = "identity_data_or_ownership_inconsistency"
    elif device_score >= 0.60 and device_score >= network_score:
        fault_type = DEVICE_FAULT
        confidence = device_score
        primary_cause = "device_heartbeat_gap"
    elif network_score >= 0.50:
        fault_type = NETWORK_FAULT
        confidence = network_score
        primary_cause = "link_probe_threshold"
    else:
        highest = max(data_score, device_score, network_score)
        if highest >= 0.40:
            if data_score == highest:
                fault_type = DATA_FAULT
                confidence = data_score
                primary_cause = "identity_data_quality"
            elif device_score == highest:
                fault_type = DEVICE_FAULT
                confidence = device_score
                primary_cause = "device_heartbeat_gap"
            else:
                fault_type = NETWORK_FAULT
                confidence = network_score
                primary_cause = "link_probe_threshold"
        else:
            fault_type = NO_FAULT
            confidence = clamp(1.0 - highest)
            primary_cause = "all_signals_normal"

    is_abnormal = int(fault_type != NO_FAULT)
    basis_parts = [
        f"link_state={link_state}",
        f"loss_pct={loss_pct}",
        f"latency_p95_ms={latency_p95}",
        f"bandwidth_p05_mbps={bandwidth_p05}",
        f"reader_heartbeat_gap_ticks={reader_gap}",
        f"feeder_heartbeat_gap_ticks={feeder_gap}",
        f"missing_heartbeat_devices={len(missing_devices)}",
        f"identity_complete={int(measurement.get('identity_complete', 0))}",
    ]
    if data_codes:
        basis_parts.append("data_issues=" + ",".join(data_codes))
    evidence = {
        "primary_cause": primary_cause,
        "basis": "; ".join(basis_parts),
        "link_state": link_state,
        "loss_pct": loss_pct,
        "latency_p95_ms": latency_p95,
        "bandwidth_p05_mbps": bandwidth_p05,
        "state_window_start": measurement.get("state_window_start"),
        "state_window_end": measurement.get("state_window_end"),
        "state_sample_count": measurement.get("state_sample_count"),
        "state_trigger_sample_id": measurement.get("state_trigger_sample_id"),
        "state_trigger_reason": measurement.get("state_trigger_reason"),
        "reader_heartbeat_gap_ticks": reader_gap,
        "feeder_heartbeat_gap_ticks": feeder_gap,
        "missing_heartbeat_devices": missing_devices,
        "identity_record_id": identity.get("record_id") if identity else None,
        "identity_complete": int(measurement.get("identity_complete", 0)),
        "data_issue_codes": data_codes,
        "scores": {
            "network": rounded(network_score),
            "device": rounded(device_score),
            "data": rounded(data_score),
        },
    }
    return {
        "event_id": event["event_id"],
        "is_abnormal": is_abnormal,
        "fault_type": fault_type,
        "fault_label": FAULT_LABELS[fault_type],
        "confidence": rounded(confidence),
        "network_score": rounded(network_score),
        "device_score": rounded(device_score),
        "data_score": rounded(data_score),
        "primary_cause": primary_cause,
        "basis": evidence["basis"],
        "evidence_json": stable_json(evidence),
        "_missing_devices": missing_devices,
        "_reader_gap": reader_gap,
        "_feeder_gap": feeder_gap,
        "_link_state": link_state,
    }


def _propagate_impact(
    event: dict[str, Any],
    attribution: dict[str, Any],
    topology: dict[str, Any],
) -> list[dict[str, Any]]:
    if not attribution["is_abnormal"] or not event.get("barn_id"):
        return []

    event_barn = str(event["barn_id"])
    if event_barn not in topology["barns"]:
        return []
    fault = attribution["fault_type"]
    affected: dict[tuple[str, str], dict[str, Any]] = {}

    def add(
        entity_type: str,
        entity_id: str,
        barn_id: str,
        reason: str,
        primary: bool = False,
    ) -> None:
        if not entity_id or barn_id != event_barn:
            return
        key = (entity_type, entity_id)
        row = {
            "entity_type": entity_type,
            "entity_id": entity_id,
            "barn_id": barn_id,
            "reason": reason,
            "primary_flag": 1 if primary else 0,
        }
        if key in affected:
            affected[key]["primary_flag"] = max(
                affected[key]["primary_flag"], row["primary_flag"]
            )
            return
        affected[key] = row

    add("barn", event_barn, event_barn, f"{fault.lower()}_event_barn", True)

    candidate_individuals: dict[str, dict[str, Any]] = {}
    event_individual_id = event.get("individual_id")
    event_individual = topology["individuals"].get(event_individual_id)
    if (
        event_individual is not None
        and event_individual.get("barn_id") == event_barn
    ):
        candidate_individuals[event_individual_id] = event_individual

    event_link = topology["links"].get(event.get("link_id"))
    valid_event_link = (
        event_link is not None and event_link.get("barn_id") == event_barn
    )
    if fault == NETWORK_FAULT:
        if valid_event_link:
            for individual_id, individual in topology["individuals"].items():
                if individual.get("barn_id") != event_barn:
                    continue
                if individual.get("link_id") != event.get("link_id"):
                    continue
                candidate_individuals[individual_id] = individual
            add(
                "link",
                str(event["link_id"]),
                event_barn,
                "network_fault_root_link",
                True,
            )
            for device_field in (
                "upstream_device_id",
                "downstream_device_id",
            ):
                device_id = event_link.get(device_field)
                device = topology["devices"].get(device_id)
                if device is not None and device.get("barn_id") == event_barn:
                    add(
                        "device",
                        str(device_id),
                        event_barn,
                        f"network_fault_link_{device_field}",
                    )
    elif fault == DEVICE_FAULT:
        faulty_devices = {
            device_id
            for device_id in attribution.get("_missing_devices", [])
            if topology["devices"].get(device_id, {}).get("barn_id") == event_barn
        }
        if not faulty_devices:
            for device_id in (
                event.get("reader_device_id"),
                event.get("feeder_device_id"),
            ):
                if (
                    topology["devices"].get(device_id, {}).get("barn_id")
                    == event_barn
                ):
                    faulty_devices.add(str(device_id))
        for individual_id, individual in topology["individuals"].items():
            if individual.get("barn_id") != event_barn:
                continue
            if (
                individual.get("reader_device_id") in faulty_devices
                or individual.get("feeder_device_id") in faulty_devices
                or individual_id == event_individual_id
            ):
                candidate_individuals[individual_id] = individual
        for device_id in sorted(faulty_devices):
            add("device", device_id, event_barn, "device_heartbeat_gap", True)
    elif fault == DATA_FAULT:
        # Deliberately do not traverse an identity record's contradictory barn.
        if event_individual is not None:
            candidate_individuals[event_individual_id] = event_individual

    for individual_id, individual in sorted(candidate_individuals.items()):
        if individual.get("barn_id") != event_barn:
            continue
        add(
            "individual",
            individual_id,
            event_barn,
            f"{fault.lower()}_affected_individual",
            individual_id == event_individual_id,
        )
        batch_id = individual.get("feed_batch_id")
        batch = topology["feed_batches"].get(batch_id)
        if batch is not None and batch.get("barn_id") == event_barn:
            add(
                "feed_batch",
                str(batch_id),
                event_barn,
                f"{fault.lower()}_affected_batch",
                batch_id == event.get("feed_batch_id"),
            )
        for field, entity_type in (
            ("reader_device_id", "device"),
            ("feeder_device_id", "device"),
        ):
            device_id = individual.get(field)
            device = topology["devices"].get(device_id)
            if device is not None and device.get("barn_id") == event_barn:
                add(
                    entity_type,
                    str(device_id),
                    event_barn,
                    f"{fault.lower()}_affected_individual_device",
                )

    event_batch_id = event.get("feed_batch_id")
    event_batch = topology["feed_batches"].get(event_batch_id)
    if event_batch is not None and event_batch.get("barn_id") == event_barn:
        add(
            "feed_batch",
            str(event_batch_id),
            event_barn,
            f"{fault.lower()}_event_batch",
            True,
        )

    return sorted(
        affected.values(),
        key=lambda row: (row["entity_type"], row["entity_id"]),
    )


def _recommend(
    event: dict[str, Any],
    attribution: dict[str, Any],
    impacts: list[dict[str, Any]],
) -> dict[str, Any] | None:
    fault = attribution["fault_type"]
    if fault == NO_FAULT:
        return None
    counts = defaultdict(int)
    for row in impacts:
        counts[row["entity_type"]] += 1
    link_state = attribution.get("_link_state")
    if fault == NETWORK_FAULT and link_state == LINK_DOWN:
        urgency = 3
        action_code = "NETWORK_FAILOVER_AND_LINK_INSPECTION"
        action = "优先切换备用链路，随后检查光缆、交换机端口与上联设备。"
    elif fault == NETWORK_FAULT:
        urgency = 2
        action_code = "NETWORK_QOS_AND_OPTICAL_CHECK"
        action = "检查链路抖动、丢包与带宽占用，必要时限流并复测采样。"
    elif fault == DEVICE_FAULT:
        urgency = 3
        action_code = "DEVICE_POWER_AND_READER_RECOVERY"
        action = "检查设备供电、心跳代理与读卡器连接，恢复后补采识别记录。"
    else:
        urgency = 2
        action_code = "IDENTITY_DATA_REPLAY_AND_TOPOLOGY_REPAIR"
        action = "复核识别记录字段、圈舍归属与时间戳，修正后重放受影响投喂批次。"

    priority_score = (
        urgency * 100_000
        + counts["barn"] * 1_000
        + counts["individual"] * 10
        + counts["feed_batch"]
    )
    return {
        "event_id": event["event_id"],
        "event_tick": event.get("started_at"),
        "priority_score": priority_score,
        "urgency": urgency,
        "action_code": action_code,
        "action": action,
        "rationale": (
            f"fault={fault}; urgency={urgency}; barns={counts['barn']}; "
            f"individuals={counts['individual']}; batches={counts['feed_batch']}; "
            f"confidence={attribution['confidence']:.3f}"
        ),
        "affected_barn_count": counts["barn"],
        "affected_individual_count": counts["individual"],
        "affected_batch_count": counts["feed_batch"],
    }


def analyze_inputs(
    topology_path: str | Path,
    samples_dir: str | Path,
    *,
    seed: int,
) -> dict[str, Any]:
    topology_path = Path(topology_path)
    samples_dir = Path(samples_dir)
    collector = IssueCollector()

    try:
        with open(topology_path, "r", encoding="utf-8") as handle:
            raw_topology = json.load(handle)
    except FileNotFoundError:
        collector.add(
            "E_INPUT_MISSING",
            f"topology file {topology_path.name!r} does not exist",
            source_file=topology_path.name,
            source_locator="$",
            entity_type="topology",
            handled=False,
        )
        raw_topology = {}
    except json.JSONDecodeError as exc:
        collector.add(
            "E_BAD_JSON",
            f"topology is not valid JSON: {exc.msg}",
            source_file=topology_path.name,
            source_locator=f"line:{exc.lineno}",
            source_line=exc.lineno,
            entity_type="topology",
            handled=False,
        )
        raw_topology = {}

    topology = validate_topology(
        raw_topology,
        collector,
        source_file=topology_path.name,
    )
    identities = _normalize_identities(
        _load_input(samples_dir, "identity_records", collector),
        topology,
        collector,
    )
    events = _normalize_events(
        _load_input(samples_dir, "feeding_events", collector),
        topology,
        collector,
    )
    probes = _normalize_probes(
        _load_input(samples_dir, "probe_samples", collector),
        topology,
        collector,
    )
    heartbeats = _normalize_heartbeats(
        _load_input(samples_dir, "device_heartbeats", collector),
        topology,
        collector,
    )

    identity_index = _build_identity_index(identities)
    matched_identities: dict[str, dict[str, Any] | None] = {}
    for event in events:
        identity = _select_identity(
            identity_index.get(str(event.get("individual_id")), []),
            event.get("started_at"),
        )
        matched_identities[event["event_id"]] = identity
        if not event["_processable"]:
            continue
        if identity is None:
            _append_code(event, "E_IDENTITY_MISSING")
            collector.add(
                "E_IDENTITY_MISSING",
                "no identity record can be matched for this feeding event",
                source_file=event["_source_file"],
                source_locator=event["_source_locator"],
                source_line=event["_source_line"],
                record_id=event["event_id"],
                entity_type="feeding_event",
                field="individual_id",
                related_record=str(event.get("individual_id", "")),
                severity="warning",
            )
            continue
        identity_codes = set(identity.get("_issue_codes", []))
        if identity.get("barn_id") != event.get("barn_id"):
            _append_code(event, "E_BARN_CONFLICT")
            collector.add(
                "E_BARN_CONFLICT",
                f"identity barn {identity.get('barn_id')!r} conflicts with feeding "
                f"event barn {event.get('barn_id')!r}",
                source_file=identity["_source_file"],
                source_locator=identity["_source_locator"],
                source_line=identity["_source_line"],
                record_id=str(identity.get("record_id", "")),
                entity_type="identity_record",
                field="barn_id",
                related_record=event["event_id"],
            )
        if (
            identity.get("recognized_at") is not None
            and event.get("started_at") is not None
            and int(identity["recognized_at"]) > int(event["started_at"])
        ):
            _append_code(event, "E_TIME_ORDER")
            collector.add(
                "E_TIME_ORDER",
                f"identity recognized_at {identity['recognized_at']} is later than "
                f"feeding started_at {event['started_at']}",
                source_file=identity["_source_file"],
                source_locator=identity["_source_locator"],
                source_line=identity["_source_line"],
                record_id=str(identity.get("record_id", "")),
                entity_type="identity_record",
                field="recognized_at",
                related_record=event["event_id"],
            )
        if (
            identity.get("feed_batch_id") is not None
            and event.get("feed_batch_id") is not None
            and identity.get("feed_batch_id") != event.get("feed_batch_id")
        ):
            _append_code(event, "E_BATCH_CONFLICT")
            collector.add(
                "E_BATCH_CONFLICT",
                f"identity batch {identity.get('feed_batch_id')!r} conflicts with "
                f"feeding batch {event.get('feed_batch_id')!r}",
                source_file=identity["_source_file"],
                source_locator=identity["_source_locator"],
                source_line=identity["_source_line"],
                record_id=str(identity.get("record_id", "")),
                entity_type="identity_record",
                field="feed_batch_id",
                related_record=event["event_id"],
            )
        if identity_codes:
            event["_issue_codes"] = sorted(
                set(event["_issue_codes"]) | identity_codes
            )

    chains, chain_members = _build_event_chains(events)
    buckets_by_link = _probe_buckets(probes)
    link_states, link_transitions = _compute_link_states(buckets_by_link)
    states_by_link: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for state in link_states:
        states_by_link[state["link_id"]].append(state)
    heartbeat_times = _heartbeat_index(heartbeats)

    measurements: list[dict[str, Any]] = []
    attributions: list[dict[str, Any]] = []
    impacts: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []
    for event in events:
        identity = matched_identities.get(event["event_id"])
        measurement = _event_measurement(
            event,
            identity,
            buckets_by_link,
            states_by_link,
            topology,
        )
        if identity is None and event["_processable"]:
            measurement["identity_complete"] = 0
        measurement["event_issue_codes_json"] = json_array(event["_issue_codes"])
        measurements.append(measurement)

        attribution = _attribution(
            event,
            measurement,
            identity,
            heartbeat_times,
            topology,
        )
        event_impacts = _propagate_impact(event, attribution, topology)
        impacts.extend(
            {"event_id": event["event_id"], **row} for row in event_impacts
        )
        attributions.append(attribution)
        recommendation = _recommend(event, attribution, event_impacts)
        if recommendation is not None:
            recommendations.append(recommendation)

    recommendations.sort(
        key=lambda row: (
            -int(row["priority_score"]),
            row["event_tick"] if row["event_tick"] is not None else 10**9,
            row["event_id"],
        )
    )
    for rank, recommendation in enumerate(recommendations, start=1):
        recommendation["rank"] = rank
        recommendation["recommendation_id"] = f"REC-{rank:05d}"

    accepted = sum(
        1 for event in events if event["_processing_status"] in {"accepted", "partial"}
    )
    rejected = len(events) - accepted
    abnormal_ids = {
        row["event_id"] for row in attributions if row["is_abnormal"]
    }
    affected_barns = sorted(
        {
            row["barn_id"]
            for row in impacts
            if row["entity_type"] == "barn"
        }
    )
    summary = {
        "seed": seed,
        "accepted_events": accepted,
        "rejected_events": rejected,
        "abnormal_events": len(abnormal_ids),
        "link_state_rows": len(link_states),
        "link_transitions": len(link_transitions),
        "validation_issues": len(collector.issues),
        "affected_barns": affected_barns,
        "recommendations": len(recommendations),
    }
    return {
        "seed": seed,
        "topology": topology,
        "identities": identities,
        "events": events,
        "probes": probes,
        "heartbeats": heartbeats,
        "event_chains": chains,
        "event_chain_members": chain_members,
        "link_states": link_states,
        "link_transitions": link_transitions,
        "event_measurements": measurements,
        "event_attributions": attributions,
        "event_impacts": impacts,
        "recommendations": recommendations,
        "issues": collector.issues,
        "summary": summary,
    }
