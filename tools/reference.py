#!/usr/bin/env python3
"""Independent whole-batch reference for the ttsub C kernel.

This module only uses the Python standard library and implements the contract
in docs/SPEC.md directly from JSONL events.  It must not import or shell out to
the delivered C kernel.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any


def trim(value: Any) -> str:
    return str(value or "").strip()


def normalize_language(value: Any) -> str:
    language = trim(value).lower()
    for separator in ("-", "_"):
        if separator in language:
            language = language.split(separator, 1)[0]
            break
    return language


def load_jsonl(path: str | Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with Path(path).open("r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                events.append(json.loads(line))
    return events


def sort_key(fragment: dict[str, Any]) -> tuple:
    return (
        fragment["start_ms"],
        fragment["end_ms"],
        fragment["source_stream_seq"],
        fragment["source_pos"],
        fragment["event_id"],
    )


def build_reference(events: list[dict[str, Any]]) -> dict[str, Any]:
    events = [dict(event) for event in events]
    for position, event in enumerate(events):
        event.setdefault("pos", position)
        event.setdefault("stream_seq", event["pos"])
        event.setdefault("op", "upsert")

    batch_id = str(events[0].get("batch_id", "")) if events else ""
    batch_seq = int(events[0].get("batch_seq", 0)) if events else 0

    fragments: list[dict[str, Any]] = []
    event_index_by_id: dict[str, int] = {}
    fragment_index_by_id: dict[str, int] = {}
    fragment_by_event_index: dict[int, int] = {}
    operation_target: dict[int, int] = {}

    for event_index, event in enumerate(events):
        event_index_by_id[str(event["event_id"])] = event_index
        if event.get("op", "upsert") != "upsert":
            continue
        fragment_id = str(event.get("fragment_id") or event["event_id"])
        fragment = {
            "event_id": str(event["event_id"]),
            "fragment_id": fragment_id,
            "source_batch_id": str(event.get("batch_id", "")),
            "source_pos": int(event["pos"]),
            "source_stream_seq": int(event["stream_seq"]),
            "source_seq": int(event.get("seq", 0)),
            "turn_id": trim(event.get("turn_id")),
            "group_id": trim(event.get("turn_id")),
            "group_rank": 0,
            "group_order": 0,
            "language": normalize_language(event.get("language")),
            "lane_id": "",
            "lane_rank": 0,
            "channel": str(event.get("channel", "")),
            "boundary_role": str(event.get("boundary_role", "none")),
            "piece_index": int(event.get("piece_index", 0)),
            "piece_count": int(event.get("piece_count", 0)),
            "original_start_ms": int(event.get("start_ms", 0)),
            "original_end_ms": int(event.get("end_ms", 0)),
            "start_ms": int(event.get("start_ms", 0)),
            "end_ms": int(event.get("end_ms", 0)),
            "text": str(event.get("text", "")),
            "revision_ids": [],
            "cancel_ids": [],
            "cancel_reasons": [],
            "canceled": False,
            "review_required": False,
            "review_reasons": [],
            "decision": "accept",
        }
        fragment_index = len(fragments)
        fragments.append(fragment)
        fragment_by_event_index[event_index] = fragment_index
        fragment_index_by_id[fragment_id] = fragment_index

    def resolve_target(operation: dict[str, Any]) -> int:
        target_event = operation.get("target_event_id")
        if target_event:
            target_event_index = event_index_by_id.get(str(target_event))
            if target_event_index is not None and target_event_index in fragment_by_event_index:
                return fragment_by_event_index[target_event_index]
        target_fragment = operation.get("target_fragment_id")
        if target_fragment and str(target_fragment) in fragment_index_by_id:
            return fragment_index_by_id[str(target_fragment)]
        raise ValueError(f"unresolved operation target in {operation.get('event_id')}")

    revisions = [
        (index, event) for index, event in enumerate(events)
        if event.get("op") == "revision"
    ]
    revisions.sort(key=lambda item: (
        int(item[1].get("revision_seq", 0)),
        int(item[1]["pos"]),
        str(item[1].get("revision_id") or item[1]["event_id"]),
    ))
    for event_index, operation in revisions:
        fragment_index = resolve_target(operation)
        operation_target[event_index] = fragment_index
        fragment = fragments[fragment_index]
        fragment["revision_ids"].append(
            str(operation.get("revision_id") or operation["event_id"])
        )
        if "revision_text" in operation:
            fragment["text"] = str(operation["revision_text"])
        if "revision_start_ms" in operation:
            fragment["start_ms"] = int(operation["revision_start_ms"])
        if "revision_end_ms" in operation:
            fragment["end_ms"] = int(operation["revision_end_ms"])

    cancels = [
        (index, event) for index, event in enumerate(events)
        if event.get("op") == "cancel"
    ]
    cancels.sort(key=lambda item: (
        int(item[1]["pos"]),
        str(item[1].get("cancel_id") or item[1]["event_id"]),
    ))
    for event_index, operation in cancels:
        fragment_index = resolve_target(operation)
        operation_target[event_index] = fragment_index
        fragment = fragments[fragment_index]
        fragment["canceled"] = True
        fragment["cancel_ids"].append(str(operation.get("cancel_id") or operation["event_id"]))
        if operation.get("reason"):
            fragment["cancel_reasons"].append(str(operation["reason"]))

    groups_by_id: dict[str, dict[str, Any]] = {}
    for fragment_index, fragment in enumerate(fragments):
        group_id = fragment["turn_id"]
        group = groups_by_id.setdefault(group_id, {
            "group_id": group_id,
            "turn_id": group_id,
            "members": [],
            "first_stream_seq": fragment["source_stream_seq"],
        })
        group["members"].append(fragment_index)
        group["first_stream_seq"] = min(group["first_stream_seq"], fragment["source_stream_seq"])

    for group in groups_by_id.values():
        group["members"].sort(key=lambda index: sort_key(fragments[index]))
        lanes_by_language: dict[str, dict[str, Any]] = {}
        lane_order: list[dict[str, Any]] = []
        for order, fragment_index in enumerate(group["members"]):
            fragment = fragments[fragment_index]
            fragment["group_order"] = order
            language = fragment["language"]
            lane_id = f"{group['group_id']}|{language}"
            lane = lanes_by_language.setdefault(language, {
                "lane_id": lane_id,
                "language": language,
                "members": [],
            })
            if len(lane["members"]) == 0:
                lane_order.append(lane)
            lane["members"].append(fragment_index)
            fragment["lane_id"] = lane_id
            fragment["lane_rank"] = len(lane["members"]) - 1
        group["lanes"] = lane_order

        for lane in group["lanes"]:
            members = lane["members"]
            left = 0
            while left < len(members):
                first = fragments[members[left]]
                right = left + 1
                while right < len(members):
                    candidate = fragments[members[right]]
                    if (candidate["start_ms"] != first["start_ms"] or
                            candidate["end_ms"] != first["end_ms"]):
                        break
                    right += 1
                if right - left >= 2:
                    for position in range(left, right):
                        reasons = fragments[members[position]]["review_reasons"]
                        if "same_timecode_tie" not in reasons:
                            reasons.append("same_timecode_tie")
                left = right

    ordered_groups = sorted(
        groups_by_id.values(),
        key=lambda group: (group["first_stream_seq"], group["turn_id"]),
    )
    output_groups: list[dict[str, Any]] = []
    for rank, group in enumerate(ordered_groups):
        group["rank"] = rank
        starts = [fragments[index]["start_ms"] for index in group["members"]]
        ends = [fragments[index]["end_ms"] for index in group["members"]]
        for fragment_index in group["members"]:
            fragments[fragment_index]["group_rank"] = rank
        output_lanes = []
        for lane in group["lanes"]:
            output_lanes.append({
                "lane_id": lane["lane_id"],
                "language": lane["language"],
                "fragment_ids": [fragments[index]["fragment_id"] for index in lane["members"]],
            })
        output_groups.append({
            "group_id": group["group_id"],
            "turn_id": group["turn_id"],
            "group_rank": rank,
            "first_stream_seq": group["first_stream_seq"],
            "start_ms": min(starts),
            "end_ms": max(ends),
            "fragment_ids": [fragments[index]["fragment_id"] for index in group["members"]],
            "lanes": output_lanes,
        })

    for fragment in fragments:
        if fragment["revision_ids"]:
            fragment["review_reasons"].append("revision_merged")
        if fragment["boundary_role"] in ("head", "middle", "tail"):
            fragment["review_reasons"].append("batch_boundary_cut")
        if fragment["canceled"]:
            fragment["review_reasons"].append("cancel_marker")
            fragment["decision"] = "cancel"
        elif fragment["review_reasons"]:
            fragment["review_required"] = True
            fragment["decision"] = "review"
        else:
            fragment["decision"] = "accept"

    audit_events: list[dict[str, Any]] = []
    for event_index, event in enumerate(events):
        fragment_index = fragment_by_event_index.get(event_index)
        if fragment_index is None:
            fragment_index = operation_target.get(event_index)
        audit = {
            "pos": int(event["pos"]),
            "stream_seq": int(event["stream_seq"]),
            "batch_id": str(event.get("batch_id", "")),
            "event_id": str(event["event_id"]),
            "op": str(event.get("op", "upsert")),
            "turn_id": str(event.get("turn_id", "")),
            "language": str(event.get("language", "")),
            "group_id": "",
            "lane_id": "",
            "fragment_id": str(event.get("fragment_id", "")),
            "target_event_id": str(event.get("target_event_id", "")),
            "target_fragment_id": str(event.get("target_fragment_id", "")),
            "resolved_event_id": "",
            "resolved_fragment_id": "",
            "has_placement": False,
            "group_rank": 0,
            "group_order": 0,
            "lane_rank": 0,
            "revision_ids": [],
            "cancel_ids": [],
            "decision": "",
        }
        if fragment_index is not None and fragment_index < len(fragments):
            fragment = fragments[fragment_index]
            audit.update({
                "group_id": fragment["group_id"],
                "lane_id": fragment["lane_id"],
                "resolved_event_id": fragment["event_id"],
                "resolved_fragment_id": fragment["fragment_id"],
                "has_placement": True,
                "group_rank": fragment["group_rank"],
                "group_order": fragment["group_order"],
                "lane_rank": fragment["lane_rank"],
                "revision_ids": list(fragment["revision_ids"]),
                "cancel_ids": list(fragment["cancel_ids"]),
                "decision": fragment["decision"],
            })
        audit_events.append(audit)

    return {
        "schema": "ttsub.result/v1",
        "mode": "fast",
        "naive_checksum": 0,
        "batch_id": batch_id,
        "batch_seq": batch_seq,
        "input_events": len(events),
        "fragment_count": len(fragments),
        "group_count": len(output_groups),
        "groups": output_groups,
        "fragments": fragments,
        "audit_events": audit_events,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True)
    parser.add_argument("--output")
    args = parser.parse_args()
    result = build_reference(load_jsonl(args.input))
    text = json.dumps(result, ensure_ascii=False, indent=2, sort_keys=False)
    if args.output:
        Path(args.output).write_text(text + "\n", encoding="utf-8")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
