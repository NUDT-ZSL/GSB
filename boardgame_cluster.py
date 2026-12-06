#!/usr/bin/env python3
import sqlite3
import argparse
import json
import random
import os


SCHEMA_VERSION = 1
DEFAULT_PAGE_CAPACITY = 8
DEFAULT_SEED = 20261207
CLUSTER_SORT_DESCRIPTION = "session_id ASC, logical_time ASC, event_seq ASC"

EVENT_TYPES = [
    "draw_card",
    "move_piece",
    "resolve_rule",
    "score_update",
    "trade_offer",
    "turn_end",
]
ACTION_RESULTS = ["success", "blocked", "penalty", "bonus", "redirected"]


def ensure_dir(path):
    if path:
        os.makedirs(path, exist_ok=True)


def load_json(path):
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path, data):
    parent = os.path.dirname(path)
    ensure_dir(parent)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def resolve_path(base_dir, path):
    if os.path.isabs(path):
        return path
    return os.path.join(base_dir, path)


def json_pointer(file_name, collection, index):
    return f"{file_name}#/{collection}/{index}"


def is_int(value):
    return isinstance(value, int) and not isinstance(value, bool)


def is_scalar_text(value):
    return isinstance(value, str) or (is_int(value) and value >= 0)


def db_scalar(value):
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def event_uid(session_id, event_seq):
    return f"{session_id}|{event_seq}"


def cluster_key(event):
    return [event["session_id"], event["logical_time"], event["event_seq"]]


def cluster_order_key(event):
    return (event["session_id"], event["logical_time"], event["event_seq"])


def event_view(event):
    return {
        "event_seq": event["event_seq"],
        "event_type": event["event_type"],
        "action_result": event["action_result"],
        "player": event["player"],
        "logical_time": event["logical_time"],
        "session_id": event["session_id"],
        "page_no": event.get("page_no"),
        "slot": event.get("slot"),
        "arrival_seq": event.get("arrival_seq"),
        "event_uid": event.get("event_uid"),
        "cluster_key": cluster_key(event),
    }


def page_slot_entry(event):
    return {
        "slot": event["slot"],
        "event_uid": event["event_uid"],
        "session_id": event["session_id"],
        "logical_time": event["logical_time"],
        "event_seq": event["event_seq"],
        "event_type": event["event_type"],
        "action_result": event["action_result"],
        "player": event["player"],
        "arrival_seq": event.get("arrival_seq"),
    }


def page_uids(page):
    return [slot["event_uid"] for slot in page.get("slots", [])]


def build_pages(ordered_events, capacity):
    events = []
    for index, source in enumerate(ordered_events):
        event = dict(source)
        if "event_uid" not in event:
            event["event_uid"] = event_uid(event["session_id"], event["event_seq"])
        event["page_no"] = index // capacity + 1
        event["slot"] = index % capacity + 1
        event["cluster_key"] = cluster_key(event)
        events.append(event)

    page_count = (len(events) + capacity - 1) // capacity if events else 0
    pages = []
    for page_index in range(page_count):
        chunk = events[page_index * capacity:(page_index + 1) * capacity]
        session_ids = sorted({event["session_id"] for event in chunk})
        seq_values = [event["event_seq"] for event in chunk]
        session_ranges = {}
        for session_id in session_ids:
            session_events = [event for event in chunk if event["session_id"] == session_id]
            session_ranges[session_id] = {
                "event_seq_min": min(event["event_seq"] for event in session_events),
                "event_seq_max": max(event["event_seq"] for event in session_events),
                "event_seq_values": sorted(event["event_seq"] for event in session_events),
                "event_count": len(session_events),
            }
        pages.append({
            "page_no": page_index + 1,
            "capacity": capacity,
            "event_count": len(chunk),
            "session_ids": session_ids,
            "event_seq_range": {
                "min": min(seq_values) if seq_values else None,
                "max": max(seq_values) if seq_values else None,
            },
            "session_event_seq_ranges": session_ranges,
            "slots": [page_slot_entry(event) for event in chunk],
        })

    mapping = []
    for event in events:
        mapping.append({
            "event_uid": event["event_uid"],
            "session_id": event["session_id"],
            "logical_time": event["logical_time"],
            "event_seq": event["event_seq"],
            "cluster_key": event["cluster_key"],
            "page_no": event["page_no"],
            "slot": event["slot"],
            "arrival_seq": event.get("arrival_seq"),
        })
    mapping.sort(key=lambda item: (item["page_no"], item["slot"]))

    return {
        "events": events,
        "pages": pages,
        "mapping": mapping,
        "page_count": page_count,
        "event_count": len(events),
    }


def cluster_layout(events, capacity, sessions, applied_batches=None, revision=1):
    ordered = sorted(events, key=lambda event: (
        event["session_id"],
        event["logical_time"],
        event["event_seq"],
    ))
    packed = build_pages(ordered, capacity)
    layout = {
        "schema_version": SCHEMA_VERSION,
        "layout_kind": "session_time_clustered",
        "revision": revision,
        "page_capacity": capacity,
        "event_count": packed["event_count"],
        "page_count": packed["page_count"],
        "cluster_key_model": {
            "fields": ["session_id", "logical_time", "event_seq"],
            "sort_order": CLUSTER_SORT_DESCRIPTION,
            "session_partition": "session_id",
            "time_axis": "logical_time",
            "tie_breaker": "event_seq",
        },
        "sessions": sessions,
        "applied_batches": applied_batches or [],
        "events": packed["events"],
        "pages": packed["pages"],
        "mapping": packed["mapping"],
    }
    return layout


def arrival_layout(events, capacity):
    ordered = sorted(events, key=lambda event: (
        event.get("arrival_seq") if is_int(event.get("arrival_seq")) else 10 ** 12,
        event["session_id"],
        event["logical_time"],
        event["event_seq"],
    ))
    return build_pages(ordered, capacity)


def layout_integrity(layout):
    capacity = layout["page_capacity"]
    events = layout["events"]
    uids = [event["event_uid"] for event in events]
    page_slots = []
    pages_ok = True
    for page in layout["pages"]:
        slots = [slot["slot"] for slot in page["slots"]]
        page_slots.extend([(page["page_no"], slot) for slot in slots])
        expected_slots = list(range(1, page["event_count"] + 1))
        if slots != expected_slots:
            pages_ok = False
        if page["event_count"] > capacity:
            pages_ok = False
        if sorted(page["session_ids"]) != page["session_ids"]:
            pages_ok = False
        if not page.get("event_seq_range") or not page.get("session_event_seq_ranges"):
            pages_ok = False
    mapping_uids = [item["event_uid"] for item in layout["mapping"]]
    duplicate_uids = sorted({uid for uid in uids if uids.count(uid) > 1})
    duplicate_slot_pairs = sorted({
        pair for pair in page_slots if page_slots.count(pair) > 1
    })
    expected_page_count = (len(events) + capacity - 1) // capacity if events else 0
    mapping_locations = [
        (item["event_uid"], item["page_no"], item["slot"]) for item in layout["mapping"]
    ]
    event_locations = [
        (event["event_uid"], event["page_no"], event["slot"]) for event in events
    ]
    mapping_order_match = sorted(mapping_locations) == sorted(event_locations)
    return {
        "accepted_event_count": len(events),
        "layout_event_count": layout["event_count"],
        "mapping_entry_count": len(layout["mapping"]),
        "unique_event_uid_count": len(set(uids)),
        "all_events_mapped_once": (
            len(uids) == len(set(uids))
            and len(mapping_uids) == len(uids)
            and sorted(mapping_uids) == sorted(uids)
        ),
        "slot_positions_unique": len(page_slots) == len(set(page_slots)),
        "pages_have_contiguous_unique_slots": pages_ok,
        "page_count_matches_fixed_capacity": layout["page_count"] == expected_page_count,
        "mapping_and_event_locations_match": mapping_order_match,
        "duplicate_event_uids": duplicate_uids,
        "duplicate_page_slot_pairs": duplicate_slot_pairs,
    }


def session_page_metrics(layout, session_id):
    page_numbers = sorted({
        event["page_no"] for event in layout["events"]
        if event["session_id"] == session_id
    })
    if not page_numbers:
        return {
            "pages": [],
            "page_count": 0,
            "span": 0,
            "first_page": None,
            "last_page": None,
        }
    return {
        "pages": page_numbers,
        "page_count": len(page_numbers),
        "span": page_numbers[-1] - page_numbers[0],
        "first_page": page_numbers[0],
        "last_page": page_numbers[-1],
    }


def session_logical_order(events, session_id):
    session_events = sorted(
        [event for event in events if event["session_id"] == session_id],
        key=lambda event: (event["logical_time"], event["event_seq"]),
    )
    return [
        {
            "event_seq": event["event_seq"],
            "logical_time": event["logical_time"],
        }
        for event in session_events
    ]


def stable_prefix_count(old_layout, new_layout):
    common_pages = min(old_layout["page_count"], new_layout["page_count"])
    count = 0
    for page_index in range(common_pages):
        if page_uids(old_layout["pages"][page_index]) != page_uids(new_layout["pages"][page_index]):
            break
        count += 1
    return count


def stable_suffix_count(old_layout, new_layout, prefix_count):
    common_pages = min(old_layout["page_count"], new_layout["page_count"])
    if common_pages == 0:
        return 0
    suffix = 0
    while suffix < common_pages - prefix_count:
        old_page = old_layout["pages"][old_layout["page_count"] - 1 - suffix]
        new_page = new_layout["pages"][new_layout["page_count"] - 1 - suffix]
        if old_page["page_no"] != new_page["page_no"]:
            break
        if page_uids(old_page) != page_uids(new_page):
            break
        suffix += 1
    return suffix


def make_session_specs():
    return [
        {
            "session_id": "S01",
            "table_id": "T-A",
            "composition": "two_table_alternating",
            "pair_id": "PAIR-AB",
            "player_count": 4,
            "rule_pack": "core-rules-v2",
            "logical_start": 100,
            "event_count": 20,
        },
        {
            "session_id": "S02",
            "table_id": "T-B",
            "composition": "two_table_alternating",
            "pair_id": "PAIR-AB",
            "player_count": 4,
            "rule_pack": "core-rules-v2",
            "logical_start": 101,
            "event_count": 20,
        },
        {
            "session_id": "S03",
            "table_id": "T-C",
            "composition": "single_table_continuous",
            "pair_id": "SOLO-C",
            "player_count": 3,
            "rule_pack": "core-rules-v2",
            "logical_start": 200,
            "event_count": 12,
        },
    ]


def make_raw_session(spec):
    return {
        "session_id": spec["session_id"],
        "table_id": spec["table_id"],
        "composition": spec["composition"],
        "pair_id": spec["pair_id"],
        "player_count": spec["player_count"],
        "rule_pack": spec["rule_pack"],
        "logical_start": spec["logical_start"],
        "planned_event_count": spec["event_count"],
    }


def make_raw_events(spec, rng):
    events = []
    logical_time = spec["logical_start"]
    for event_seq in range(1, spec["event_count"] + 1):
        if event_seq > 1:
            logical_time += rng.randint(1, 3)
        events.append({
            "session_id": spec["session_id"],
            "logical_time": logical_time,
            "event_seq": event_seq,
            "event_type": rng.choice(EVENT_TYPES),
            "action_result": rng.choice(ACTION_RESULTS),
            "player": f"P{rng.randint(1, spec['player_count'])}",
        })
    return events


def assign_arrival(events):
    for arrival_seq, event in enumerate(events, start=1):
        event["arrival_seq"] = arrival_seq
    return events


def build_initial_baselines(events, sessions, capacity):
    clustered = cluster_layout(events, capacity, [])
    arrival = arrival_layout(events, capacity)
    baselines = {}
    for session in sessions:
        session_id = session["session_id"]
        clustered_metrics = session_page_metrics({"events": clustered["events"]}, session_id)
        arrival_metrics = session_page_metrics({"events": arrival["events"]}, session_id)
        session_events = sorted(
            [event for event in events if event["session_id"] == session_id],
            key=lambda event: (event["logical_time"], event["event_seq"]),
        )
        baselines[session_id] = {
            "composition": session["composition"],
            "event_seq_set": sorted(event["event_seq"] for event in session_events),
            "event_seq_count": len(session_events),
            "logical_order": [
                {
                    "event_seq": event["event_seq"],
                    "logical_time": event["logical_time"],
                }
                for event in session_events
            ],
            "arrival_order": sorted(event["event_seq"] for event in session_events),
            "expected_clustered_pages": clustered_metrics["pages"],
            "expected_clustered_page_count": clustered_metrics["page_count"],
            "expected_clustered_page_span": clustered_metrics["span"],
            "arrival_pages": arrival_metrics["pages"],
            "arrival_page_count": arrival_metrics["page_count"],
            "arrival_page_span": arrival_metrics["span"],
            "expected_page_count_reduction": (
                arrival_metrics["page_count"] - clustered_metrics["page_count"]
            ),
        }
    return baselines, clustered, arrival


def generate_sample(seed, capacity, out_dir):
    ensure_dir(out_dir)
    rng = random.Random(seed)
    specs = make_session_specs()
    sessions = [make_raw_session(spec) for spec in specs]
    per_session = {
        spec["session_id"]: make_raw_events(spec, rng)
        for spec in specs
    }

    initial_stream = []
    for index in range(specs[0]["event_count"]):
        initial_stream.append(per_session["S01"][index])
        initial_stream.append(per_session["S02"][index])
    initial_stream.extend(per_session["S03"])
    assign_arrival(initial_stream)

    baselines, clustered, arrival = build_initial_baselines(
        initial_stream, sessions, capacity
    )
    compositions = sorted({session["composition"] for session in sessions})
    expected_page_count = clustered["page_count"]

    sessions_doc = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "page_capacity": capacity,
        "sessions": sessions,
        "composition_coverage": compositions,
    }
    events_doc = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "events": initial_stream,
    }
    manifest = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "page_capacity": capacity,
        "deterministic": True,
        "cluster_key_fields": ["session_id", "logical_time", "event_seq"],
        "session_count": len(sessions),
        "event_count": len(initial_stream),
        "page_count_basis": expected_page_count,
        "composition_coverage": compositions,
        "required_compositions": [
            "two_table_alternating",
            "single_table_continuous",
        ],
        "baselines": baselines,
    }

    append_rng = random.Random(seed * 1009 + 17)
    append_spec_s03 = {
        "session_id": "S03",
        "table_id": "T-C",
        "composition": "single_table_continuous",
        "pair_id": "SOLO-C",
        "player_count": 3,
        "rule_pack": "core-rules-v2",
        "logical_start": per_session["S03"][-1]["logical_time"],
        "event_count": 10,
    }
    append_events_s03 = make_raw_events(append_spec_s03, append_rng)
    for event in append_events_s03:
        event["event_seq"] = per_session["S03"][-1]["event_seq"] + event["event_seq"]

    s04_spec = {
        "session_id": "S04",
        "table_id": "T-D",
        "composition": "single_table_continuous",
        "pair_id": "SOLO-D",
        "player_count": 2,
        "rule_pack": "core-rules-v2",
        "logical_start": 400,
        "event_count": 6,
    }
    append_events_s04 = make_raw_events(s04_spec, append_rng)
    s04_session = make_raw_session(s04_spec)

    append_stream = []
    for index in range(s04_spec["event_count"]):
        append_stream.append(append_events_s03[index])
        append_stream.append(append_events_s04[index])
    append_stream.extend(append_events_s03[s04_spec["event_count"]:])
    assign_arrival(append_stream)
    base_arrival = len(initial_stream)
    for event in append_stream:
        event["arrival_seq"] += base_arrival

    combined_events = [dict(event) for event in initial_stream]
    combined_events.extend(dict(event) for event in append_stream)
    combined_layout = cluster_layout(combined_events, capacity, [])
    old_prefix = stable_prefix_count(clustered, combined_layout)
    old_suffix = stable_suffix_count(clustered, combined_layout, old_prefix)
    rebuilt_pages = list(
        range(old_prefix + 1, combined_layout["page_count"] - old_suffix + 1)
    )
    unchanged_pages = list(range(1, old_prefix + 1)) + list(
        range(combined_layout["page_count"] - old_suffix + 1, combined_layout["page_count"] + 1)
    )

    combined_sessions = sessions + [s04_session]
    combined_baselines = {}
    for session_id in ["S03", "S04"]:
        metrics = session_page_metrics({"events": combined_layout["events"]}, session_id)
        combined_baselines[session_id] = {
            "logical_order": session_logical_order(combined_events, session_id),
            "event_seq_set": sorted(
                event["event_seq"] for event in combined_events
                if event["session_id"] == session_id
            ),
            "expected_clustered_pages": metrics["pages"],
            "expected_clustered_page_count": metrics["page_count"],
            "expected_clustered_page_span": metrics["span"],
        }

    batch_id = f"batch-{seed}-01"
    batch_manifest = {
        "batch_id": batch_id,
        "new_event_count": len(append_stream),
        "new_session_ids": [s04_session["session_id"]],
        "expected_affected_sessions": ["S03", "S04"],
        "old_page_count": clustered["page_count"],
        "full_new_page_count": combined_layout["page_count"],
        "expected_unchanged_pages": unchanged_pages,
        "expected_rebuilt_pages": rebuilt_pages,
        "baselines": combined_baselines,
    }
    append_bundle = {
        "schema_version": SCHEMA_VERSION,
        "seed": seed,
        "page_capacity": capacity,
        "batch_id": batch_id,
        "sessions": [s04_session],
        "events": append_stream,
        "batch_manifest": batch_manifest,
    }
    manifest["append_batch"] = batch_manifest

    write_json(os.path.join(out_dir, "sessions.json"), sessions_doc)
    write_json(os.path.join(out_dir, "events.json"), events_doc)
    write_json(os.path.join(out_dir, "generation_manifest.json"), manifest)
    write_json(os.path.join(out_dir, "append_bundle.json"), append_bundle)
    write_json(os.path.join(out_dir, "events_append.json"), {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "seed": seed,
        "events": append_stream,
    })
    write_json(os.path.join(out_dir, "sessions_append.json"), {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "seed": seed,
        "sessions": [s04_session],
    })

    summary = {
        "command": "generate",
        "out_dir": out_dir,
        "seed": seed,
        "page_capacity": capacity,
        "session_count": len(sessions),
        "event_count": len(initial_stream),
        "page_count_basis": expected_page_count,
        "composition_coverage": compositions,
        "append_event_count": len(append_stream),
        "append_batch_id": batch_id,
        "artifacts": [
            "sessions.json",
            "events.json",
            "generation_manifest.json",
            "append_bundle.json",
            "events_append.json",
            "sessions_append.json",
        ],
    }
    summary["output_path"] = os.path.join(out_dir, "generate_result.json")
    write_json(summary["output_path"], summary)
    return summary


def wrap_session_entries(file_name, session_doc):
    entries = []
    for index, session in enumerate(session_doc.get("sessions", [])):
        entries.append({
            "record": session,
            "source_file": file_name,
            "source_index": index,
            "pointer": json_pointer(file_name, "sessions", index),
        })
    return entries


def wrap_event_entries(file_name, event_doc):
    entries = []
    for index, event in enumerate(event_doc.get("events", [])):
        entries.append({
            "record": event,
            "source_file": file_name,
            "source_index": index,
            "pointer": json_pointer(file_name, "events", index),
        })
    return entries


def make_error(error_number, rule, message, entry, extra=None):
    raw = entry["record"]
    error = {
        "error_id": f"ERR-{error_number:03d}",
        "rule": rule,
        "message": message,
        "record_position": entry["pointer"],
        "original_position": {
            "file": entry["source_file"],
            "json_pointer": entry["pointer"],
            "index": entry["source_index"],
        },
        "arrival_seq": raw.get("arrival_seq"),
        "session_id": raw.get("session_id"),
        "logical_time": raw.get("logical_time"),
        "event_seq": raw.get("event_seq"),
        "excluded_from_clusters": True,
        "record": raw,
    }
    if extra:
        error.update(extra)
    return error


def normalize_sessions(entries, existing_sessions=None):
    existing_sessions = existing_sessions or {}
    sessions_by_id = {}
    seen_positions = {}
    errors = []
    for session_id, session in existing_sessions.items():
        sessions_by_id[session_id] = dict(session)
        seen_positions[session_id] = session.get("source_record_position", "layout.json")

    for entry in entries:
        raw = entry["record"]
        session_id = raw.get("session_id") if isinstance(raw, dict) else None
        if not isinstance(raw, dict) or not isinstance(session_id, str) or not session_id:
            errors.append(make_error(
                len(errors) + 1,
                "invalid_session_schema",
                "会话记录缺少有效的 session_id",
                entry,
            ))
            continue
        if session_id in seen_positions:
            errors.append(make_error(
                len(errors) + 1,
                "duplicate_session_id",
                f"会话编号 {session_id} 重复，首条位置为 {seen_positions[session_id]}",
                entry,
                {"duplicate_of": seen_positions[session_id]},
            ))
            continue
        normalized = dict(raw)
        normalized["session_id"] = session_id
        normalized["source_record_position"] = entry["pointer"]
        normalized["field_sources"] = {
            "session_id": {
                "value": session_id,
                "source": entry["pointer"],
                "cluster_role": "session_partition",
            },
            "table_id": {
                "value": normalized.get("table_id"),
                "source": f"{entry['pointer']}/table_id",
                "cluster_role": "session_metadata",
            },
        }
        sessions_by_id[session_id] = normalized
        seen_positions[session_id] = entry["pointer"]
    return sessions_by_id, errors


def validate_event_schema(raw):
    issues = []
    if not isinstance(raw, dict):
        return ["record_not_object"]
    if not isinstance(raw.get("session_id"), str) or not raw.get("session_id"):
        issues.append("session_id")
    if not is_int(raw.get("logical_time")):
        issues.append("logical_time")
    if not is_int(raw.get("event_seq")) or raw.get("event_seq") < 1:
        issues.append("event_seq")
    if not isinstance(raw.get("event_type"), str) or not raw.get("event_type"):
        issues.append("event_type")
    if not is_scalar_text(raw.get("action_result")):
        issues.append("action_result")
    if not is_scalar_text(raw.get("player")):
        issues.append("player")
    if not is_int(raw.get("arrival_seq")) or raw.get("arrival_seq") < 1:
        issues.append("arrival_seq")
    return issues


def enrich_event(raw, entry, session):
    session_id = raw["session_id"]
    event = {
        "event_uid": event_uid(session_id, raw["event_seq"]),
        "session_id": session_id,
        "logical_time": raw["logical_time"],
        "event_seq": raw["event_seq"],
        "event_type": raw["event_type"],
        "action_result": raw["action_result"],
        "player": raw["player"],
        "arrival_seq": raw["arrival_seq"],
        "cluster_key": [session_id, raw["logical_time"], raw["event_seq"]],
        "source_record_position": entry["pointer"],
        "session_source_record_position": session.get("source_record_position"),
        "field_sources": {
            "session_id": {
                "value": session_id,
                "source": entry["pointer"],
                "cluster_role": "session_partition",
            },
            "logical_time": {
                "value": raw["logical_time"],
                "source": f"{entry['pointer']}/logical_time",
                "cluster_role": "time_axis",
            },
            "event_seq": {
                "value": raw["event_seq"],
                "source": f"{entry['pointer']}/event_seq",
                "cluster_role": "tie_breaker",
            },
            "event_type": {
                "value": raw["event_type"],
                "source": f"{entry['pointer']}/event_type",
                "cluster_role": "payload",
            },
            "action_result": {
                "value": raw["action_result"],
                "source": f"{entry['pointer']}/action_result",
                "cluster_role": "payload",
            },
            "player": {
                "value": raw["player"],
                "source": f"{entry['pointer']}/player",
                "cluster_role": "payload",
            },
            "arrival_seq": {
                "value": raw["arrival_seq"],
                "source": f"{entry['pointer']}/arrival_seq",
                "cluster_role": "trace_only",
            },
            "table_id": {
                "value": session.get("table_id"),
                "source": session.get("source_record_position"),
                "cluster_role": "session_metadata",
            },
            "cluster_key": {
                "value": [session_id, raw["logical_time"], raw["event_seq"]],
                "source": (
                    "derived from events session_id + logical_time + event_seq"
                ),
                "cluster_role": "unified_ordering",
            },
            "event_uid": {
                "value": event_uid(session_id, raw["event_seq"]),
                "source": "derived from session_id + event_seq",
                "cluster_role": "identity",
            },
        },
    }
    return event


def previous_event_state(events):
    seen_seq = {}
    last_time = {}
    seen_arrival = set()
    ordered = sorted(
        events,
        key=lambda event: (
            event.get("arrival_seq") if is_int(event.get("arrival_seq")) else 10 ** 12,
            event["session_id"],
            event["event_seq"],
        ),
    )
    for event in ordered:
        key = (event["session_id"], event["event_seq"])
        if key not in seen_seq:
            seen_seq[key] = event.get("source_record_position", event.get("event_uid"))
        last_time[event["session_id"]] = event["logical_time"]
        if is_int(event.get("arrival_seq")):
            seen_arrival.add(event["arrival_seq"])
    max_arrival = max(seen_arrival) if seen_arrival else 0
    return {
        "seen_seq": seen_seq,
        "last_time": last_time,
        "seen_arrival": seen_arrival,
        "max_arrival": max_arrival,
    }


def normalize_events(entries, sessions_by_id, previous_state=None):
    state = previous_state or {
        "seen_seq": {},
        "last_time": {},
        "seen_arrival": set(),
        "max_arrival": 0,
    }
    seen_seq = dict(state["seen_seq"])
    last_time = dict(state["last_time"])
    seen_arrival = set(state["seen_arrival"])
    accepted = []
    errors = []

    ordered_entries = sorted(
        entries,
        key=lambda entry: (
            entry["record"].get("arrival_seq")
            if isinstance(entry["record"], dict) and is_int(entry["record"].get("arrival_seq"))
            else 10 ** 12,
            entry["source_index"],
        ),
    )

    for entry in ordered_entries:
        raw = entry["record"]
        schema_issues = validate_event_schema(raw)
        if schema_issues:
            errors.append(make_error(
                len(errors) + 1,
                "invalid_event_schema",
                f"事件记录字段无效或缺失: {', '.join(schema_issues)}",
                entry,
                {"invalid_fields": schema_issues},
            ))
            continue

        arrival = raw["arrival_seq"]
        if arrival in seen_arrival:
            errors.append(make_error(
                len(errors) + 1,
                "duplicate_arrival_seq",
                f"原始到达序号 {arrival} 重复",
                entry,
            ))
            continue
        seen_arrival.add(arrival)

        session_id = raw["session_id"]
        if session_id not in sessions_by_id:
            errors.append(make_error(
                len(errors) + 1,
                "missing_session_reference",
                f"会话编号 {session_id} 不在会话表中",
                entry,
            ))
            continue

        sequence_key = (session_id, raw["event_seq"])
        if sequence_key in seen_seq:
            errors.append(make_error(
                len(errors) + 1,
                "duplicate_event_seq",
                (
                    f"会话 {session_id} 的事件序号 {raw['event_seq']} 重复，"
                    f"首条位置为 {seen_seq[sequence_key]}"
                ),
                entry,
                {
                    "duplicate_of": seen_seq[sequence_key],
                    "duplicate_key": [session_id, raw["event_seq"]],
                },
            ))
            continue
        seen_seq[sequence_key] = entry["pointer"]

        if session_id in last_time and raw["logical_time"] < last_time[session_id]:
            errors.append(make_error(
                len(errors) + 1,
                "logical_time_regression",
                (
                    f"会话 {session_id} 的逻辑时刻从 {last_time[session_id]} "
                    f"倒退到 {raw['logical_time']}"
                ),
                entry,
                {"previous_logical_time": last_time[session_id]},
            ))
            continue

        event = enrich_event(raw, entry, sessions_by_id[session_id])
        accepted.append(event)
        last_time[session_id] = raw["logical_time"]

    return accepted, errors, {
        "seen_seq": seen_seq,
        "last_time": last_time,
        "seen_arrival": seen_arrival,
        "max_arrival": max(seen_arrival) if seen_arrival else 0,
    }


def field_provenance_entries(events):
    provenance = []
    for event in events:
        provenance.append({
            "event_uid": event["event_uid"],
            "cluster_key": event["cluster_key"],
            "source_record_position": event["source_record_position"],
            "session_source_record_position": event.get("session_source_record_position"),
            "fields": event["field_sources"],
        })
    return provenance


def synthetic_error_entries(raw_events, sessions_by_id, flags):
    entries = []
    if not flags:
        return entries
    templates = [dict(event) for event in raw_events]
    if not templates:
        return entries
    max_arrival = max(
        event.get("arrival_seq", 0) for event in raw_events
        if is_int(event.get("arrival_seq"))
    )
    max_time = {}
    max_seq = {}
    for event in raw_events:
        session_id = event.get("session_id")
        if not isinstance(session_id, str):
            continue
        if is_int(event.get("logical_time")):
            max_time[session_id] = max(max_time.get(session_id, event["logical_time"]), event["logical_time"])
        if is_int(event.get("event_seq")):
            max_seq[session_id] = max(max_seq.get(session_id, event["event_seq"]), event["event_seq"])

    def add_synthetic(record, label):
        nonlocal max_arrival
        max_arrival += 1
        record = dict(record)
        record["arrival_seq"] = max_arrival
        entries.append({
            "record": record,
            "source_file": "cli_injection",
            "source_index": len(entries),
            "pointer": f"cli_injection#/events/{len(entries)}",
            "injection": label,
        })

    if flags.get("inject_duplicate_event"):
        preferred = next(
            (event for event in templates if event.get("session_id") in sessions_by_id),
            templates[0],
        )
        session_id = preferred.get("session_id")
        duplicate = dict(preferred)
        duplicate["logical_time"] = max_time.get(session_id, 1000) + 1
        add_synthetic(duplicate, "duplicate_event_seq")

    if flags.get("inject_missing_session"):
        template = dict(templates[0])
        template["session_id"] = "S-MISSING"
        template["event_seq"] = 1
        template["logical_time"] = max(max_time.values(), default=1000) + 10
        add_synthetic(template, "missing_session_reference")

    if flags.get("inject_time_regression"):
        candidates = [session_id for session_id in sessions_by_id if session_id in max_seq]
        session_id = candidates[0] if candidates else (
            next(iter(sessions_by_id)) if sessions_by_id else None
        )
        if session_id is None:
            return entries
        template = next(
            event for event in templates
            if event.get("session_id") == session_id
        )
        regressed = dict(template)
        regressed["event_seq"] = max_seq.get(session_id, 0) + 1
        regressed["logical_time"] = max_time.get(session_id, 0) - 10
        add_synthetic(regressed, "logical_time_regression")
    return entries


def baseline_checks(layout, manifest):
    checks = []
    capacity_matches = (
        manifest
        and manifest.get("page_capacity") == layout["page_capacity"]
    )
    if not capacity_matches:
        return [{
            "check": "generation_baseline",
            "passed": None,
            "status": "skipped",
            "reason": "missing manifest or page capacity differs from manifest",
        }]
    for session_id, expected in manifest.get("baselines", {}).items():
        actual_order = session_logical_order(layout["events"], session_id)
        actual_seq_set = sorted(
            event["event_seq"] for event in layout["events"]
            if event["session_id"] == session_id
        )
        metrics = session_page_metrics(layout, session_id)
        checks.append({
            "check": "generation_baseline",
            "session_id": session_id,
            "composition": expected["composition"],
            "passed": (
                actual_order == expected["logical_order"]
                and actual_seq_set == expected["event_seq_set"]
                and metrics["pages"] == expected["expected_clustered_pages"]
                and metrics["page_count"] == expected["expected_clustered_page_count"]
                and metrics["span"] == expected["expected_clustered_page_span"]
            ),
            "event_order_match": actual_order == expected["logical_order"],
            "event_seq_set_match": actual_seq_set == expected["event_seq_set"],
            "page_layout_match": metrics["pages"] == expected["expected_clustered_pages"],
            "actual_pages": metrics["pages"],
            "expected_pages": expected["expected_clustered_pages"],
            "actual_page_count": metrics["page_count"],
            "expected_page_count": expected["expected_clustered_page_count"],
        })
    return checks


def renumber_errors(errors):
    normalized = []
    for index, error in enumerate(errors, start=1):
        item = dict(error)
        item["error_id"] = f"ERR-{index:03d}"
        normalized.append(item)
    return normalized


def error_summary(errors):
    by_rule = {}
    positions = []
    for error in errors:
        rule = error["rule"]
        by_rule[rule] = by_rule.get(rule, 0) + 1
        positions.append(error["record_position"])
    return {
        "error_count": len(errors),
        "errors_by_rule": by_rule,
        "excluded_record_count": len(set(positions)),
        "excluded_record_positions": sorted(set(positions)),
    }


def trace_db_path(out_dir, index_db):
    return resolve_path(out_dir, index_db)


def initialize_trace_schema(connection):
    connection.execute("""
        CREATE TABLE IF NOT EXISTS trace_events (
            event_uid TEXT PRIMARY KEY,
            session_id TEXT NOT NULL,
            logical_time INTEGER NOT NULL,
            event_seq INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            action_result TEXT NOT NULL,
            player TEXT NOT NULL,
            arrival_seq INTEGER NOT NULL,
            page_no INTEGER NOT NULL,
            slot_no INTEGER NOT NULL,
            cluster_key TEXT NOT NULL,
            revision INTEGER NOT NULL
        )
    """)
    connection.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS idx_trace_session_seq
        ON trace_events(session_id, event_seq)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_trace_lookup
        ON trace_events(event_seq, event_type, session_id)
    """)
    connection.execute("""
        CREATE INDEX IF NOT EXISTS idx_trace_location
        ON trace_events(page_no, slot_no)
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS pages (
            page_no INTEGER PRIMARY KEY,
            event_count INTEGER NOT NULL,
            capacity INTEGER NOT NULL,
            session_ids TEXT NOT NULL,
            event_seq_min INTEGER,
            event_seq_max INTEGER,
            revision INTEGER NOT NULL
        )
    """)
    connection.execute("""
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)


def open_trace_db(path):
    ensure_dir(os.path.dirname(path))
    connection = sqlite3.connect(path)
    initialize_trace_schema(connection)
    return connection


def trace_row(event, revision):
    return (
        event["event_uid"],
        event["session_id"],
        event["logical_time"],
        event["event_seq"],
        event["event_type"],
        db_scalar(event["action_result"]),
        db_scalar(event["player"]),
        event["arrival_seq"],
        event["page_no"],
        event["slot"],
        json.dumps(event["cluster_key"], ensure_ascii=False, separators=(",", ":")),
        revision,
    )


def populate_trace_tables(connection, layout, revision):
    connection.execute("DELETE FROM trace_events")
    connection.execute("DELETE FROM pages")
    connection.execute("DELETE FROM meta")
    connection.executemany(
        """
        INSERT INTO trace_events (
            event_uid, session_id, logical_time, event_seq, event_type,
            action_result, player, arrival_seq, page_no, slot_no,
            cluster_key, revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        [trace_row(event, revision) for event in layout["events"]],
    )
    page_rows = []
    for page in layout["pages"]:
        page_rows.append((
            page["page_no"],
            page["event_count"],
            page["capacity"],
            json.dumps(page["session_ids"], ensure_ascii=False, separators=(",", ":")),
            page["event_seq_range"]["min"],
            page["event_seq_range"]["max"],
            revision,
        ))
    connection.executemany(
        """
        INSERT INTO pages (
            page_no, event_count, capacity, session_ids,
            event_seq_min, event_seq_max, revision
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        page_rows,
    )
    meta_rows = [
        ("schema_version", str(SCHEMA_VERSION)),
        ("revision", str(revision)),
        ("page_capacity", str(layout["page_capacity"])),
        ("event_count", str(layout["event_count"])),
        ("page_count", str(layout["page_count"])),
        ("cluster_key_fields", "session_id,logical_time,event_seq"),
    ]
    connection.executemany(
        "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
        meta_rows,
    )


def replace_trace_index(db_path, layout, revision):
    connection = open_trace_db(db_path)
    try:
        with connection:
            populate_trace_tables(connection, layout, revision)
    finally:
        connection.close()
    return {
        "db_path": db_path,
        "revision": revision,
        "rows_written": layout["event_count"],
        "pages_written": layout["page_count"],
    }


def sync_trace_index(db_path, layout, revision):
    connection = open_trace_db(db_path)
    try:
        existing = {}
        rows = connection.execute("""
            SELECT event_uid, session_id, logical_time, event_seq, event_type,
                   action_result, player, arrival_seq, page_no, slot_no,
                   cluster_key, revision
            FROM trace_events
        """).fetchall()
        for row in rows:
            existing[row[0]] = row

        desired = {}
        for event in layout["events"]:
            row = trace_row(event, revision)
            desired[row[0]] = row

        inserted = 0
        updated = 0
        deleted = 0
        with connection:
            for uid, row in desired.items():
                old = existing.get(uid)
                if old is None:
                    connection.execute("""
                        INSERT INTO trace_events (
                            event_uid, session_id, logical_time, event_seq, event_type,
                            action_result, player, arrival_seq, page_no, slot_no,
                            cluster_key, revision
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """, row)
                    inserted += 1
                elif old[1:11] != row[1:11]:
                    connection.execute("""
                        UPDATE trace_events SET
                            session_id = ?, logical_time = ?, event_seq = ?,
                            event_type = ?, action_result = ?, player = ?,
                            arrival_seq = ?, page_no = ?, slot_no = ?,
                            cluster_key = ?, revision = ?
                        WHERE event_uid = ?
                    """, (
                        row[1], row[2], row[3], row[4], row[5], row[6],
                        row[7], row[8], row[9], row[10], row[11], uid,
                    ))
                    updated += 1
            revision_stamped = connection.execute(
                "SELECT COUNT(*) FROM trace_events WHERE revision <> ?",
                (revision,),
            ).fetchone()[0]
            connection.execute(
                "UPDATE trace_events SET revision = ? WHERE revision <> ?",
                (revision, revision),
            )
            stale_uids = set(existing) - set(desired)
            for uid in stale_uids:
                connection.execute(
                    "DELETE FROM trace_events WHERE event_uid = ?",
                    (uid,),
                )
                deleted += 1

            connection.execute("DELETE FROM pages")
            page_rows = []
            for page in layout["pages"]:
                page_rows.append((
                    page["page_no"],
                    page["event_count"],
                    page["capacity"],
                    json.dumps(page["session_ids"], ensure_ascii=False, separators=(",", ":")),
                    page["event_seq_range"]["min"],
                    page["event_seq_range"]["max"],
                    revision,
                ))
            connection.executemany(
                """
                INSERT INTO pages (
                    page_no, event_count, capacity, session_ids,
                    event_seq_min, event_seq_max, revision
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                page_rows,
            )
            meta_rows = [
                ("schema_version", str(SCHEMA_VERSION)),
                ("revision", str(revision)),
                ("page_capacity", str(layout["page_capacity"])),
                ("event_count", str(layout["event_count"])),
                ("page_count", str(layout["page_count"])),
                ("cluster_key_fields", "session_id,logical_time,event_seq"),
            ]
            connection.executemany(
                "INSERT OR REPLACE INTO meta (key, value) VALUES (?, ?)",
                meta_rows,
            )
    finally:
        connection.close()
    return {
        "db_path": db_path,
        "revision": revision,
        "rows_inserted": inserted,
        "rows_updated": updated,
        "rows_revision_stamped": revision_stamped,
        "rows_deleted": deleted,
        "pages_replaced": layout["page_count"],
    }


def read_trace_meta(db_path):
    connection = sqlite3.connect(db_path)
    try:
        rows = connection.execute("SELECT key, value FROM meta ORDER BY key").fetchall()
    finally:
        connection.close()
    return {key: value for key, value in rows}


def query_trace(db_path, event_seq, event_type, session_id, logical_time):
    connection = sqlite3.connect(db_path)
    try:
        sql = """
            SELECT event_uid, session_id, logical_time, event_seq, event_type,
                   action_result, player, arrival_seq, page_no, slot_no,
                   cluster_key, revision
            FROM trace_events
            WHERE event_seq = ?
        """
        params = [event_seq]
        if event_type is not None:
            sql += " AND event_type = ?"
            params.append(event_type)
        if session_id is not None:
            sql += " AND session_id = ?"
            params.append(session_id)
        if logical_time is not None:
            sql += " AND logical_time = ?"
            params.append(logical_time)
        sql += " ORDER BY session_id, logical_time, event_seq"
        rows = connection.execute(sql, params).fetchall()
    finally:
        connection.close()
    matches = []
    for row in rows:
        matches.append({
            "event_uid": row[0],
            "session_id": row[1],
            "logical_time": row[2],
            "event_seq": row[3],
            "event_type": row[4],
            "action_result": row[5],
            "player": row[6],
            "arrival_seq": row[7],
            "page_no": row[8],
            "slot": row[9],
            "cluster_key": json.loads(row[10]),
            "revision": row[11],
        })
    return matches


def build_command(args):
    data_dir = args.data_dir
    out_dir = args.out_dir or data_dir
    ensure_dir(out_dir)
    sessions_path = resolve_path(data_dir, args.sessions_file)
    events_path = resolve_path(data_dir, args.events_file)
    manifest_path = resolve_path(data_dir, args.manifest_file)
    sessions_doc = load_json(sessions_path)
    events_doc = load_json(events_path)
    manifest = load_json(manifest_path) if os.path.exists(manifest_path) else None
    capacity = args.page_capacity
    if capacity is None:
        capacity = (
            manifest.get("page_capacity")
            if manifest else events_doc.get("page_capacity", DEFAULT_PAGE_CAPACITY)
        )

    session_entries = wrap_session_entries(args.sessions_file, sessions_doc)
    event_entries = wrap_event_entries(args.events_file, events_doc)
    sessions_by_id, session_errors = normalize_sessions(session_entries)
    injection_flags = {
        "inject_duplicate_event": args.inject_duplicate_event,
        "inject_missing_session": args.inject_missing_session,
        "inject_time_regression": args.inject_time_regression,
    }
    injection_entries = synthetic_error_entries(
        [entry["record"] for entry in event_entries],
        sessions_by_id,
        injection_flags,
    )
    event_entries.extend(injection_entries)
    accepted_events, event_errors, _ = normalize_events(
        event_entries,
        sessions_by_id,
    )
    errors = renumber_errors(session_errors + event_errors)
    sessions = sorted(sessions_by_id.values(), key=lambda session: session["session_id"])
    layout = cluster_layout(
        accepted_events,
        capacity,
        sessions,
        applied_batches=[],
        revision=1,
    )
    integrity = layout_integrity(layout)
    checks = baseline_checks(layout, manifest)
    provenance = field_provenance_entries(accepted_events)
    validation_report = {
        "schema_version": SCHEMA_VERSION,
        "input": {
            "data_dir": data_dir,
            "sessions_file": sessions_path,
            "events_file": events_path,
            "session_record_count": len(session_entries) - len(injection_entries),
            "event_record_count": len(event_entries),
            "injected_record_count": len(injection_entries),
        },
        "injection_flags": injection_flags,
        "accepted_session_count": len(sessions),
        "accepted_event_count": len(accepted_events),
        "accepted_event_uids": sorted(event["event_uid"] for event in accepted_events),
        "errors": errors,
        "error_summary": error_summary(errors),
        "accepted_events_exclude_error_records": True,
    }

    write_json(os.path.join(out_dir, "validation_report.json"), validation_report)
    write_json(os.path.join(out_dir, "field_provenance.json"), {
        "schema_version": SCHEMA_VERSION,
        "cluster_key_model": layout["cluster_key_model"],
        "event_count": len(provenance),
        "events": provenance,
    })
    write_json(os.path.join(out_dir, "layout.json"), layout)
    write_json(os.path.join(out_dir, "layout_initial.json"), layout)

    db_path = trace_db_path(out_dir, args.index_db)
    trace_result = replace_trace_index(db_path, layout, 1)
    result = {
        "command": "build",
        "schema_version": SCHEMA_VERSION,
        "seed": events_doc.get("seed"),
        "page_capacity": capacity,
        "input_record_count": len(event_entries),
        "accepted_event_count": len(accepted_events),
        "accepted_session_count": len(sessions),
        "page_count": layout["page_count"],
        "errors": error_summary(errors),
        "layout_integrity": integrity,
        "generation_baseline_checks": checks,
        "all_generation_baseline_checks_passed": all(
            check.get("passed") is True for check in checks
        ) if checks else False,
        "trace_index": trace_result,
        "artifacts": {
            "validation_report": os.path.join(out_dir, "validation_report.json"),
            "field_provenance": os.path.join(out_dir, "field_provenance.json"),
            "layout": os.path.join(out_dir, "layout.json"),
            "layout_initial": os.path.join(out_dir, "layout_initial.json"),
            "trace_index_db": db_path,
        },
    }
    result["output_path"] = os.path.join(out_dir, "build_result.json")
    write_json(result["output_path"], result)
    return result


def generate_command(args):
    return generate_sample(args.seed, args.page_capacity, args.out_dir)


def replay_command(args):
    data_dir = args.data_dir
    out_dir = args.out_dir or data_dir
    layout_path = resolve_path(data_dir, args.layout_file)
    manifest_path = resolve_path(data_dir, args.manifest_file)
    layout = load_json(layout_path)
    manifest = load_json(manifest_path) if os.path.exists(manifest_path) else None
    session_id = args.session
    from_time = args.from_time
    to_time = args.to_time
    if from_time is not None and to_time is not None and from_time > to_time:
        raise ValueError("from_time must not be greater than to_time")

    session_events = sorted(
        [event for event in layout["events"] if event["session_id"] == session_id],
        key=cluster_order_key,
    )
    all_session_count = len(session_events)
    selected_events = [
        event for event in session_events
        if (from_time is None or event["logical_time"] >= from_time)
        and (to_time is None or event["logical_time"] <= to_time)
    ]
    read_pages = sorted({event["page_no"] for event in selected_events})

    view = []
    page_details = []
    page_by_number = {page["page_no"]: page for page in layout["pages"]}
    for page_no in read_pages:
        page = page_by_number[page_no]
        page_view_count = 0
        for slot in page["slots"]:
            if slot["session_id"] != session_id:
                continue
            if from_time is not None and slot["logical_time"] < from_time:
                continue
            if to_time is not None and slot["logical_time"] > to_time:
                continue
            view.append({
                "event_seq": slot["event_seq"],
                "event_type": slot["event_type"],
                "action_result": slot["action_result"],
                "player": slot["player"],
                "logical_time": slot["logical_time"],
                "session_id": slot["session_id"],
                "page_no": page_no,
                "slot": slot["slot"],
                "arrival_seq": slot["arrival_seq"],
                "event_uid": slot["event_uid"],
            })
            page_view_count += 1
        page_details.append({
            "page_no": page_no,
            "frame_session_count": len(page["session_ids"]),
            "frame_event_count": page["event_count"],
            "selected_session_events_in_page": page_view_count,
        })

    view_keys = [(event["logical_time"], event["event_seq"]) for event in view]
    selected_keys = [
        (event["logical_time"], event["event_seq"]) for event in selected_events
    ]
    ordered_by_cluster_key = view_keys == selected_keys
    no_missing_events = len(view) == len(selected_events)
    span = read_pages[-1] - read_pages[0] if read_pages else 0
    crosses_pages = len(read_pages) > 1

    manifest_comparison = None
    if manifest and session_id in manifest.get("baselines", {}):
        expected_all = manifest["baselines"][session_id]["logical_order"]
        expected_selected = [
            item for item in expected_all
            if (from_time is None or item["logical_time"] >= from_time)
            and (to_time is None or item["logical_time"] <= to_time)
        ]
        current_keys = [(event["logical_time"], event["event_seq"]) for event in selected_events]
        expected_keys = [(item["logical_time"], item["event_seq"]) for item in expected_selected]
        current_seq_set = {event["event_seq"] for event in session_events}
        expected_seq_set = set(manifest["baselines"][session_id]["event_seq_set"])
        same_event_set = current_seq_set == expected_seq_set
        manifest_comparison = {
            "same_initial_event_set": same_event_set,
            "expected_selected_count": len(expected_selected),
            "strict_match": (
                current_keys == expected_keys if same_event_set else None
            ),
            "initial_events_order_match": (
                all(
                    key in current_keys
                    for key in expected_keys
                ) and
                [key for key in current_keys if key in expected_keys] == expected_keys
            ),
            "extra_events_since_manifest": sorted(current_seq_set - expected_seq_set),
            "missing_events_from_manifest": sorted(expected_seq_set - current_seq_set),
        }

    result = {
        "command": "replay",
        "session_id": session_id,
        "requested_time_range": {"from_time": from_time, "to_time": to_time},
        "full_session_event_count": all_session_count,
        "selected_event_count": len(selected_events),
        "read_pages": read_pages,
        "page_read_count": len(read_pages),
        "page_read_span": span,
        "crosses_page_boundaries": crosses_pages,
        "page_details": page_details,
        "events": view,
        "verification": {
            "ordered_by_cluster_key": ordered_by_cluster_key,
            "no_missing_events": no_missing_events,
            "view_matches_selected_event_set": no_missing_events and ordered_by_cluster_key,
            "manifest_comparison": manifest_comparison,
        },
        "cluster_key_fields": ["session_id", "logical_time", "event_seq"],
    }
    safe_name = session_id.replace("/", "_").replace("\\", "_")
    output_name = args.output_name or f"replay_{safe_name}.json"
    output_path = resolve_path(out_dir, output_name)
    write_json(output_path, result)
    result["output_path"] = output_path
    return result


def locality_report_command(args):
    data_dir = args.data_dir
    out_dir = args.out_dir or data_dir
    layout = load_json(resolve_path(data_dir, args.layout_file))
    manifest_path = resolve_path(data_dir, args.manifest_file)
    manifest = load_json(manifest_path) if os.path.exists(manifest_path) else None
    capacity = layout["page_capacity"]
    arrival = arrival_layout(layout["events"], capacity)
    session_by_id = {
        session["session_id"]: session for session in layout.get("sessions", [])
    }
    per_session = []
    for session_id in sorted({
        event["session_id"] for event in layout["events"]
    }):
        clustered = session_page_metrics(layout, session_id)
        arrived = session_page_metrics({"events": arrival["events"]}, session_id)
        composition = session_by_id.get(session_id, {}).get("composition", "unknown")
        expected = (
            manifest.get("baselines", {}).get(session_id)
            if manifest and manifest.get("page_capacity") == capacity
            else None
        )
        per_session.append({
            "session_id": session_id,
            "composition": composition,
            "event_count": sum(
                1 for event in layout["events"] if event["session_id"] == session_id
            ),
            "clustered_read_pages": clustered["pages"],
            "clustered_page_count": clustered["page_count"],
            "clustered_page_span": clustered["span"],
            "arrival_read_pages": arrived["pages"],
            "arrival_page_count": arrived["page_count"],
            "arrival_page_span": arrived["span"],
            "page_count_reduction": arrived["page_count"] - clustered["page_count"],
            "page_span_reduction": arrived["span"] - clustered["span"],
            "manifest_expected_clustered_page_count": (
                expected["expected_clustered_page_count"] if expected else None
            ),
            "manifest_page_count_match": (
                clustered["page_count"] == expected["expected_clustered_page_count"]
                if expected else None
            ),
        })

    page_access = {}
    for page in layout["pages"]:
        page_access[page["page_no"]] = {
            "page_no": page["page_no"],
            "session_ids": page["session_ids"],
            "resident_session_count": len(page["session_ids"]),
            "event_count": page["event_count"],
            "event_seq_range": page["event_seq_range"],
        }
    hot_pages = []
    for page_no, access in page_access.items():
        if access["resident_session_count"] > 1:
            hot_pages.append({
                "page_no": page_no,
                "session_ids": access["session_ids"],
                "resident_session_count": access["resident_session_count"],
                "event_count": access["event_count"],
                "event_seq_range": access["event_seq_range"],
                "reason": "跨会话共享页，同一页被多个会话回放命中",
            })
    hot_pages.sort(key=lambda item: item["page_no"])

    clustered_total = sum(item["clustered_page_count"] for item in per_session)
    arrival_total = sum(item["arrival_page_count"] for item in per_session)
    span_before = sum(item["arrival_page_span"] for item in per_session)
    span_after = sum(item["clustered_page_span"] for item in per_session)
    reductions = [item["page_count_reduction"] for item in per_session]
    two_table = [
        item for item in per_session
        if item["composition"] == "two_table_alternating"
    ]
    single_table = [
        item for item in per_session
        if item["composition"] == "single_table_continuous"
    ]
    result = {
        "command": "report",
        "page_capacity": capacity,
        "comparison_basis": {
            "clustered": "events sorted by session_id, logical_time, event_seq",
            "arrival": "events packed in raw arrival_seq order with the same capacity",
            "metric": "distinct pages required to replay one session",
        },
        "sessions": per_session,
        "aggregate": {
            "session_count": len(per_session),
            "clustered_total_pages_read": clustered_total,
            "arrival_total_pages_read": arrival_total,
            "total_page_read_reduction": arrival_total - clustered_total,
            "total_span_before": span_before,
            "total_span_after": span_after,
            "total_span_reduction": span_before - span_after,
            "page_count_reduction_occurred": arrival_total > clustered_total,
        },
        "composition_summary": {
            "two_table_alternating": {
                "session_count": len(two_table),
                "total_page_read_reduction": sum(
                    item["page_count_reduction"] for item in two_table
                ),
            },
            "single_table_continuous": {
                "session_count": len(single_table),
                "total_page_read_reduction": sum(
                    item["page_count_reduction"] for item in single_table
                ),
            },
        },
        "hot_page_definition": (
            "同一聚簇页驻留多个会话，因此被多个会话的回放读取"
        ),
        "hot_pages": hot_pages,
    }
    result["output_path"] = os.path.join(out_dir, "locality_report.json")
    write_json(result["output_path"], result)
    return result


def append_baseline_checks(layout, batch_manifest):
    checks = []
    if not batch_manifest:
        return checks
    session_by_id = {
        session["session_id"]: session for session in layout.get("sessions", [])
    }
    for session_id, expected in batch_manifest.get("baselines", {}).items():
        actual_order = session_logical_order(layout["events"], session_id)
        actual_seq_set = sorted(
            event["event_seq"] for event in layout["events"]
            if event["session_id"] == session_id
        )
        metrics = session_page_metrics(layout, session_id)
        checks.append({
            "check": "append_batch_baseline",
            "session_id": session_id,
            "composition": session_by_id.get(session_id, {}).get("composition"),
            "passed": (
                actual_order == expected["logical_order"]
                and actual_seq_set == expected["event_seq_set"]
                and metrics["pages"] == expected["expected_clustered_pages"]
                and metrics["page_count"] == expected["expected_clustered_page_count"]
                and metrics["span"] == expected["expected_clustered_page_span"]
            ),
            "event_order_match": actual_order == expected["logical_order"],
            "event_seq_set_match": actual_seq_set == expected["event_seq_set"],
            "page_layout_match": metrics["pages"] == expected["expected_clustered_pages"],
            "actual_pages": metrics["pages"],
            "expected_pages": expected["expected_clustered_pages"],
            "actual_page_count": metrics["page_count"],
            "expected_page_count": expected["expected_clustered_page_count"],
            "actual_page_span": metrics["span"],
            "expected_page_span": expected["expected_clustered_page_span"],
        })
    return checks


def assemble_incremental_layout(old_layout, full_layout, revision):
    prefix = stable_prefix_count(old_layout, full_layout)
    suffix = stable_suffix_count(old_layout, full_layout, prefix)
    rebuilt_pages = list(
        range(prefix + 1, full_layout["page_count"] - suffix + 1)
    )
    untouched_pages = list(range(1, prefix + 1))
    if suffix:
        untouched_pages.extend(
            list(range(full_layout["page_count"] - suffix + 1, full_layout["page_count"] + 1))
        )

    pages = []
    pages.extend(old_layout["pages"][:prefix])
    rebuilt_slice_start = prefix
    rebuilt_slice_end = full_layout["page_count"] - suffix
    pages.extend(full_layout["pages"][rebuilt_slice_start:rebuilt_slice_end])
    if suffix:
        pages.extend(old_layout["pages"][old_layout["page_count"] - suffix:])

    layout = {
        "schema_version": SCHEMA_VERSION,
        "layout_kind": "session_time_clustered_incremental",
        "revision": revision,
        "page_capacity": full_layout["page_capacity"],
        "event_count": full_layout["event_count"],
        "page_count": full_layout["page_count"],
        "cluster_key_model": full_layout["cluster_key_model"],
        "sessions": full_layout["sessions"],
        "applied_batches": full_layout["applied_batches"],
        "events": full_layout["events"],
        "pages": pages,
        "mapping": full_layout["mapping"],
        "incremental_repack": {
            "stable_prefix_page_count": prefix,
            "stable_suffix_page_count": suffix,
            "reused_page_count": prefix + suffix,
            "rebuilt_page_count": len(rebuilt_pages),
        },
    }
    return layout, {
        "stable_prefix_pages": list(range(1, prefix + 1)),
        "stable_suffix_pages": (
            list(range(full_layout["page_count"] - suffix + 1, full_layout["page_count"] + 1))
            if suffix else []
        ),
        "untouched_pages": untouched_pages,
        "rebuilt_pages": rebuilt_pages,
    }


def introduced_or_moved_events(old_layout, new_layout):
    old_locations = {
        event["event_uid"]: (event["page_no"], event["slot"], event["session_id"])
        for event in old_layout["events"]
    }
    changes = []
    for event in new_layout["events"]:
        old = old_locations.get(event["event_uid"])
        new = (event["page_no"], event["slot"])
        if old is None:
            reason = "new_event"
        elif old[0:2] == new:
            continue
        else:
            reason = "page_or_slot_changed"
        changes.append({
            "event_uid": event["event_uid"],
            "session_id": event["session_id"],
            "event_seq": event["event_seq"],
            "logical_time": event["logical_time"],
            "old_page_no": old[0] if old else None,
            "old_slot": old[1] if old else None,
            "new_page_no": event["page_no"],
            "new_slot": event["slot"],
            "reason": reason,
        })
    changes.sort(key=lambda item: (
        item["new_page_no"],
        item["new_slot"],
        item["event_uid"],
    ))
    return changes


def page_comparison(local_layout, full_layout):
    local_pages = {page["page_no"]: page for page in local_layout["pages"]}
    full_pages = {page["page_no"]: page for page in full_layout["pages"]}
    all_page_numbers = sorted(set(local_pages) | set(full_pages))
    conclusions = []
    for page_no in all_page_numbers:
        local_page = local_pages.get(page_no)
        full_page = full_pages.get(page_no)
        local_uids = page_uids(local_page) if local_page else []
        full_uids = page_uids(full_page) if full_page else []
        local_slots = [slot["slot"] for slot in local_page["slots"]] if local_page else []
        full_slots = [slot["slot"] for slot in full_page["slots"]] if full_page else []
        if local_page is None and full_page is not None:
            status = "missing_in_incremental"
        elif full_page is None and local_page is not None:
            status = "extra_in_incremental"
        elif local_uids == full_uids and local_slots == full_slots:
            status = "identical"
        else:
            status = "mismatch"
        conclusions.append({
            "page_no": page_no,
            "status": status,
            "incremental_slot_count": len(local_uids),
            "full_slot_count": len(full_uids),
            "slot_order_match": local_uids == full_uids and local_slots == full_slots,
            "incremental_event_uids": local_uids,
            "full_event_uids": full_uids,
            "session_ids": (
                (local_page["session_ids"] if local_page else
                 (full_page["session_ids"] if full_page else []))
            ),
        })
    mapping_match = [
        (item["event_uid"], item["page_no"], item["slot"])
        for item in local_layout["mapping"]
    ] == [
        (item["event_uid"], item["page_no"], item["slot"])
        for item in full_layout["mapping"]
    ]
    return {
        "comparison_basis": (
            "incremental local page reflow vs full rebuild over the same full event set"
        ),
        "local_page_count": local_layout["page_count"],
        "full_page_count": full_layout["page_count"],
        "page_count_match": local_layout["page_count"] == full_layout["page_count"],
        "event_count_match": local_layout["event_count"] == full_layout["event_count"],
        "mapping_match": mapping_match,
        "page_count": len(conclusions),
        "identical_page_count": sum(
            1 for item in conclusions if item["status"] == "identical"
        ),
        "mismatched_page_count": sum(
            1 for item in conclusions if item["status"] != "identical"
        ),
        "pages": conclusions,
        "all_pages_identical": (
            len(conclusions) == 0
            or all(item["status"] == "identical" for item in conclusions)
        ),
    }


def untouched_pages_preserved(old_layout, new_layout, untouched_pages):
    checks = []
    old_pages = {page["page_no"]: page for page in old_layout["pages"]}
    new_pages = {page["page_no"]: page for page in new_layout["pages"]}
    for page_no in untouched_pages:
        old_page = old_pages.get(page_no)
        new_page = new_pages.get(page_no)
        checks.append({
            "page_no": page_no,
            "present_in_old_and_new": old_page is not None and new_page is not None,
            "event_order_unchanged": (
                old_page is not None
                and new_page is not None
                and page_uids(old_page) == page_uids(new_page)
            ),
            "slot_positions_unchanged": (
                old_page is not None
                and new_page is not None
                and [slot["slot"] for slot in old_page["slots"]]
                == [slot["slot"] for slot in new_page["slots"]]
            ),
        })
    return {
        "untouched_page_numbers": untouched_pages,
        "checks": checks,
        "all_preserved": all(
            item["present_in_old_and_new"]
            and item["event_order_unchanged"]
            and item["slot_positions_unchanged"]
            for item in checks
        ),
    }


def repack_command(args):
    data_dir = args.data_dir
    out_dir = args.out_dir or data_dir
    layout_path = resolve_path(data_dir, args.layout_file)
    append_path = resolve_path(data_dir, args.append_file)
    if not os.path.exists(append_path):
        raise FileNotFoundError(f"append bundle not found: {append_path}")
    old_layout = load_json(layout_path)
    bundle = load_json(append_path)
    batch_id = bundle.get("batch_id")
    if not batch_id:
        events = bundle.get("events", [])
        first_arrival = events[0].get("arrival_seq") if events else 0
        last_arrival = events[-1].get("arrival_seq") if events else 0
        batch_id = f"batch-arrival-{first_arrival}-{last_arrival}-{len(events)}"
    batch_manifest = bundle.get("batch_manifest") or {}
    capacity = old_layout["page_capacity"]
    revision = old_layout.get("revision", 1) + 1
    db_path = trace_db_path(out_dir, args.index_db)

    if batch_id in old_layout.get("applied_batches", []):
        full_layout = cluster_layout(
            old_layout["events"],
            capacity,
            old_layout["sessions"],
            old_layout.get("applied_batches", []),
            revision=old_layout.get("revision", 1),
        )
        local_layout = full_layout
        comparison = page_comparison(local_layout, full_layout)
        all_pages = list(range(1, local_layout["page_count"] + 1))
        untouched_check = untouched_pages_preserved(
            old_layout,
            local_layout,
            all_pages,
        )
        append_checks = append_baseline_checks(local_layout, batch_manifest)
        trace_consistency = trace_index_consistency(db_path, local_layout)
        write_json(os.path.join(out_dir, "repack_page_comparison.json"), comparison)
        result = {
            "command": "repack",
            "batch_id": batch_id,
            "already_applied": True,
            "old_layout_revision": old_layout.get("revision"),
            "new_layout_revision": old_layout.get("revision"),
            "message": "batch already present; no pages were rebuilt",
            "affected_sessions": [],
            "errors": error_summary([]),
            "local_repack": {
                "stable_prefix_pages": all_pages,
                "stable_suffix_pages": [],
                "untouched_pages": all_pages,
                "rebuilt_pages": [],
                "untouched_page_count": len(all_pages),
                "rebuilt_page_count": 0,
            },
            "untouched_page_preservation": untouched_check,
            "append_batch_baseline_checks": append_checks,
            "all_append_batch_baseline_checks_passed": all(
                check.get("passed") is True for check in append_checks
            ) if append_checks else False,
            "comparison_summary": {
                "all_pages_identical": comparison["all_pages_identical"],
                "page_count_match": comparison["page_count_match"],
                "event_count_match": comparison["event_count_match"],
                "mapping_match": comparison["mapping_match"],
                "identical_page_count": comparison["identical_page_count"],
                "mismatched_page_count": comparison["mismatched_page_count"],
            },
            "trace_index": {
                "db_path": db_path,
                "revision": old_layout.get("revision"),
                "no_op": True,
                "consistency": trace_consistency,
            },
        }
        result["output_path"] = os.path.join(out_dir, "repack_result.json")
        write_json(result["output_path"], result)
        return result

    old_sessions = {
        session["session_id"]: session for session in old_layout.get("sessions", [])
    }
    session_entries = wrap_session_entries("append_bundle.json", {
        "sessions": bundle.get("sessions", []),
    })
    sessions_by_id, session_errors = normalize_sessions(session_entries, old_sessions)
    event_entries = wrap_event_entries("append_bundle.json", {
        "events": bundle.get("events", []),
    })
    previous_state = previous_event_state(old_layout["events"])
    accepted_append, event_errors, _ = normalize_events(
        event_entries,
        sessions_by_id,
        previous_state,
    )
    errors = renumber_errors(session_errors + event_errors)
    sessions = sorted(sessions_by_id.values(), key=lambda session: session["session_id"])
    combined_events = [dict(event) for event in old_layout["events"]]
    combined_events.extend(accepted_append)
    applied_batches = list(old_layout.get("applied_batches", []))
    applied_batches.append(batch_id)
    full_layout = cluster_layout(
        combined_events,
        capacity,
        sessions,
        applied_batches=applied_batches,
        revision=revision,
    )
    local_layout, repack_details = assemble_incremental_layout(
        old_layout,
        full_layout,
        revision,
    )
    changes = introduced_or_moved_events(old_layout, local_layout)
    affected_sessions = sorted({
        item["session_id"] for item in changes
    } | set(batch_manifest.get("expected_affected_sessions", [])))
    comparison = page_comparison(local_layout, full_layout)
    untouched_check = untouched_pages_preserved(
        old_layout,
        local_layout,
        repack_details["untouched_pages"],
    )
    append_checks = append_baseline_checks(local_layout, batch_manifest)
    expected_pages_match = (
        repack_details["rebuilt_pages"] == batch_manifest.get("expected_rebuilt_pages")
        and repack_details["untouched_pages"] == batch_manifest.get("expected_unchanged_pages")
    ) if batch_manifest else None

    validation_report = {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "append_file": append_path,
        "append_session_record_count": len(bundle.get("sessions", [])),
        "append_event_record_count": len(bundle.get("events", [])),
        "accepted_append_event_count": len(accepted_append),
        "accepted_event_uids": sorted(event["event_uid"] for event in accepted_append),
        "errors": errors,
        "error_summary": error_summary(errors),
        "accepted_events_exclude_error_records": True,
    }
    append_provenance = field_provenance_entries(accepted_append)
    combined_provenance = field_provenance_entries(local_layout["events"])

    write_json(os.path.join(out_dir, "repack_validation_report.json"), validation_report)
    write_json(os.path.join(out_dir, "field_provenance_append.json"), {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "event_count": len(append_provenance),
        "events": append_provenance,
    })
    write_json(os.path.join(out_dir, "field_provenance_after_repack.json"), {
        "schema_version": SCHEMA_VERSION,
        "batch_id": batch_id,
        "cluster_key_model": local_layout["cluster_key_model"],
        "event_count": len(combined_provenance),
        "events": combined_provenance,
    })
    write_json(os.path.join(out_dir, "layout_before_repack.json"), old_layout)
    write_json(os.path.join(out_dir, "layout_full_repack.json"), full_layout)
    write_json(os.path.join(out_dir, "layout_after_repack.json"), local_layout)
    write_json(os.path.join(out_dir, "layout.json"), local_layout)
    write_json(os.path.join(out_dir, "repack_page_comparison.json"), comparison)

    trace_result = sync_trace_index(db_path, local_layout, revision)
    result = {
        "command": "repack",
        "batch_id": batch_id,
        "already_applied": False,
        "old_layout_revision": old_layout.get("revision"),
        "new_layout_revision": revision,
        "old_page_count": old_layout["page_count"],
        "new_page_count": local_layout["page_count"],
        "event_count_before": old_layout["event_count"],
        "event_count_after": local_layout["event_count"],
        "append_event_count": len(accepted_append),
        "errors": error_summary(errors),
        "affected_sessions": affected_sessions,
        "affected_event_count": len(changes),
        "changed_or_new_event_mappings": changes,
        "local_repack": {
            "stable_prefix_pages": repack_details["stable_prefix_pages"],
            "stable_suffix_pages": repack_details["stable_suffix_pages"],
            "untouched_pages": repack_details["untouched_pages"],
            "rebuilt_pages": repack_details["rebuilt_pages"],
            "untouched_page_count": len(repack_details["untouched_pages"]),
            "rebuilt_page_count": len(repack_details["rebuilt_pages"]),
            "expected_pages_match_manifest": expected_pages_match,
        },
        "untouched_page_preservation": untouched_check,
        "append_batch_baseline_checks": append_checks,
        "all_append_batch_baseline_checks_passed": all(
            check.get("passed") is True for check in append_checks
        ) if append_checks else False,
        "comparison_summary": {
            "all_pages_identical": comparison["all_pages_identical"],
            "page_count_match": comparison["page_count_match"],
            "event_count_match": comparison["event_count_match"],
            "mapping_match": comparison["mapping_match"],
            "identical_page_count": comparison["identical_page_count"],
            "mismatched_page_count": comparison["mismatched_page_count"],
        },
        "trace_index": trace_result,
        "artifacts": {
            "repack_validation_report": os.path.join(out_dir, "repack_validation_report.json"),
            "field_provenance_append": os.path.join(out_dir, "field_provenance_append.json"),
            "field_provenance_after_repack": os.path.join(
                out_dir, "field_provenance_after_repack.json"
            ),
            "layout_before_repack": os.path.join(out_dir, "layout_before_repack.json"),
            "layout_after_repack": os.path.join(out_dir, "layout_after_repack.json"),
            "layout_full_repack": os.path.join(out_dir, "layout_full_repack.json"),
            "repack_page_comparison": os.path.join(out_dir, "repack_page_comparison.json"),
            "layout_current": os.path.join(out_dir, "layout.json"),
            "trace_index_db": db_path,
        },
    }
    result["output_path"] = os.path.join(out_dir, "repack_result.json")
    write_json(result["output_path"], result)
    return result


def trace_index_consistency(db_path, layout):
    connection = sqlite3.connect(db_path)
    try:
        rows = connection.execute("""
            SELECT event_uid, session_id, logical_time, event_seq, event_type,
                   arrival_seq, page_no, slot_no
            FROM trace_events
        """).fetchall()
        meta_rows = connection.execute(
            "SELECT key, value FROM meta ORDER BY key"
        ).fetchall()
    finally:
        connection.close()
    expected = {
        (event["event_uid"], event["session_id"], event["logical_time"],
         event["event_seq"], event["event_type"], event["arrival_seq"],
         event["page_no"], event["slot"])
        for event in layout["events"]
    }
    actual = {tuple(row) for row in rows}
    missing = sorted(item[0] for item in expected - actual)
    extra = sorted(item[0] for item in actual - expected)
    meta = {key: value for key, value in meta_rows}
    return {
        "db_row_count": len(actual),
        "layout_event_count": layout["event_count"],
        "row_count_match": len(actual) == layout["event_count"],
        "missing_event_uids": missing,
        "extra_event_uids": extra,
        "all_locations_match": not missing and not extra,
        "meta_revision": meta.get("revision"),
        "layout_revision": layout.get("revision"),
        "meta_page_count": meta.get("page_count"),
        "layout_page_count": layout["page_count"],
        "meta_page_count_match": meta.get("page_count") == str(layout["page_count"]),
    }


def verify_command(args):
    out_dir = args.out_dir
    manifest_path = resolve_path(out_dir, "generation_manifest.json")
    initial_layout_path = resolve_path(out_dir, "layout_initial.json")
    current_layout_path = resolve_path(out_dir, "layout.json")
    build_result_path = resolve_path(out_dir, "build_result.json")
    report_path = resolve_path(out_dir, "locality_report.json")
    repack_result_path = resolve_path(out_dir, "repack_result.json")
    comparison_path = resolve_path(out_dir, "repack_page_comparison.json")
    required_paths = [
        manifest_path,
        initial_layout_path,
        current_layout_path,
        build_result_path,
        report_path,
        repack_result_path,
        comparison_path,
    ]
    missing_paths = [path for path in required_paths if not os.path.exists(path)]
    if missing_paths:
        raise FileNotFoundError(
            "missing required artifacts: " + ", ".join(missing_paths)
        )
    manifest = load_json(manifest_path)
    initial_layout = load_json(initial_layout_path)
    current_layout = load_json(current_layout_path)
    build_result = load_json(build_result_path)
    report = load_json(report_path)
    repack_result = load_json(repack_result_path)
    comparison = load_json(comparison_path)

    checks = []

    def add_check(check_id, passed, details):
        checks.append({
            "check_id": check_id,
            "passed": bool(passed),
            "details": details,
        })

    initial_integrity = layout_integrity(initial_layout)
    add_check(
        "initial_layout_coverage_and_slot_uniqueness",
        (
            initial_integrity["all_events_mapped_once"]
            and initial_integrity["slot_positions_unique"]
            and initial_integrity["pages_have_contiguous_unique_slots"]
            and initial_integrity["page_count_matches_fixed_capacity"]
            and initial_integrity["mapping_and_event_locations_match"]
        ),
        initial_integrity,
    )

    baseline_results = []
    for session_id, expected in manifest["baselines"].items():
        actual_order = session_logical_order(initial_layout["events"], session_id)
        metrics = session_page_metrics(initial_layout, session_id)
        baseline_results.append({
            "session_id": session_id,
            "composition": expected["composition"],
            "logical_order_match": actual_order == expected["logical_order"],
            "page_layout_match": metrics["pages"] == expected["expected_clustered_pages"],
        })
    add_check(
        "replay_order_against_embedded_manifest",
        all(
            item["logical_order_match"] and item["page_layout_match"]
            for item in baseline_results
        ),
        baseline_results,
    )
    add_check(
        "composition_coverage",
        (
            "two_table_alternating" in manifest.get("composition_coverage", [])
            and "single_table_continuous" in manifest.get("composition_coverage", [])
        ),
        {"composition_coverage": manifest.get("composition_coverage", [])},
    )

    aggregate = report["aggregate"]
    two_table = report["composition_summary"]["two_table_alternating"]
    add_check(
        "replay_page_count_reduction",
        (
            aggregate["total_page_read_reduction"] > 0
            and two_table["total_page_read_reduction"] > 0
        ),
        {
            "aggregate": aggregate,
            "two_table_alternating": two_table,
            "single_table_continuous": report["composition_summary"]["single_table_continuous"],
            "hot_page_count": len(report.get("hot_pages", [])),
        },
    )

    page_conclusions_ok = all(
        item["status"] == "identical"
        for item in comparison.get("pages", [])
    )
    add_check(
        "incremental_vs_full_page_by_page",
        (
            comparison.get("all_pages_identical") is True
            and comparison.get("mapping_match") is True
            and comparison.get("page_count_match") is True
            and page_conclusions_ok
        ),
        {
            "page_count": comparison.get("page_count"),
            "identical_page_count": comparison.get("identical_page_count"),
            "mismatched_page_count": comparison.get("mismatched_page_count"),
            "all_pages_identical": comparison.get("all_pages_identical"),
            "mapping_match": comparison.get("mapping_match"),
        },
    )
    add_check(
        "untouched_pages_preserved",
        repack_result["untouched_page_preservation"]["all_preserved"],
        repack_result["untouched_page_preservation"],
    )
    reconstruct = session_page_metrics(current_layout, "S03")
    s04_metrics = session_page_metrics(current_layout, "S04")
    add_check(
        "post_repack_replay_views",
        (
            reconstruct["pages"]
            == manifest["append_batch"]["baselines"]["S03"]["expected_clustered_pages"]
            and s04_metrics["pages"]
            == manifest["append_batch"]["baselines"]["S04"]["expected_clustered_pages"]
        ),
        {
            "S03": reconstruct,
            "S04": s04_metrics,
            "expected_S03_pages": manifest["append_batch"]["baselines"]["S03"]["expected_clustered_pages"],
            "expected_S04_pages": manifest["append_batch"]["baselines"]["S04"]["expected_clustered_pages"],
        },
    )
    add_check(
        "append_batch_baseline_checks",
        repack_result["all_append_batch_baseline_checks_passed"],
        repack_result["append_batch_baseline_checks"],
    )

    current_integrity = layout_integrity(current_layout)
    add_check(
        "current_layout_integrity",
        (
            current_integrity["all_events_mapped_once"]
            and current_integrity["slot_positions_unique"]
            and current_integrity["pages_have_contiguous_unique_slots"]
            and current_integrity["page_count_matches_fixed_capacity"]
            and current_integrity["mapping_and_event_locations_match"]
        ),
        current_integrity,
    )
    db_path = repack_result["trace_index"]["db_path"]
    trace_consistency = trace_index_consistency(db_path, current_layout)
    add_check(
        "trace_index_matches_current_layout",
        (
            trace_consistency["row_count_match"]
            and trace_consistency["all_locations_match"]
            and trace_consistency["meta_revision"] == str(current_layout["revision"])
            and trace_consistency["meta_page_count_match"]
        ),
        trace_consistency,
    )

    failed = [check for check in checks if not check["passed"]]
    result = {
        "command": "verify",
        "summary": {
            "passed": len(failed) == 0,
            "checks_total": len(checks),
            "checks_passed": len(checks) - len(failed),
            "checks_failed": len(failed),
            "failed_check_ids": [check["check_id"] for check in failed],
        },
        "checks": checks,
        "artifacts": required_paths,
    }
    result["output_path"] = os.path.join(out_dir, "acceptance_report.json")
    write_json(result["output_path"], result)
    return result


def trace_command(args):
    out_dir = args.out_dir
    db_path = trace_db_path(out_dir, args.index_db)
    if not os.path.exists(db_path):
        raise FileNotFoundError(f"trace index not found: {db_path}")
    matches = query_trace(
        db_path,
        args.event_seq,
        args.event_type,
        args.session,
        args.logical_time,
    )
    result = {
        "command": "trace",
        "query": {
            "event_seq": args.event_seq,
            "event_type": args.event_type,
            "session_id": args.session,
            "logical_time": args.logical_time,
        },
        "found": len(matches) > 0,
        "match_count": len(matches),
        "matches": matches,
        "index_meta": read_trace_meta(db_path),
        "db_path": db_path,
    }
    output_path = resolve_path(out_dir, args.output_name)
    write_json(output_path, result)
    result["output_path"] = output_path
    return result


def add_common_output_arguments(parser, require_data_dir=False):
    parser.add_argument("--data-dir", default="sample_output", help="输入目录")
    parser.add_argument("--out-dir", default="sample_output", help="输出目录")
    parser.add_argument("--index-db", default="trace_index.sqlite3", help="sqlite3 追溯索引文件")


def build_parser():
    parser = argparse.ArgumentParser(
        description="桌游会话事件聚簇、回放、局部性报告与增量重排工具"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    generate_parser = subparsers.add_parser("generate", help="生成确定性样本")
    generate_parser.add_argument("--out-dir", default="sample_output")
    generate_parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    generate_parser.add_argument(
        "--page-capacity",
        type=int,
        default=DEFAULT_PAGE_CAPACITY,
    )

    build_parser_cmd = subparsers.add_parser("build", help="校验并构建聚簇布局")
    build_parser_cmd.add_argument("--data-dir", default="sample_output")
    build_parser_cmd.add_argument("--out-dir", default="sample_output")
    build_parser_cmd.add_argument("--sessions-file", default="sessions.json")
    build_parser_cmd.add_argument("--events-file", default="events.json")
    build_parser_cmd.add_argument("--manifest-file", default="generation_manifest.json")
    build_parser_cmd.add_argument("--page-capacity", type=int, default=None)
    build_parser_cmd.add_argument("--index-db", default="trace_index.sqlite3")
    build_parser_cmd.add_argument(
        "--inject-missing-session",
        action="store_true",
        help="注入非法会话引用",
    )
    build_parser_cmd.add_argument(
        "--inject-duplicate-event",
        action="store_true",
        help="注入重复事件序号",
    )
    build_parser_cmd.add_argument(
        "--inject-time-regression",
        action="store_true",
        help="注入逻辑时刻倒退记录",
    )

    replay_parser = subparsers.add_parser("replay", help="回放指定会话")
    replay_parser.add_argument("--data-dir", default="sample_output")
    replay_parser.add_argument("--out-dir", default="sample_output")
    replay_parser.add_argument("--layout-file", default="layout.json")
    replay_parser.add_argument("--manifest-file", default="generation_manifest.json")
    replay_parser.add_argument("--session", required=True)
    replay_parser.add_argument("--from-time", "--from", dest="from_time", type=int, default=None)
    replay_parser.add_argument("--to-time", "--to", dest="to_time", type=int, default=None)
    replay_parser.add_argument("--output-name", default=None)

    report_parser = subparsers.add_parser("report", help="输出页访问局部性报告")
    report_parser.add_argument("--data-dir", default="sample_output")
    report_parser.add_argument("--out-dir", default="sample_output")
    report_parser.add_argument("--layout-file", default="layout.json")
    report_parser.add_argument("--manifest-file", default="generation_manifest.json")

    repack_parser = subparsers.add_parser("repack", help="增量局部重排并逐页核对")
    repack_parser.add_argument("--data-dir", default="sample_output")
    repack_parser.add_argument("--out-dir", default="sample_output")
    repack_parser.add_argument("--layout-file", default="layout.json")
    repack_parser.add_argument("--append-file", default="append_bundle.json")
    repack_parser.add_argument("--index-db", default="trace_index.sqlite3")

    trace_parser = subparsers.add_parser("trace", help="查询 sqlite3 事件追溯索引")
    trace_parser.add_argument("--out-dir", default="sample_output")
    trace_parser.add_argument("--index-db", default="trace_index.sqlite3")
    trace_parser.add_argument("--event-seq", type=int, required=True)
    trace_parser.add_argument("--event-type", default=None)
    trace_parser.add_argument("--session", default=None)
    trace_parser.add_argument("--logical-time", type=int, default=None)
    trace_parser.add_argument("--output-name", default="trace_query.json")

    verify_parser = subparsers.add_parser("verify", help="汇总执行验收核对")
    verify_parser.add_argument("--out-dir", default="sample_output")
    return parser


def print_summary(summary):
    output = {
        "command": summary.get("command"),
        "output_path": summary.get("output_path"),
    }
    if isinstance(summary.get("summary"), dict):
        output["summary"] = summary["summary"]
    elif summary.get("command") == "report":
        output["summary"] = {
            "aggregate": summary.get("aggregate"),
            "hot_page_count": len(summary.get("hot_pages", [])),
        }
    elif summary.get("command") == "repack":
        output["summary"] = {
            "batch_id": summary.get("batch_id"),
            "already_applied": summary.get("already_applied"),
            "old_page_count": summary.get("old_page_count"),
            "new_page_count": summary.get("new_page_count"),
            "affected_sessions": summary.get("affected_sessions"),
            "local_repack": summary.get("local_repack"),
            "comparison_summary": summary.get("comparison_summary"),
        }
    else:
        output["summary"] = {
            key: summary[key]
            for key in [
                "seed", "session_count", "event_count", "accepted_event_count",
                "page_count", "page_count_basis", "error_count", "errors",
                "page_read_count", "page_read_span", "found", "match_count",
            ]
            if key in summary
        }
    print(json.dumps(output, ensure_ascii=False, indent=2))


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "generate":
        summary = generate_command(args)
    elif args.command == "build":
        summary = build_command(args)
    elif args.command == "replay":
        summary = replay_command(args)
    elif args.command == "report":
        summary = locality_report_command(args)
    elif args.command == "repack":
        summary = repack_command(args)
    elif args.command == "trace":
        summary = trace_command(args)
    elif args.command == "verify":
        summary = verify_command(args)
    else:
        parser.error(f"unknown command: {args.command}")
        return 2
    print_summary(summary)
    return 0


if __name__ == "__main__":
    main()
