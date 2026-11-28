from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Iterable

from .core import (
    HASH_SCHEMA,
    SORT_RULE,
    WINNER_RULE,
    PipelineError,
    build_full_samples,
    build_samples_for_facilities,
    finalize_sample_order,
    format_timestamp,
    parse_timestamp,
    sample_sort_key,
)
from .io_utils import (
    canonical_json,
    digest_named_files,
    read_json,
    read_jsonl,
    sha256_text,
    write_json,
    write_jsonl,
)
from .paths import PipelinePaths
from .reporting import (
    build_batch_stats,
    hash_map,
    ordinal_map,
    traceability_rows,
)


def load_workspace(root: str | Path) -> dict[str, Any]:
    paths = PipelinePaths.from_root(root)
    required = (
        paths.manifest,
        paths.tickets,
        paths.ledger,
        paths.events,
        paths.current_state,
    )
    for path in required:
        if not path.exists():
            raise PipelineError(
                f"pipeline workspace is incomplete: missing {path}; run generate first"
            )
    manifest = read_json(paths.manifest)
    actual_digest = digest_named_files(
        [
            ("tickets.jsonl", paths.tickets),
            ("ledger.jsonl", paths.ledger),
            ("events.jsonl", paths.events),
        ]
    )
    if actual_digest != manifest.get("input_digest"):
        raise PipelineError(
            "input files no longer match manifest.input_digest; regenerate the workspace"
        )
    state = read_json(paths.current_state)
    if state.get("input_digest") != actual_digest:
        raise PipelineError("state input digest does not match input files")
    return {
        "paths": paths,
        "manifest": manifest,
        "state": state,
        "tickets": read_jsonl(paths.tickets),
        "ledger": read_jsonl(paths.ledger),
        "events": read_jsonl(paths.events),
        "input_digest": actual_digest,
    }


def _ticket_matches(
    ticket: dict[str, Any], ticket_no: str, report_seq: int
) -> bool:
    return (
        ticket.get("ticket_no") == ticket_no
        and ticket.get("report_seq") == report_seq
    )


def apply_events(
    tickets: Iterable[dict[str, Any]],
    ledger: Iterable[dict[str, Any]],
    events: Iterable[dict[str, Any]],
    event_ids: Iterable[str],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    ticket_rows = copy.deepcopy(list(tickets))
    ledger_rows = copy.deepcopy(list(ledger))
    event_rows = list(events)
    by_id = {event.get("event_id"): event for event in event_rows}
    if len(by_id) != len(event_rows):
        raise PipelineError("event_id values must be unique")

    for event_id in event_ids:
        event = by_id.get(event_id)
        if event is None:
            raise PipelineError(f"unknown event_id: {event_id}")
        kind = event.get("kind")
        if kind == "ticket_status":
            ticket_no = event.get("ticket_no")
            report_seq = event.get("report_seq")
            if not isinstance(ticket_no, str) or not isinstance(report_seq, int):
                raise PipelineError(
                    f"{event_id}: ticket_status requires ticket_no and report_seq"
                )
            matches = [
                ticket
                for ticket in ticket_rows
                if _ticket_matches(ticket, ticket_no, report_seq)
            ]
            if not matches:
                raise PipelineError(
                    f"{event_id}: no ticket {ticket_no}/{report_seq}"
                )
            patch = event.get("patch")
            if not isinstance(patch, dict):
                raise PipelineError(f"{event_id}: ticket_status patch is required")
            for field in ("status", "resolution", "duration_minutes"):
                if field in patch:
                    for ticket in matches:
                        ticket[field] = patch[field]
        elif kind == "ledger_version":
            facility_id = event.get("facility_id")
            new_version = event.get("new_version")
            if not isinstance(facility_id, str) or not isinstance(new_version, dict):
                raise PipelineError(
                    f"{event_id}: ledger_version requires facility_id and new_version"
                )
            facility_versions = [
                row for row in ledger_rows if row.get("facility_id") == facility_id
            ]
            if not facility_versions:
                raise PipelineError(
                    f"{event_id}: no ledger records for facility {facility_id}"
                )
            new_from = parse_timestamp(
                new_version.get("effective_from", event.get("effective_at"))
            )
            if new_from is None:
                raise PipelineError(
                    f"{event_id}: ledger version effective_from is invalid"
                )
            version_number = new_version.get("version")
            if not isinstance(version_number, int) or version_number <= 0:
                raise PipelineError(
                    f"{event_id}: ledger version must be a positive integer"
                )
            if any(
                int(row.get("version", -1)) == version_number
                for row in facility_versions
            ):
                raise PipelineError(
                    f"{event_id}: duplicate ledger version {facility_id}/{version_number}"
                )
            parsed_versions = [
                (
                    parse_timestamp(row.get("effective_from")),
                    row,
                )
                for row in facility_versions
            ]
            if any(item[0] is None for item in parsed_versions):
                raise PipelineError(
                    f"{event_id}: existing ledger effective_from is invalid"
                )
            latest_from, latest = max(parsed_versions, key=lambda item: item[0])
            if new_from <= latest_from:
                raise PipelineError(
                    f"{event_id}: new ledger version must start after {latest_from.isoformat()}"
                )
            old_to = latest.get("effective_to")
            parsed_old_to = parse_timestamp(old_to) if old_to else None
            if old_to and parsed_old_to is None:
                raise PipelineError(
                    f"{event_id}: existing ledger effective_to is invalid"
                )
            if parsed_old_to is None or parsed_old_to > new_from:
                latest["effective_to"] = format_timestamp(new_from)
            appended = copy.deepcopy(new_version)
            appended["facility_id"] = facility_id
            appended["effective_from"] = format_timestamp(new_from)
            appended_to = appended.get("effective_to")
            if appended_to:
                normalized_to = parse_timestamp(appended_to)
                if normalized_to is None or normalized_to <= new_from:
                    raise PipelineError(
                        f"{event_id}: new ledger effective_to is invalid"
                    )
                appended["effective_to"] = format_timestamp(normalized_to)
            else:
                appended["effective_to"] = None
            ledger_rows.append(appended)
            ledger_rows.sort(
                key=lambda row: (
                    str(row.get("facility_id") or ""),
                    int(row.get("version") or 0),
                    str(row.get("effective_from") or ""),
                )
            )
        else:
            raise PipelineError(f"{event_id}: unsupported event kind {kind!r}")
    return ticket_rows, ledger_rows


def append_event(root: str | Path, event: dict[str, Any]) -> dict[str, Any]:
    workspace = load_workspace(root)
    paths: PipelinePaths = workspace["paths"]
    if paths.session_checkpoint.exists():
        raise PipelineError(
            "cannot append an event while an unfinished recompute checkpoint exists"
        )
    if not isinstance(event, dict):
        raise PipelineError("event must be a JSON object")
    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        raise PipelineError("event_id is required")
    events = list(workspace["events"])
    if any(row.get("event_id") == event_id for row in events):
        raise PipelineError(f"duplicate event_id: {event_id}")

    state = workspace["state"]
    full_tickets, full_ledger = apply_events(
        workspace["tickets"],
        workspace["ledger"],
        events,
        [row["event_id"] for row in events],
    )
    extended_events = events + [copy.deepcopy(event)]
    apply_events(
        full_tickets,
        full_ledger,
        extended_events,
        [event_id],
    )

    write_jsonl(paths.events, extended_events)
    new_digest = digest_named_files(
        [
            ("tickets.jsonl", paths.tickets),
            ("ledger.jsonl", paths.ledger),
            ("events.jsonl", paths.events),
        ]
    )
    manifest = copy.deepcopy(workspace["manifest"])
    manifest["input_digest"] = new_digest
    manifest["event_count"] = len(extended_events)
    manifest["event_ids"] = [row["event_id"] for row in extended_events]
    write_json(paths.manifest, manifest)

    for path in sorted(paths.state_dir.glob("*.json")):
        snapshot = read_json(path)
        snapshot["input_digest"] = new_digest
        write_json(path, snapshot)

    if paths.generation_report.exists():
        generation = read_json(paths.generation_report)
        generation["input_digest"] = new_digest
        generation["event_count"] = len(extended_events)
        generation["event_ids"] = [
            row["event_id"] for row in extended_events
        ]
        write_json(paths.generation_report, generation)
    return {
        "event_id": event_id,
        "kind": event.get("kind"),
        "event_count": len(extended_events),
        "input_digest": new_digest,
        "revision": state.get("revision"),
    }


def _affected_facilities(
    events: Iterable[dict[str, Any]],
    target_event_ids: Iterable[str],
    tickets: list[dict[str, Any]],
) -> list[str]:
    target = set(target_event_ids)
    facilities: set[str] = set()
    for event in events:
        if event.get("event_id") not in target:
            continue
        if event.get("kind") == "ledger_version":
            facility_id = event.get("facility_id")
            if isinstance(facility_id, str):
                facilities.add(facility_id)
        elif event.get("kind") == "ticket_status":
            ticket_no = event.get("ticket_no")
            report_seq = event.get("report_seq")
            for ticket in tickets:
                if _ticket_matches(ticket, ticket_no, report_seq):
                    facility_id = ticket.get("facility_id")
                    if isinstance(facility_id, str):
                        facilities.add(facility_id)
    return sorted(facilities)


def _session_fingerprint(
    state: dict[str, Any],
    target_event_ids: list[str],
    input_digest: str,
    batch_size: int,
) -> str:
    base_hashes = [
        [sample["sample_id"], sample["content_hash"], sample["ordinal"]]
        for sample in state.get("samples", [])
    ]
    payload = {
        "schema": 1,
        "base_revision": state.get("revision"),
        "applied_event_ids": state.get("applied_event_ids", []),
        "target_event_ids": target_event_ids,
        "input_digest": input_digest,
        "batch_size": batch_size,
        "base_hashes": base_hashes,
    }
    return sha256_text(canonical_json(payload))


def _run_count(session: dict[str, Any]) -> int:
    return int(session.get("run_count", 1))


def _compute_unit(
    facility_id: str,
    tickets: list[dict[str, Any]],
    ledger: list[dict[str, Any]],
    old_samples: list[dict[str, Any]],
) -> dict[str, Any]:
    result = build_samples_for_facilities(tickets, ledger, [facility_id])
    old_facility = [
        sample for sample in old_samples if sample["facility_id"] == facility_id
    ]
    old_map = {sample["sample_id"]: sample for sample in old_facility}
    new_map = {sample["sample_id"]: sample for sample in result["samples"]}
    rank = {
        sample["sample_id"]: index
        for index, sample in enumerate(result["samples"])
    }
    changed_records = [
        sample
        for sample in result["samples"]
        if sample["sample_id"] not in old_map
        or old_map[sample["sample_id"]]["content_hash"] != sample["content_hash"]
    ]
    changed_ids = [sample["sample_id"] for sample in changed_records]
    unchanged_ids = sorted(
        [
            sample["sample_id"]
            for sample in result["samples"]
            if sample["sample_id"] in old_map
            and old_map[sample["sample_id"]]["content_hash"]
            == sample["content_hash"]
        ],
        key=lambda sample_id: rank[sample_id],
    )
    removed = [
        sample
        for sample in old_facility
        if sample["sample_id"] not in new_map
    ]
    removed.sort(key=lambda sample: sample["ordinal"])
    return {
        "facility_id": facility_id,
        "candidate_order": [sample["sample_id"] for sample in result["samples"]],
        "candidate_hashes": {
            sample["sample_id"]: sample["content_hash"]
            for sample in result["samples"]
        },
        "changed_records": changed_records,
        "changed_sample_ids": changed_ids,
        "unchanged_sample_ids": unchanged_ids,
        "removed_sample_ids": [sample["sample_id"] for sample in removed],
        "removed_records": removed,
        "new_errors": result["errors"],
    }


def _sort_errors(errors: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        errors,
        key=lambda row: (
            str(row.get("ticket_no") or ""),
            str(row.get("report_seq") or ""),
            int(row.get("source_line") or 0),
            str(row.get("error_code") or ""),
        ),
    )


def _build_facility_buildings(
    affected_facilities: Iterable[str],
    old_ledger: list[dict[str, Any]],
    target_ledger: list[dict[str, Any]],
) -> dict[str, list[str]]:
    selected = set(affected_facilities)
    result: dict[str, set[str]] = {facility: set() for facility in selected}
    for row in list(old_ledger) + list(target_ledger):
        facility_id = row.get("facility_id")
        building_id = row.get("building_id")
        if facility_id in selected and isinstance(building_id, str):
            result[facility_id].add(building_id)
    return {
        facility: sorted(buildings)
        for facility, buildings in sorted(result.items())
    }


def _finalize_recompute(
    *,
    paths: PipelinePaths,
    state: dict[str, Any],
    session: dict[str, Any],
    target_ledger: list[dict[str, Any]],
    old_ledger: list[dict[str, Any]],
    batch_size: int,
    skipped_batches_at_start: int,
    generated_this_run: int,
) -> dict[str, Any]:
    affected = list(session["affected_facilities"])
    affected_set = set(affected)
    old_samples = state["samples"]
    old_by_id = {sample["sample_id"]: sample for sample in old_samples}
    old_ordinals = ordinal_map(old_samples)

    final_by_id = {
        sample["sample_id"]: sample
        for sample in old_samples
        if sample["facility_id"] not in affected_set
    }
    for facility_id in affected:
        unit = session["units"][facility_id]
        changed_map = {
            sample["sample_id"]: sample for sample in unit["changed_records"]
        }
        for sample_id in unit["candidate_order"]:
            if sample_id in changed_map:
                final_by_id[sample_id] = copy.deepcopy(changed_map[sample_id])
            else:
                previous = old_by_id[sample_id]
                final_by_id[sample_id] = copy.deepcopy(previous)

    final_samples = finalize_sample_order(final_by_id.values())
    new_by_id = {sample["sample_id"]: sample for sample in final_samples}
    old_hashes = hash_map(old_samples)
    new_hashes = hash_map(final_samples)
    new_ordinals = ordinal_map(final_samples)

    all_ids = set(old_hashes) | set(new_hashes)
    direct_ids = {
        sample_id
        for sample_id in all_ids
        if old_hashes.get(sample_id) != new_hashes.get(sample_id)
    }
    removed_ids = {
        sample_id for sample_id in direct_ids if sample_id not in new_by_id
    }
    regenerated_ids = {
        sample_id for sample_id in direct_ids if sample_id in new_by_id
    }
    order_induced_ids = {
        sample_id
        for sample_id in new_by_id
        if sample_id not in direct_ids
        and old_ordinals.get(sample_id) != new_ordinals.get(sample_id)
    }
    closure_ids = direct_ids | order_induced_ids

    hash_changes: list[dict[str, Any]] = []
    for sample_id in direct_ids:
        before = old_by_id.get(sample_id)
        after = new_by_id.get(sample_id)
        if before is None:
            change_type = "added"
        elif after is None:
            change_type = "removed"
        else:
            change_type = "modified"
        reference = after or before
        hash_changes.append(
            {
                "sample_id": sample_id,
                "change_type": change_type,
                "before_hash": before["content_hash"] if before else None,
                "after_hash": after["content_hash"] if after else None,
                "before_ordinal": old_ordinals.get(sample_id),
                "after_ordinal": new_ordinals.get(sample_id),
                "source_ticket_no": reference["source_ticket_no"],
                "source_report_seq": reference["source_report_seq"],
                "facility_id": reference["facility_id"],
                "window_start": reference["window_start"],
                "window_end": reference["window_end"],
            }
        )
    hash_changes.sort(
        key=lambda row: (
            row["after_ordinal"] is None,
            row["after_ordinal"] or 0,
            row["before_ordinal"] is None,
            row["before_ordinal"] or 0,
            row["sample_id"],
        )
    )

    base_errors = [
        error
        for error in state.get("errors", [])
        if error.get("facility_id") not in affected_set
    ]
    for facility_id in affected:
        base_errors.extend(session["units"][facility_id]["new_errors"])
    final_errors = _sort_errors(base_errors)

    facility_buildings = _build_facility_buildings(
        affected, old_ledger, target_ledger
    )
    affected_buildings = sorted(
        {
            building
            for buildings in facility_buildings.values()
            for building in buildings
        }
    )
    target_revision = int(session["target_revision"])
    facility_count = len(
        {row["facility_id"] for row in target_ledger if row.get("facility_id")}
    )
    stats = build_batch_stats(final_samples, batch_size, facility_count)
    commit_batches = []
    for index, facility_id in enumerate(session["completed_units"]):
        unit = session["units"][facility_id]
        commit_batches.append(
            {
                "batch_index": index,
                "facility_id": facility_id,
                "candidate_sample_count": len(unit["candidate_order"]),
                "changed_sample_count": len(unit["changed_sample_ids"]),
                "removed_sample_count": len(unit["removed_sample_ids"]),
            }
        )
    report = {
        "schema_version": 1,
        "kind": "incremental_recompute",
        "status": "committed",
        "session_id": session["session_id"],
        "seed": state.get("seed"),
        "input_digest": state.get("input_digest"),
        "from_revision": state.get("revision"),
        "to_revision": target_revision,
        "applied_event_ids": list(session["target_event_ids"]),
        "event_count": len(session["target_event_ids"]),
        "closure": {
            "affected_facilities": affected,
            "facility_to_buildings": facility_buildings,
            "affected_buildings": affected_buildings,
            "direct_sample_ids": sorted(
                direct_ids, key=lambda sid: (new_ordinals.get(sid) is None, new_ordinals.get(sid) or 0, sid)
            ),
            "order_induced_sample_ids": sorted(
                order_induced_ids, key=lambda sid: new_ordinals[sid]
            ),
            "closure_sample_ids": sorted(
                closure_ids,
                key=lambda sid: (
                    new_ordinals.get(sid) is None,
                    new_ordinals.get(sid) or 0,
                    sid,
                ),
            ),
            "regenerated_sample_ids": sorted(
                regenerated_ids, key=lambda sid: new_ordinals[sid]
            ),
            "removed_sample_ids": sorted(
                removed_ids, key=lambda sid: old_ordinals.get(sid) or 0
            ),
            "order_induced_definition": (
                "non-direct samples whose absolute ordinal changes after the "
                "global stable resort"
            ),
        },
        "hash_changes": hash_changes,
        "counts": {
            "samples_before": len(old_samples),
            "samples_after": len(final_samples),
            "direct_hash_changes": len(direct_ids),
            "regenerated_samples": len(regenerated_ids),
            "removed_samples": len(removed_ids),
            "order_induced_samples": len(order_induced_ids),
            "unchanged_hashes": len(all_ids - direct_ids),
            "closure_samples": len(closure_ids),
            "errors_after": len(final_errors),
        },
        "resume": {
            "run_count": _run_count(session),
            "skipped_committed_batches_at_start": skipped_batches_at_start,
            "batches_generated_this_run": generated_this_run,
            "committed_batches_total": len(session["completed_units"]),
        },
        "batch_size": batch_size,
        "commit_batches": commit_batches,
        "batches": stats,
        "errors": final_errors,
        "sort_rule": SORT_RULE,
        "hash_schema": HASH_SCHEMA,
        "winner_rule": WINNER_RULE,
    }

    new_state = {
        "schema_version": 1,
        "seed": state.get("seed"),
        "revision": target_revision,
        "input_digest": state.get("input_digest"),
        "batch_size": batch_size,
        "applied_event_ids": list(state.get("applied_event_ids", []))
        + list(session["target_event_ids"]),
        "samples": final_samples,
        "errors": final_errors,
    }

    write_jsonl(paths.revision_batch(target_revision), final_samples)
    write_jsonl(paths.latest_batch, final_samples)
    write_json(paths.revision_state(target_revision), new_state)
    write_json(paths.current_state, new_state)
    trace_rows = traceability_rows(
        final_samples,
        batch_size,
        revision=target_revision,
        applied_event_ids=new_state["applied_event_ids"],
    )
    write_jsonl(paths.revision_traceability(target_revision), trace_rows)
    write_jsonl(paths.traceability, trace_rows)
    write_json(paths.revision_report(target_revision), report)
    write_json(paths.recompute_report, report)
    write_json(
        paths.progress_report,
        {
            "schema_version": 1,
            "status": "committed",
            "session_id": session["session_id"],
            "from_revision": state.get("revision"),
            "to_revision": target_revision,
            "committed_batches_total": len(session["completed_units"]),
            "remaining_units": [],
            "output_batch": "batches/latest.jsonl",
        },
    )
    paths.session_checkpoint.unlink(missing_ok=True)
    return report


def _write_progress(
    paths: PipelinePaths,
    session: dict[str, Any],
    status: str,
) -> None:
    completed = list(session.get("completed_units", []))
    planned = list(session.get("affected_facilities", []))
    remaining = [facility for facility in planned if facility not in completed]
    write_json(
        paths.progress_report,
        {
            "schema_version": 1,
            "status": status,
            "session_id": session["session_id"],
            "from_revision": session["base_revision"],
            "to_revision": session["target_revision"],
            "target_event_ids": session["target_event_ids"],
            "committed_batches_total": len(completed),
            "completed_units": completed,
            "remaining_units": remaining,
            "batch_size": session["batch_size"],
            "last_commit": session.get("last_commit"),
            "resume_command": (
                "python3 pipeline.py recompute --resume"
                if status == "interrupted"
                else None
            ),
        },
    )


def _selected_event_ids(
    events: list[dict[str, Any]],
    applied_event_ids: list[str],
    requested_event_ids: Iterable[str] | None,
) -> list[str]:
    by_id = {event.get("event_id") for event in events}
    applied = set(applied_event_ids)
    if requested_event_ids is None:
        return [
            event["event_id"]
            for event in events
            if event["event_id"] not in applied
        ]
    requested = list(dict.fromkeys(requested_event_ids))
    unknown = [event_id for event_id in requested if event_id not in by_id]
    if unknown:
        raise PipelineError(f"unknown event ids: {', '.join(unknown)}")
    return [
        event["event_id"]
        for event in events
        if event["event_id"] in requested and event["event_id"] not in applied
    ]


def recompute_workspace(
    root: str | Path,
    *,
    event_ids: Iterable[str] | None = None,
    resume: bool = False,
    stop_after_batches: int | None = None,
    batch_size: int | None = None,
) -> dict[str, Any]:
    workspace = load_workspace(root)
    paths: PipelinePaths = workspace["paths"]
    state = workspace["state"]
    events = workspace["events"]
    old_ledger = workspace["ledger"]
    effective_batch_size = int(
        batch_size if batch_size is not None else state.get("batch_size", 20)
    )
    if effective_batch_size <= 0:
        raise PipelineError("batch_size must be positive")
    if stop_after_batches is not None and stop_after_batches <= 0:
        raise PipelineError("stop_after_batches must be positive")

    checkpoint_exists = paths.session_checkpoint.exists()
    session: dict[str, Any] | None = None
    skipped_at_start = 0
    generated_this_run = 0

    if checkpoint_exists:
        session = read_json(paths.session_checkpoint)
        if state.get("revision") == session.get("target_revision"):
            paths.session_checkpoint.unlink(missing_ok=True)
            session = None
        elif not resume:
            raise PipelineError(
                "an unfinished recompute checkpoint exists; rerun with --resume"
            )
    elif resume:
        raise PipelineError("--resume was requested but no checkpoint exists")

    if session is not None:
        if session.get("input_digest") != workspace["input_digest"]:
            raise PipelineError("checkpoint input digest does not match current inputs")
        if state.get("revision") != session.get("base_revision"):
            raise PipelineError("checkpoint base revision does not match current state")
        if state.get("applied_event_ids") != list(
            session.get("base_applied_event_ids", [])
        ):
            raise PipelineError("checkpoint event base does not match current state")
        if effective_batch_size != session.get("batch_size"):
            raise PipelineError("checkpoint batch_size does not match this invocation")
        session["run_count"] = _run_count(session) + 1
        skipped_at_start = len(session.get("completed_units", []))
        target_event_ids = list(session["target_event_ids"])
        write_json(paths.session_checkpoint, session)
    else:
        target_event_ids = _selected_event_ids(
            events,
            list(state.get("applied_event_ids", [])),
            event_ids,
        )
        if not target_event_ids:
            report = {
                "schema_version": 1,
                "kind": "incremental_recompute",
                "status": "noop",
                "session_id": None,
                "seed": state.get("seed"),
                "input_digest": state.get("input_digest"),
                "from_revision": state.get("revision"),
                "to_revision": state.get("revision"),
                "applied_event_ids": [],
                "message": "no pending events",
                "closure": {
                    "affected_facilities": [],
                    "facility_to_buildings": {},
                    "affected_buildings": [],
                    "direct_sample_ids": [],
                    "order_induced_sample_ids": [],
                    "closure_sample_ids": [],
                    "regenerated_sample_ids": [],
                    "removed_sample_ids": [],
                },
                "hash_changes": [],
                "commit_batches": [],
                "counts": {
                    "samples_before": len(state.get("samples", [])),
                    "samples_after": len(state.get("samples", [])),
                    "direct_hash_changes": 0,
                    "regenerated_samples": 0,
                    "removed_samples": 0,
                    "order_induced_samples": 0,
                    "unchanged_hashes": len(state.get("samples", [])),
                    "closure_samples": 0,
                    "errors_after": len(state.get("errors", [])),
                },
                "errors": state.get("errors", []),
                "resume": {
                    "run_count": 0,
                    "skipped_committed_batches_at_start": 0,
                    "batches_generated_this_run": 0,
                    "committed_batches_total": 0,
                },
                "batches": build_batch_stats(
                    state.get("samples", []),
                    effective_batch_size,
                    len(
                        {
                            row["facility_id"]
                            for row in old_ledger
                            if row.get("facility_id")
                        }
                    ),
                ),
                "sort_rule": SORT_RULE,
                "hash_schema": HASH_SCHEMA,
                "winner_rule": WINNER_RULE,
            }
            write_json(paths.recompute_report, report)
            return report

        target_tickets_for_plan, target_ledger_for_plan = apply_events(
            workspace["tickets"], old_ledger, events, target_event_ids
        )
        facilities = _affected_facilities(
            events, target_event_ids, target_tickets_for_plan
        )
        fingerprint = _session_fingerprint(
            state,
            target_event_ids,
            workspace["input_digest"],
            effective_batch_size,
        )
        session = {
            "schema_version": 1,
            "session_id": "RS-" + fingerprint[:20],
            "fingerprint": fingerprint,
            "status": "in_progress",
            "base_revision": state.get("revision"),
            "target_revision": int(state.get("revision")) + len(target_event_ids),
            "base_applied_event_ids": list(state.get("applied_event_ids", [])),
            "target_event_ids": target_event_ids,
            "input_digest": workspace["input_digest"],
            "batch_size": effective_batch_size,
            "affected_facilities": facilities,
            "completed_units": [],
            "units": {},
            "run_count": 1,
            "last_commit": None,
        }
        write_json(paths.session_checkpoint, session)

    assert session is not None
    target_tickets, target_ledger = apply_events(
        workspace["tickets"],
        old_ledger,
        events,
        session["target_event_ids"],
    )
    affected = list(session["affected_facilities"])
    for facility_id in affected:
        if facility_id in session["completed_units"]:
            continue
        if generated_this_run and stop_after_batches is not None:
            if generated_this_run >= stop_after_batches:
                break
        unit = _compute_unit(
            facility_id,
            target_tickets,
            target_ledger,
            state["samples"],
        )
        commit_index = len(session["completed_units"])
        session["units"][facility_id] = unit
        session["completed_units"].append(facility_id)
        generated_this_run += 1
        session["last_commit"] = {
            "batch_index": commit_index,
            "facility_id": facility_id,
            "changed_sample_count": len(unit["changed_sample_ids"]),
            "removed_sample_count": len(unit["removed_sample_ids"]),
            "candidate_sample_count": len(unit["candidate_order"]),
        }
        write_json(paths.session_checkpoint, session)
        write_json(
            paths.batch_commit(session["session_id"], commit_index),
            {
                "schema_version": 1,
                "session_id": session["session_id"],
                "batch_index": commit_index,
                "facility_id": facility_id,
                "candidate_sample_ids": unit["candidate_order"],
                "changed_sample_ids": unit["changed_sample_ids"],
                "removed_sample_ids": unit["removed_sample_ids"],
                "commit_payload_hash": sha256_text(canonical_json(unit)),
            },
        )
        _write_progress(paths, session, "in_progress")

        remaining = [
            item for item in affected if item not in session["completed_units"]
        ]
        if stop_after_batches is not None and generated_this_run >= stop_after_batches:
            if remaining:
                _write_progress(paths, session, "interrupted")
                return {
                    "schema_version": 1,
                    "kind": "incremental_recompute",
                    "status": "interrupted",
                    "session_id": session["session_id"],
                    "from_revision": session["base_revision"],
                    "to_revision": session["target_revision"],
                    "committed_batches_total": len(session["completed_units"]),
                    "remaining_units": remaining,
                    "resume_command": "python3 pipeline.py recompute --resume",
                }

    remaining = [
        item for item in affected if item not in session["completed_units"]
    ]
    if remaining:
        raise PipelineError(
            "recompute stopped before all units committed; rerun with --resume"
        )

    return _finalize_recompute(
        paths=paths,
        state=state,
        session=session,
        target_ledger=target_ledger,
        old_ledger=old_ledger,
        batch_size=effective_batch_size,
        skipped_batches_at_start=skipped_at_start,
        generated_this_run=generated_this_run,
    )


def build_current_full(
    root: str | Path,
    *,
    event_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    workspace = load_workspace(root)
    state = workspace["state"]
    selected = (
        list(state.get("applied_event_ids", []))
        if event_ids is None
        else list(event_ids)
    )
    tickets, ledger = apply_events(
        workspace["tickets"], workspace["ledger"], workspace["events"], selected
    )
    result = build_full_samples(tickets, ledger)
    return {
        "tickets": tickets,
        "ledger": ledger,
        "samples": result["samples"],
        "errors": result["errors"],
    }
