from __future__ import annotations

from typing import Any

from .models import ZoneDesign
from .utils import round_number, stable_hash


def selection_context_digest(
    zone: ZoneDesign,
    transition_duration_s: float,
    total_duration_limit_s: float | None = None,
) -> str:
    effective_limit = (
        zone.total_duration_limit_s
        if total_duration_limit_s is None
        else total_duration_limit_s
    )
    return stable_hash(
        {
            "requirements": [requirement.signature() for requirement in zone.requirements],
            "unresolved_requirements": list(zone.unresolved_requirements),
            "total_duration_limit_s": effective_limit,
            "min_shot_duration_s": zone.min_shot_duration_s,
            "preferred_time_slots": list(zone.preferred_time_slots),
            "transition_duration_s": transition_duration_s,
        },
        length=32,
    )


def clip_id(
    zone_id: str,
    requirement_id: str,
    asset_id: str,
    start_frame: int,
    end_frame: int,
    encode_profile: dict[str, Any],
) -> str:
    return "clip-" + stable_hash(
        {
            "zone_id": zone_id,
            "requirement_id": requirement_id,
            "asset_id": asset_id,
            "start_frame": start_frame,
            "end_frame": end_frame,
            "encode_profile": encode_profile,
        },
        length=20,
    )


def build_timeline(
    entries: list[dict[str, Any]],
    transition_duration_s: float,
    min_shot_duration_s: float,
) -> dict[str, Any]:
    transition = float(transition_duration_s)
    durations = [float(entry["encoded_duration_s"]) for entry in entries]
    total_duration = sum(durations) - max(0, len(entries) - 1) * transition
    prefix: list[float] = []
    running = 0.0
    for duration in durations:
        running += duration
        prefix.append(running)
    centers = [
        prefix[index] - (index + 0.5) * transition
        for index in range(max(0, len(entries) - 1))
    ]
    transitions: list[dict[str, Any]] = []
    timeline_entries: list[dict[str, Any]] = []

    for index, entry in enumerate(entries):
        if index > 0:
            center = centers[index - 1]
            transitions.append(
                {
                    "transition_index": index - 1,
                    "between_clip_ids": [entries[index - 1]["clip_id"], entry["clip_id"]],
                    "start_s": round_number(center - transition / 2.0),
                    "end_s": round_number(center + transition / 2.0),
                    "center_s": round_number(center),
                    "duration_s": round_number(transition),
                }
            )
        start = 0.0 if index == 0 else centers[index - 1]
        end = total_duration if index == len(entries) - 1 else centers[index]
        effective = end - start
        timeline_entries.append(
            {
                "clip_id": entry["clip_id"],
                "zone_id": entry["zone_id"],
                "timeline_start_s": round_number(start),
                "timeline_end_s": round_number(end),
                "effective_duration_s": round_number(effective),
                "meets_min_shot_duration": effective + 1e-6 >= min_shot_duration_s,
                "transition_in_index": index - 1 if index else None,
                "transition_out_index": index if index < len(entries) - 1 else None,
            }
        )
    zone_windows: list[dict[str, Any]] = []
    for zone_id in dict.fromkeys(entry["zone_id"] for entry in entries):
        zone_entries = [
            (entry, timing)
            for entry, timing in zip(entries, timeline_entries)
            if entry["zone_id"] == zone_id
        ]
        first_timing = zone_entries[0][1]
        last_timing = zone_entries[-1][1]
        zone_windows.append(
            {
                "zone_id": zone_id,
                "label": zone_id,
                "marker_start_s": first_timing["timeline_start_s"],
                "marker_end_s": last_timing["timeline_end_s"],
                "clip_count": len(zone_entries),
            }
        )

    positions_continuous = True
    for index in range(1, len(timeline_entries)):
        if abs(
            timeline_entries[index]["timeline_start_s"]
            - timeline_entries[index - 1]["timeline_end_s"]
        ) > 1e-5:
            positions_continuous = False
    transition_windows_ordered = all(
        transitions[index]["start_s"] >= transitions[index - 1]["end_s"] - 1e-5
        and transitions[index]["center_s"] > transitions[index - 1]["center_s"]
        for index in range(1, len(transitions))
    )
    return {
        "total_duration_s": round_number(total_duration),
        "transition_duration_s": round_number(transition),
        "minimum_shot_duration_s": round_number(min_shot_duration_s),
        "clip_timing": timeline_entries,
        "transitions": transitions,
        "zone_windows": zone_windows,
        "continuity": {
            "clip_positions_continuous": positions_continuous,
            "transition_windows_continuous": transition_windows_ordered,
            "all_shots_meet_min_duration": all(
                item["meets_min_shot_duration"] for item in timeline_entries
            ),
        },
    }
