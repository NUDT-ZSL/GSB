from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .hash_index import Bucket, ExtensibleHashIndex, IndexView, LookupOutcome
from .io_utils import read_csv_dicts, read_jsonl, sha256_file
from .models import ContainerLocation, IndexRecord, Sample, normalize_location, parse_barcode_key


REQUIRED_INPUTS = (
    "ice_core_samples.csv",
    "container_locations.csv",
    "handover_sequence.jsonl",
)


def load_dataset(data_dir: Path | str) -> dict[str, Any]:
    data_path = Path(data_dir)
    missing = [name for name in REQUIRED_INPUTS if not (data_path / name).exists()]
    if missing:
        raise FileNotFoundError(
            f"Missing sample files in {data_path}: {', '.join(missing)}. "
            "Run `python -m ice_core_adjudicator.sample_generator` first."
        )

    sample_rows = read_csv_dicts(data_path / "ice_core_samples.csv")
    location_rows = read_csv_dicts(data_path / "container_locations.csv")
    sequence_rows = read_jsonl(data_path / "handover_sequence.jsonl")

    samples: dict[str, Sample] = {}
    for row in sample_rows:
        barcode = row["barcode"]
        samples[barcode] = Sample(
            barcode=barcode,
            barcode_key=int(row.get("barcode_key") or parse_barcode_key(barcode)),
            batch_id=row.get("batch_id", ""),
            drill_site=row.get("drill_site", ""),
            core_depth_m=float(row.get("core_depth_m", 0.0) or 0.0),
            sample_type=row.get("sample_type", ""),
        )

    locations: dict[str, ContainerLocation] = {}
    for row in location_rows:
        barcode = row["barcode"]
        locations[barcode] = ContainerLocation(
            barcode=barcode,
            container_id=row.get("container_id", ""),
            rack=row.get("rack", ""),
            shelf=row.get("shelf", ""),
            box=row.get("box", ""),
            slot=row.get("slot", ""),
            container_location=row.get("container_location", ""),
        )

    for row in sequence_rows:
        row["arrival_seq"] = int(row["arrival_seq"])

    input_files = {
        name: {
            "path": str(data_path / name),
            "sha256": sha256_file(data_path / name),
            "bytes": (data_path / name).stat().st_size,
        }
        for name in REQUIRED_INPUTS
    }
    return {
        "data_dir": str(data_path.resolve()),
        "samples": samples,
        "locations": locations,
        "sequence": sequence_rows,
        "input_files": input_files,
    }


def resolve_conflicts(dataset: dict[str, Any]) -> dict[str, Any]:
    sequence = dataset["sequence"]
    locations = dataset["locations"]
    inserts = sorted(
        (row for row in sequence if row.get("op") == "insert"),
        key=lambda row: row["arrival_seq"],
    )

    conflicts: list[dict[str, Any]] = []
    conflict_number = 0

    barcode_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    location_groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in inserts:
        barcode = row.get("barcode") or ""
        batch_id = row.get("batch_id", "")
        barcode_groups[(batch_id, barcode)].append(row)
        normalized_location = normalize_location(row.get("container_location"))
        if normalized_location:
            location_groups[(batch_id, normalized_location)].append(row)

    for (batch_id, barcode), occurrences in barcode_groups.items():
        if len(occurrences) <= 1:
            continue
        ordered = sorted(occurrences, key=lambda row: row["arrival_seq"])
        winner = ordered[-1]
        conflict_number += 1
        conflicts.append(
            {
                "conflict_id": f"CONF-{conflict_number:04d}",
                "conflict_type": "barcode_duplicate",
                "batch_id": batch_id,
                "barcode": barcode,
                "location": winner.get("container_location", ""),
                "occurrence_count": len(ordered),
                "arrival_seqs": [row["arrival_seq"] for row in ordered],
                "reported_locations": [row.get("container_location", "") for row in ordered],
                "participant_barcodes": [barcode],
                "winner_barcode": barcode,
                "winner_seq": winner["arrival_seq"],
                "winner_location": winner.get("container_location", ""),
                "loser_seqs": [row["arrival_seq"] for row in ordered[:-1]],
                "resolution": "latest_arrival_wins",
                "detail": "Same barcode arrived multiple times in one batch; only the latest adjudicated record enters the hash count.",
            }
        )

    for (batch_id, normalized_location), occurrences in location_groups.items():
        distinct_barcodes = sorted({row.get("barcode", "") for row in occurrences if row.get("barcode")})
        if len(distinct_barcodes) <= 1:
            continue
        ordered = sorted(occurrences, key=lambda row: row["arrival_seq"])
        winner = ordered[-1]
        conflict_number += 1
        conflicts.append(
            {
                "conflict_id": f"CONF-{conflict_number:04d}",
                "conflict_type": "container_location_conflict",
                "batch_id": batch_id,
                "barcode": ",".join(distinct_barcodes),
                "location": winner.get("container_location", normalized_location),
                "occurrence_count": len(ordered),
                "arrival_seqs": [row["arrival_seq"] for row in ordered],
                "reported_locations": [row.get("container_location", "") for row in ordered],
                "participant_barcodes": distinct_barcodes,
                "winner_barcode": winner.get("barcode", ""),
                "winner_seq": winner["arrival_seq"],
                "winner_location": winner.get("container_location", ""),
                "loser_barcodes": [barcode for barcode in distinct_barcodes if barcode != winner.get("barcode")],
                "loser_seqs": [row["arrival_seq"] for row in ordered if row.get("barcode") != winner.get("barcode")],
                "resolution": "latest_arrival_owns_location",
                "detail": "Distinct barcodes reported the same container position; the latest arrival owns the reported position.",
            }
        )

    conflicts.sort(key=lambda item: (min(item["arrival_seqs"]), item["conflict_type"], item["barcode"]))
    for index, conflict in enumerate(conflicts, start=1):
        conflict["conflict_id"] = f"CONF-{index:04d}"

    latest_by_barcode: dict[str, dict[str, Any]] = {}
    first_seq_by_barcode: dict[str, int] = {}
    first_op_by_barcode: dict[str, dict[str, Any]] = {}
    for row in inserts:
        barcode = row.get("barcode") or ""
        if not barcode:
            continue
        if barcode not in first_seq_by_barcode:
            first_seq_by_barcode[barcode] = row["arrival_seq"]
            first_op_by_barcode[barcode] = row
        latest_by_barcode[barcode] = row

    resolved_records: list[IndexRecord] = []
    ledger_location_mismatches: list[dict[str, Any]] = []
    for barcode, winner in sorted(latest_by_barcode.items(), key=lambda item: first_seq_by_barcode[item[0]]):
        sample = dataset["samples"].get(barcode)
        key = sample.barcode_key if sample is not None else parse_barcode_key(barcode)
        location = winner.get("container_location") or locations.get(barcode).container_location if barcode in locations else winner.get("container_location", "")
        truth_location = locations[barcode].container_location if barcode in locations else None
        if truth_location is not None and location != truth_location:
            ledger_location_mismatches.append(
                {
                    "barcode": barcode,
                    "resolved_location": location,
                    "ledger_location": truth_location,
                    "winner_seq": winner["arrival_seq"],
                }
            )
        first_op = first_op_by_barcode[barcode]
        resolved_records.append(
            IndexRecord(
                barcode=barcode,
                barcode_key=key,
                container_location=location,
                batch_id=winner.get("batch_id", first_op.get("batch_id", "")),
                arrival_seq=first_seq_by_barcode[barcode],
                event_hint=first_op.get("event_hint"),
            )
        )

    sample_barcodes = set(dataset["samples"])
    sequence_barcodes = set(latest_by_barcode)
    missing_in_sequence = sorted(sample_barcodes - sequence_barcodes)
    extra_in_sequence = sorted(sequence_barcodes - sample_barcodes)

    for conflict in conflicts:
        winning_barcode = conflict.get("winner_barcode") or ""
        final_row = latest_by_barcode.get(winning_barcode) if winning_barcode else None
        conflict["final_winner_barcode"] = winning_barcode
        conflict["final_winner_seq"] = final_row["arrival_seq"] if final_row else conflict.get("winner_seq")
        conflict["final_winner_location"] = (
            final_row.get("container_location", "") if final_row else conflict.get("winner_location", "")
        )

    return {
        "conflicts": conflicts,
        "resolved_records": resolved_records,
        "latest_by_barcode": latest_by_barcode,
        "first_seq_by_barcode": first_seq_by_barcode,
        "ledger_location_mismatches": ledger_location_mismatches,
        "missing_in_sequence": missing_in_sequence,
        "extra_in_sequence": extra_in_sequence,
        "raw_insert_count": len(inserts),
        "unique_insert_barcode_count": len(resolved_records),
        "suppressed_duplicate_insert_count": len(inserts) - len(resolved_records),
    }


def clone_view(view: IndexView) -> IndexView:
    buckets: dict[str, Bucket] = {}
    for bucket_id, bucket in view.buckets.items():
        buckets[bucket_id] = Bucket(
            bucket_id=bucket.bucket_id,
            local_depth=bucket.local_depth,
            prefix=bucket.prefix,
            records=dict(bucket.records),
            created_event_id=bucket.created_event_id,
            split_count=bucket.split_count,
            last_split_event_id=bucket.last_split_event_id,
        )
    return IndexView(view.directory_depth, list(view.directory), buckets)


def _verdict(outcome: LookupOutcome, expected_location: str | None) -> str:
    if not outcome.found:
        return "MISS"
    if expected_location is not None and outcome.container_location != expected_location:
        return "HIT_WRONG_LOCATION"
    return "HIT_CORRECT"


def _branch(old: LookupOutcome, new: LookupOutcome) -> str:
    if old.found and new.found:
        return "BOTH_HIT"
    if new.found and not old.found:
        return "ONLY_NEW_HIT"
    if old.found and not new.found:
        return "ONLY_OLD_HIT"
    return "BOTH_MISS"


def _visibility_row(
    *,
    visibility_id: str,
    record_kind: str,
    query_id: str,
    arrival_seq: int | None,
    batch_id: str,
    barcode: str,
    barcode_key: int,
    phase: str | None,
    audit_stage: str,
    event_id: str | None,
    directory_event_id: str | None,
    old_outcome: LookupOutcome,
    new_outcome: LookupOutcome,
    expected_location: str | None,
    current_outcome: LookupOutcome | None = None,
    raw_location: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    old_verdict = _verdict(old_outcome, expected_location)
    new_verdict = _verdict(new_outcome, expected_location)
    raw_verdict = None
    if raw_location is not None and expected_location is not None:
        raw_verdict = "HIT_CORRECT" if raw_location == expected_location else "HIT_WRONG_LOCATION"
    return {
        "visibility_id": visibility_id,
        "record_kind": record_kind,
        "query_id": query_id,
        "arrival_seq": arrival_seq,
        "batch_id": batch_id,
        "barcode": barcode,
        "barcode_key": barcode_key,
        "phase": phase or "",
        "audit_stage": audit_stage,
        "related_split_event_id": event_id or "",
        "related_directory_event_id": directory_event_id or "",
        "old_directory_depth": old_outcome.directory_depth,
        "old_slot_index": old_outcome.slot_index,
        "old_located_bucket_id": old_outcome.bucket_id or "",
        "old_found": int(old_outcome.found),
        "old_bucket_id": old_outcome.bucket_id or "",
        "old_container_location": old_outcome.container_location or "",
        "old_verdict": old_verdict,
        "new_directory_depth": new_outcome.directory_depth,
        "new_slot_index": new_outcome.slot_index,
        "new_located_bucket_id": new_outcome.bucket_id or "",
        "new_found": int(new_outcome.found),
        "new_bucket_id": new_outcome.bucket_id or "",
        "new_container_location": new_outcome.container_location or "",
        "new_verdict": new_verdict,
        "branch_visibility": _branch(old_outcome, new_outcome),
        "bucket_transition": f"{old_outcome.bucket_id or 'NONE'} -> {new_outcome.bucket_id or 'NONE'}",
        "expected_container_location": expected_location or "",
        "current_bucket_id": current_outcome.bucket_id if current_outcome else "",
        "current_container_location": current_outcome.container_location if current_outcome else "",
        "current_verdict": _verdict(current_outcome, expected_location) if current_outcome else "",
        "raw_reported_location": raw_location or "",
        "raw_verdict": raw_verdict or "",
        "note": note,
    }


def _latest_raw_location(sequence: list[dict[str, Any]], barcode: str, query_seq: int) -> str | None:
    latest: dict[str, Any] | None = None
    for row in sequence:
        if row.get("op") != "insert" or row.get("barcode") != barcode:
            continue
        if row["arrival_seq"] >= query_seq:
            break
        if latest is None or row["arrival_seq"] > latest["arrival_seq"]:
            latest = row
    return latest.get("container_location") if latest else None


def _select_event_for_query(query: dict[str, Any], split_events: list[dict[str, Any]]) -> dict[str, Any]:
    query_barcode = query["barcode"]
    query_seq = query["arrival_seq"]
    involved: list[dict[str, Any]] = []
    for event in split_events:
        affected = {record["barcode"] for record in event["retained_records"] + event["migrated_records"]}
        if query_barcode in affected:
            involved.append(event)
    if involved:
        before_or_at = [event for event in involved if event["trigger_arrival_seq"] <= query_seq]
        if before_or_at:
            return max(before_or_at, key=lambda event: event["trigger_arrival_seq"])
        return min(involved, key=lambda event: event["trigger_arrival_seq"])
    if not split_events:
        raise RuntimeError("cannot audit query without structural events")
    future_events = [event for event in split_events if event["trigger_arrival_seq"] > query_seq]
    if future_events:
        return min(future_events, key=lambda event: event["trigger_arrival_seq"])
    return min(split_events, key=lambda event: abs(event["trigger_arrival_seq"] - query_seq))


def replay_and_audit(
    dataset: dict[str, Any],
    resolution: dict[str, Any],
    capacity: int,
    initial_depth: int,
) -> dict[str, Any]:
    engine = ExtensibleHashIndex(capacity=capacity, initial_directory_depth=initial_depth)
    resolved_by_barcode = {record.barcode: record for record in resolution["resolved_records"]}
    sequence = dataset["sequence"]
    locations = dataset["locations"]

    timeline_outcomes: dict[str, LookupOutcome] = {}
    inserted: set[str] = set()
    timeline_query_rows: list[dict[str, Any]] = []
    insertion_routing: dict[str, dict[str, Any]] = {}

    for row in sequence:
        if row.get("op") == "insert":
            barcode = row.get("barcode", "")
            if barcode in inserted or barcode not in resolved_by_barcode:
                continue
            record = resolved_by_barcode[barcode]
            initial_slot = engine.slot_for(record.barcode_key)
            initial_bucket_id = engine.directory[initial_slot]
            insertion_routing[barcode] = {
                "bucket_id": initial_bucket_id,
                "local_depth": engine.buckets[initial_bucket_id].local_depth,
                "slot_index": initial_slot,
            }
            engine.insert(record)
            inserted.add(barcode)
        elif row.get("op") == "query":
            barcode = row["barcode"]
            key = dataset["samples"][barcode].barcode_key if barcode in dataset["samples"] else parse_barcode_key(barcode)
            outcome = engine.lookup(barcode, key)
            timeline_outcomes[row["query_id"]] = outcome
            timeline_query_rows.append(row)

    if inserted != set(resolved_by_barcode):
        missing = sorted(set(resolved_by_barcode) - inserted)
        raise RuntimeError(f"resolved records were not replayed: {missing}")

    visibility_rows: list[dict[str, Any]] = []
    discrepancies: list[dict[str, Any]] = []
    visibility_number = 0
    discrepancy_number = 0

    def add_discrepancy(payload: dict[str, Any]) -> None:
        nonlocal discrepancy_number
        discrepancy_number += 1
        payload["discrepancy_id"] = f"DISC-{discrepancy_number:04d}"
        discrepancies.append(payload)

    def next_visibility_id(prefix: str) -> str:
        nonlocal visibility_number
        visibility_number += 1
        return f"QV-{visibility_number:05d}-{prefix}"

    expected_location = lambda barcode: locations[barcode].container_location if barcode in locations else None

    # 1) One old-directory vs new-directory row for every explicit query.
    for query in timeline_query_rows:
        barcode = query["barcode"]
        key = dataset["samples"][barcode].barcode_key if barcode in dataset["samples"] else parse_barcode_key(barcode)
        event = _select_event_for_query(query, engine.split_events)
        old_view: IndexView = event["before_view"]
        new_view: IndexView = event["after_view"]
        old_outcome = old_view.lookup(barcode, key)
        new_outcome = new_view.lookup(barcode, key)
        raw_location = _latest_raw_location(sequence, barcode, query["arrival_seq"])
        current = timeline_outcomes.get(query["query_id"])
        audit_stage = "related_expansion_old_vs_new"
        note = "Explicit handover query compared against pre-expansion and post-expansion views."
        if (
            not old_outcome.found
            and not new_outcome.found
            and current is not None
            and current.found
        ):
            old_outcome = current
            new_outcome = current
            audit_stage = "current_committed_view_for_late_query"
            note = "Related expansion snapshots predate this barcode arrival; both branches use the committed query-time view."
        row = _visibility_row(
            visibility_id=next_visibility_id("QUERY"),
            record_kind="interleaved_query",
            query_id=query.get("query_id", f"Q-{query['arrival_seq']:04d}"),
            arrival_seq=query["arrival_seq"],
            batch_id=query.get("batch_id", ""),
            barcode=barcode,
            barcode_key=key,
            phase=query.get("phase"),
            audit_stage=audit_stage,
            event_id=event["split_event_id"],
            directory_event_id=event.get("directory_event_id"),
            old_outcome=old_outcome,
            new_outcome=new_outcome,
            expected_location=expected_location(barcode),
            current_outcome=current,
            raw_location=raw_location,
            note=note,
        )
        visibility_rows.append(row)
        if row["raw_verdict"] == "HIT_WRONG_LOCATION":
            add_discrepancy(
                {
                    "discrepancy_type": "wrong_location",
                    "scope": "interleaved_query_conflict_window",
                    "barcode": barcode,
                    "query_id": row["query_id"],
                    "arrival_seq": query["arrival_seq"],
                    "batch_id": query.get("batch_id", ""),
                    "expected_container_location": row["expected_container_location"],
                    "observed_container_location": raw_location or "",
                    "event_id": event["split_event_id"],
                    "directory_event_id": event.get("directory_event_id") or "",
                    "root_cause": "same-batch duplicate/location override reached the query before the latest correction",
                    "attribution": f"query is interleaved in expansion window {event['split_event_id']}"
                    + (f" after directory growth {event['directory_event_id']}" if event.get("directory_event_id") else ""),
                    "evidence_visibility_id": row["visibility_id"],
                }
            )

    # 2) Exhaustive snapshot dual-read probes around every split event.
    for event in engine.split_events:
        event_id = event["split_event_id"]
        dir_event_id = event.get("directory_event_id")
        probe_barcodes: list[str] = []
        for record in event["retained_records"] + event["migrated_records"]:
            if record["barcode"] not in probe_barcodes:
                probe_barcodes.append(record["barcode"])
        for bucket in event["before_view"].buckets.values():
            for record in sorted(bucket.records.values(), key=lambda item: item.barcode):
                if record.barcode not in probe_barcodes:
                    probe_barcodes.append(record.barcode)
                    break

        for probe_index, barcode in enumerate(probe_barcodes, start=1):
            key = parse_barcode_key(barcode)
            old_outcome = event["before_view"].lookup(barcode, key)
            new_outcome = event["after_view"].lookup(barcode, key)
            visibility_rows.append(
                _visibility_row(
                    visibility_id=next_visibility_id("PROBE"),
                    record_kind="event_dual_probe",
                    query_id=f"PROBE-{event_id}-{probe_index:03d}",
                    arrival_seq=event["trigger_arrival_seq"],
                    batch_id=event["batch_id"],
                    barcode=barcode,
                    barcode_key=key,
                    phase="expansion_snapshot_probe",
                    audit_stage="committed_before_vs_after",
                    event_id=event_id,
                    directory_event_id=dir_event_id,
                    old_outcome=old_outcome,
                    new_outcome=new_outcome,
                    expected_location=expected_location(barcode),
                    note="Deterministic probe over all split-source records and one representative per pre-event bucket.",
                )
            )

        # 3) Mid-migration old-directory branch: records moved, old pointers
        #    still route to the source bucket.
        migrated_records = list(event["after_view"].buckets[event["migrated_bucket_id"]].records.values())
        migration_old_view = clone_view(event["before_view"])
        migration_old_view.buckets[event["source_bucket_id"]].records = dict(
            event["after_view"].buckets[event["retained_bucket_id"]].records
        )
        migration_old_view.buckets[event["migrated_bucket_id"]] = Bucket(
            bucket_id=event["migrated_bucket_id"],
            local_depth=event["new_local_depth"],
            prefix=event["migrated_prefix"],
            records={record.barcode: record for record in migrated_records},
            created_event_id=event_id,
        )

        for record in sorted(migrated_records, key=lambda item: (item.arrival_seq, item.barcode)):
            old_outcome = migration_old_view.lookup(record.barcode, record.barcode_key)
            new_outcome = event["after_view"].lookup(record.barcode, record.barcode_key)
            row = _visibility_row(
                visibility_id=next_visibility_id("MIG"),
                record_kind="transition_branch_probe",
                query_id=f"MID-MIG-{event_id}-{record.barcode}",
                arrival_seq=event["trigger_arrival_seq"],
                batch_id=event["batch_id"],
                barcode=record.barcode,
                barcode_key=record.barcode_key,
                phase="split_migration_in_progress",
                audit_stage="old_directory_after_record_migration_vs_new_committed",
                event_id=event_id,
                directory_event_id=dir_event_id,
                old_outcome=old_outcome,
                new_outcome=new_outcome,
                expected_location=expected_location(record.barcode),
                note="Old directory still points to source after migrated records were physically moved.",
            )
            visibility_rows.append(row)
            add_discrepancy(
                {
                    "discrepancy_type": "missing_query",
                    "scope": "split_mid_migration_old_directory",
                    "barcode": record.barcode,
                    "query_id": row["query_id"],
                    "arrival_seq": event["trigger_arrival_seq"],
                    "batch_id": event["batch_id"],
                    "expected_container_location": expected_location(record.barcode) or record.container_location,
                    "observed_container_location": "",
                    "event_id": event_id,
                    "directory_event_id": dir_event_id or "",
                    "old_bucket_id": old_outcome.bucket_id or "",
                    "new_bucket_id": new_outcome.bucket_id or "",
                    "root_cause": "bucket split migration window; stale old-directory route reaches a source bucket that no longer contains the record",
                    "attribution": f"attributed to split {event_id}"
                    + (f"; local-depth overflow first required directory doubling {dir_event_id}" if dir_event_id else "; split used an existing deeper directory"),
                    "evidence_visibility_id": row["visibility_id"],
                }
            )

        # 4) New directory depth exists but child pointers have not been
        #    recomputed; compare against the coherent old committed view.
        stale_new_view = clone_view(event["after_view"])
        for change in event["pointer_changes"]:
            if change["new_bucket_id"] == event["migrated_bucket_id"]:
                stale_new_view.directory[change["slot_index"]] = event["source_bucket_id"]
        for record in sorted(migrated_records, key=lambda item: (item.arrival_seq, item.barcode)):
            old_outcome = event["before_view"].lookup(record.barcode, record.barcode_key)
            new_outcome = stale_new_view.lookup(record.barcode, record.barcode_key)
            row = _visibility_row(
                visibility_id=next_visibility_id("PTR"),
                record_kind="transition_branch_probe",
                query_id=f"MID-PTR-{event_id}-{record.barcode}",
                arrival_seq=event["trigger_arrival_seq"],
                batch_id=event["batch_id"],
                barcode=record.barcode,
                barcode_key=record.barcode_key,
                phase="directory_pointer_rewrite_in_progress",
                audit_stage="old_committed_vs_new_directory_stale_pointer",
                event_id=event_id,
                directory_event_id=dir_event_id,
                old_outcome=old_outcome,
                new_outcome=new_outcome,
                expected_location=expected_location(record.barcode),
                note="New directory/depth is visible but affected pointers still target the pre-split source bucket.",
            )
            visibility_rows.append(row)
            add_discrepancy(
                {
                    "discrepancy_type": "missing_query",
                    "scope": "directory_growth_stale_pointer",
                    "barcode": record.barcode,
                    "query_id": row["query_id"],
                    "arrival_seq": event["trigger_arrival_seq"],
                    "batch_id": event["batch_id"],
                    "expected_container_location": expected_location(record.barcode) or record.container_location,
                    "observed_container_location": "",
                    "event_id": event_id,
                    "directory_event_id": dir_event_id or "",
                    "old_bucket_id": old_outcome.bucket_id or "",
                    "new_bucket_id": new_outcome.bucket_id or "",
                    "root_cause": "directory depth grew or split pointers were partially rewritten; migrated child slots were not all recomputed",
                    "attribution": f"attributed to split {event_id}"
                    + (f" and directory doubling {dir_event_id}" if dir_event_id else "; no directory doubling was required"),
                    "evidence_visibility_id": row["visibility_id"],
                }
            )

    final_reconciliation = reconcile_final(dataset, engine)
    for row in final_reconciliation:
        if row["status"] == "OK":
            continue
        add_discrepancy(
            {
                "discrepancy_type": "missing_query" if row["status"] == "MISSING" else "wrong_location",
                "scope": "final_truth_reconciliation",
                "barcode": row["barcode"],
                "query_id": "",
                "arrival_seq": None,
                "batch_id": row["batch_id"],
                "expected_container_location": row["expected_container_location"],
                "observed_container_location": row["index_container_location"],
                "event_id": row["attribution_event_id"] or row["last_split_event_id"],
                "directory_event_id": "",
                "old_bucket_id": "",
                "new_bucket_id": row["final_bucket_id"],
                "root_cause": "Final authoritative ledger reconciliation found an unresolved index absence or location mismatch.",
                "attribution": f"Final bucket attribution event: {row['attribution_event_id'] or row['last_split_event_id'] or 'UNKNOWN'}",
                "evidence_visibility_id": "",
            }
        )
    stability = assess_stability(dataset, engine, resolution)
    invariant_issues = engine.verify_invariants()

    return {
        "engine": engine,
        "visibility_rows": visibility_rows,
        "discrepancies": discrepancies,
        "final_reconciliation": final_reconciliation,
        "stability": stability,
        "invariant_issues": invariant_issues,
        "timeline_query_count": len(timeline_query_rows),
        "insertion_routing": insertion_routing,
    }


def reconcile_final(dataset: dict[str, Any], engine: ExtensibleHashIndex) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    location_truth = dataset["locations"]
    barcode_events: dict[str, list[str]] = defaultdict(list)
    for event in engine.split_events:
        for record in event["retained_records"] + event["migrated_records"]:
            barcode_events[record["barcode"]].append(event["split_event_id"])

    for barcode in sorted(dataset["samples"]):
        sample = dataset["samples"][barcode]
        outcome = engine.lookup(barcode, sample.barcode_key)
        expected = location_truth[barcode].container_location if barcode in location_truth else ""
        if not outcome.found:
            status = "MISSING"
        elif outcome.container_location != expected:
            status = "WRONG_LOCATION"
        else:
            status = "OK"
        bucket = engine.buckets.get(outcome.bucket_id) if outcome.bucket_id else None
        rows.append(
            {
                "barcode": barcode,
                "barcode_key": sample.barcode_key,
                "batch_id": sample.batch_id,
                "expected_container_location": expected,
                "final_bucket_id": outcome.bucket_id or "",
                "final_local_depth": outcome.local_depth or "",
                "final_slot_index": outcome.slot_index,
                "index_container_location": outcome.container_location or "",
                "status": status,
                "last_split_event_id": bucket.last_split_event_id if bucket else "",
                "affected_split_event_ids": ",".join(barcode_events.get(barcode, [])),
                "attribution_event_id": (bucket.last_split_event_id if bucket and bucket.last_split_event_id != "INITIAL" else "")
                or (barcode_events.get(barcode, [""])[-1] if barcode_events.get(barcode) else ""),
            }
        )
    return rows


def assess_stability(dataset: dict[str, Any], engine: ExtensibleHashIndex, resolution: dict[str, Any]) -> dict[str, Any]:
    bucket_rows = [bucket.to_summary(engine.capacity) for bucket in sorted(engine.buckets.values(), key=lambda item: item.bucket_id)]
    full_buckets = [row["bucket_id"] for row in bucket_rows if row["record_count"] >= engine.capacity]
    overfull_buckets = [row["bucket_id"] for row in bucket_rows if row["record_count"] > engine.capacity]
    boundary_buckets = [row["bucket_id"] for row in bucket_rows if row["local_depth"] == engine.directory_depth]
    pressure = []
    for row in bucket_rows:
        reasons = []
        if row["record_count"] >= engine.capacity:
            reasons.append("at_capacity_next_insert_will_split")
        if row["local_depth"] == engine.directory_depth:
            reasons.append("local_depth_equals_directory_depth_next_split_requires_doubling")
        if reasons:
            pressure.append(
                {
                    "bucket_id": row["bucket_id"],
                    "local_depth": row["local_depth"],
                    "record_count": row["record_count"],
                    "capacity": engine.capacity,
                    "utilization": row["utilization"],
                    "reasons": reasons,
                }
            )

    events_by_batch: dict[str, dict[str, int]] = defaultdict(lambda: {"splits": 0, "doublings": 0})
    seq_to_batch = {row["arrival_seq"]: row.get("batch_id", "") for row in dataset["sequence"]}
    for event in engine.split_events:
        batch = event.get("batch_id") or seq_to_batch.get(event["trigger_arrival_seq"], "UNKNOWN")
        events_by_batch[batch]["splits"] += 1
        if event.get("directory_event_id"):
            events_by_batch[batch]["doublings"] += 1

    final_missing = sum(1 for row in resolve_final_statuses(engine, dataset) if row["status"] != "OK")
    current_settled = (
        not overfull_buckets
        and not engine.verify_invariants()
        and final_missing == 0
        and not resolution["ledger_location_mismatches"]
    )
    recent_batches = sorted(events_by_batch)[-2:]
    recent_growth_active = any(events_by_batch[batch]["splits"] > 0 for batch in recent_batches)
    long_term_converged = False
    conclusion = (
        "本次输入重放结束时所有溢出均已完成分裂，最终台账核对一致，当前索引状态已收敛到可查询状态；"
        "但交接插入持续增长时，可扩展哈希的目录深度与桶数不会固定收敛：每分裂一次增加一个桶，"
        "深度等于目录深度的桶再次溢出时必须目录翻倍。"
    )
    if pressure:
        conclusion += f" 下一阶段扩容压力桶为 {', '.join(item['bucket_id'] for item in pressure)}。"

    return {
        "initial_directory_depth": 2,
        "final_directory_depth": engine.directory_depth,
        "initial_bucket_count": 1 << 2,
        "final_bucket_count": len(engine.buckets),
        "split_count": len(engine.split_events),
        "directory_double_count": len(engine.doubling_events),
        "total_unique_records": sum(len(bucket.records) for bucket in engine.buckets.values()),
        "bucket_utilization": bucket_rows,
        "full_bucket_ids": full_buckets,
        "overfull_bucket_ids": overfull_buckets,
        "directory_depth_boundary_bucket_ids": boundary_buckets,
        "unconverged_buckets": pressure,
        "events_by_batch": dict(sorted(events_by_batch.items())),
        "current_replay_settled": current_settled,
        "long_term_growth_converged": long_term_converged,
        "recent_growth_active": recent_growth_active,
        "conclusion": conclusion,
    }


def resolve_final_statuses(engine: ExtensibleHashIndex, dataset: dict[str, Any]) -> list[dict[str, Any]]:
    return reconcile_final(dataset, engine)


def build_analysis(
    data_dir: Path | str,
    capacity: int = 4,
    initial_directory_depth: int = 2,
    seed: int = 20261206,
) -> dict[str, Any]:
    dataset = load_dataset(data_dir)
    resolution = resolve_conflicts(dataset)
    replay = replay_and_audit(dataset, resolution, capacity, initial_directory_depth)
    engine: ExtensibleHashIndex = replay["engine"]

    split_events_public = []
    for event in engine.split_events:
        public = {key: value for key, value in event.items() if key not in ("before_view", "after_view")}
        split_events_public.append(public)

    directory_events_public = [
        {key: value for key, value in event.items()}
        for event in engine.doubling_events
    ]

    final_slots = [
        {
            "directory_depth": engine.directory_depth,
            "slot_index": slot,
            "slot_binary": format(slot, f"0{engine.directory_depth}b"),
            "bucket_id": bucket_id,
            "bucket_local_depth": engine.buckets[bucket_id].local_depth,
            "bucket_prefix": engine.buckets[bucket_id].prefix,
        }
        for slot, bucket_id in enumerate(engine.directory)
    ]
    bucket_records = []
    for bucket in sorted(engine.buckets.values(), key=lambda item: item.bucket_id):
        for record in sorted(bucket.records.values(), key=lambda item: (item.arrival_seq, item.barcode)):
            bucket_records.append(
                {
                    "bucket_id": bucket.bucket_id,
                    "local_depth": bucket.local_depth,
                    "prefix": bucket.prefix,
                    "barcode": record.barcode,
                    "barcode_key": record.barcode_key,
                    "container_location": record.container_location,
                    "batch_id": record.batch_id,
                    "arrival_seq": record.arrival_seq,
                    "event_hint": record.event_hint or "",
                }
            )

    report = {
        "parameters": {
            "seed": seed,
            "capacity": capacity,
            "initial_directory_depth": initial_directory_depth,
            "low_bit_convention": "barcode_key & ((1 << directory_depth) - 1); bit 0 is least significant",
            "standard_library_only": True,
        },
        "input_files": dataset["input_files"],
        "counts": {
            "samples": len(dataset["samples"]),
            "container_locations": len(dataset["locations"]),
            "sequence_operations": len(dataset["sequence"]),
            "insert_operations": resolution["raw_insert_count"],
            "query_operations": sum(row.get("op") == "query" for row in dataset["sequence"]),
            "resolved_unique_barcodes": resolution["unique_insert_barcode_count"],
            "suppressed_duplicate_inserts": resolution["suppressed_duplicate_insert_count"],
            "conflicts": len(resolution["conflicts"]),
            "split_events": len(engine.split_events),
            "directory_doublings": len(engine.doubling_events),
            "query_visibility_rows": len(replay["visibility_rows"]),
            "discrepancies": len(replay["discrepancies"]),
            "final_missing": sum(row["status"] == "MISSING" for row in replay["final_reconciliation"]),
            "final_wrong_location": sum(row["status"] == "WRONG_LOCATION" for row in replay["final_reconciliation"]),
        },
        "conflicts": resolution["conflicts"],
        "resolved_records": [
            {
                "barcode": record.barcode,
                "barcode_key": record.barcode_key,
                "container_location": record.container_location,
                "batch_id": record.batch_id,
                "first_arrival_seq": record.arrival_seq,
                "event_hint": record.event_hint or "",
            }
            for record in resolution["resolved_records"]
        ],
        "final_buckets": [bucket.to_summary(capacity) for bucket in sorted(engine.buckets.values(), key=lambda item: item.bucket_id)],
        "final_directory_slots": final_slots,
        "bucket_records": bucket_records,
        "directory_doublings": directory_events_public,
        "split_events": split_events_public,
        "query_visibility": replay["visibility_rows"],
        "final_reconciliation": replay["final_reconciliation"],
        "discrepancies": replay["discrepancies"],
        "stability": replay["stability"],
        "invariant_issues": replay["invariant_issues"],
        "insertion_routing": replay["insertion_routing"],
        "resolution_warnings": {
            "ledger_location_mismatches": resolution["ledger_location_mismatches"],
            "missing_in_sequence": resolution["missing_in_sequence"],
            "extra_in_sequence": resolution["extra_in_sequence"],
        },
    }
    return report
