from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Interval:
    start: int
    end: int

    def contains(self, frame: int) -> bool:
        return self.start <= frame <= self.end

    def as_list(self) -> list[int]:
        return [self.start, self.end]


@dataclass(frozen=True)
class TimelineSentence:
    sentence_id: str
    body_start: int
    body_end: int
    transition_start: int | None
    transition_end: int | None
    transition_target: str | None
    duration_frames: int
    char_count: int
    rhythm_weight: float
    time_budget_seconds: float


def char_count(text: str) -> int:
    return sum(1 for char in text if not char.isspace())


def round_half_up(value: float) -> int:
    return int(math.floor(value + 0.5))


def sentence_duration(project: dict[str, Any], sentence: dict[str, Any]) -> int:
    timing = project["timing"]
    if "duration_frames" in sentence:
        return int(sentence["duration_frames"])
    seconds = char_count(sentence["translation"]) / float(timing["chars_per_second"])
    seconds *= float(sentence["rhythm_weight"])
    frames = math.ceil(seconds * float(project["fps"]))
    return max(int(timing["min_sentence_frames"]), frames)


def _anchor_interval(anchor: list[float], body_start: int, body_end: int) -> Interval:
    span = body_end - body_start
    start = body_start + round_half_up(anchor[0] * span)
    end = body_start + round_half_up(anchor[1] * span)
    start = min(body_end, max(body_start, start))
    end = min(body_end, max(body_start, end))
    if end < start:
        start, end = end, start
    return Interval(start, end)


def _subtract(intervals: list[Interval], removed: Interval) -> list[Interval]:
    result: list[Interval] = []
    for interval in intervals:
        if removed.end < interval.start or removed.start > interval.end:
            result.append(interval)
            continue
        if interval.start < removed.start:
            result.append(Interval(interval.start, removed.start - 1))
        if interval.end > removed.end:
            result.append(Interval(removed.end + 1, interval.end))
    return [interval for interval in result if interval.start <= interval.end]


def _collect_ranges(intervals: list[Interval]) -> list[list[int]]:
    if not intervals:
        return []
    ordered = sorted(intervals, key=lambda item: (item.start, item.end))
    merged = [ordered[0]]
    for interval in ordered[1:]:
        previous = merged[-1]
        if interval.start <= previous.end + 1:
            merged[-1] = Interval(previous.start, max(previous.end, interval.end))
        else:
            merged.append(interval)
    return [item.as_list() for item in merged]


def _add_decision(
    decisions: list[dict[str, Any]],
    event_id: str,
    winner_event_id: str,
    loser_event_id: str,
    winner: str,
    loser: str,
    before: list[Interval],
    after: list[Interval],
    contested: Interval,
) -> None:
    decisions.append(
        {
            "event_id": event_id,
            "winner": winner,
            "winner_event_id": winner_event_id,
            "loser": loser,
            "loser_event_id": loser_event_id,
            "contested_start": contested.start,
            "contested_end": contested.end,
            "contested_frames": list(range(contested.start, contested.end + 1)),
            "ranges_before": _collect_ranges(before),
            "ranges_after": _collect_ranges(after),
            "action": "higher_priority_event_keeps_contested_integer_frames",
        }
    )


def build_timeline(project: dict[str, Any]) -> dict[str, Any]:
    cursor = 0
    timeline_sentences: list[TimelineSentence] = []
    sentence_by_id = {sentence["id"]: sentence for sentence in project["sentences"]}
    ordered_sentences = list(project["sentences"])
    default_transition = int(project["timing"]["default_transition_frames"])

    for index, sentence in enumerate(ordered_sentences):
        duration = sentence_duration(project, sentence)
        body_start = cursor
        body_end = body_start + duration - 1
        cursor = body_end + 1
        transition_spec = sentence.get("transition_after") or {}
        transition_frames = int(transition_spec.get("frames", default_transition))
        transition_start: int | None = None
        transition_end: int | None = None
        target = transition_spec.get("target")
        if target is None and index + 1 < len(ordered_sentences):
            target = ordered_sentences[index + 1]["id"]
        if transition_frames > 0 and target is not None:
            transition_start = cursor
            transition_end = cursor + transition_frames - 1
            cursor = transition_end + 1
        seconds = (
            duration / float(project["fps"])
            if "duration_frames" in sentence
            else char_count(sentence["translation"]) / float(project["timing"]["chars_per_second"]) * float(sentence["rhythm_weight"])
        )
        timeline_sentences.append(
            TimelineSentence(
                sentence_id=sentence["id"],
                body_start=body_start,
                body_end=body_end,
                transition_start=transition_start,
                transition_end=transition_end,
                transition_target=target,
                duration_frames=duration,
                char_count=char_count(sentence["translation"]),
                rhythm_weight=float(sentence["rhythm_weight"]),
                time_budget_seconds=seconds,
            )
        )

    frame_count = cursor
    frame_segments: list[dict[str, Any]] = [
        {"kind": "unassigned", "sentence_id": None, "owner_sentence_id": None} for _ in range(frame_count)
    ]
    for item in timeline_sentences:
        for frame in range(item.body_start, item.body_end + 1):
            frame_segments[frame] = {
                "kind": "sentence",
                "sentence_id": item.sentence_id,
                "owner_sentence_id": item.sentence_id,
            }
        if item.transition_start is not None and item.transition_end is not None:
            for frame in range(item.transition_start, item.transition_end + 1):
                frame_segments[frame] = {
                    "kind": "transition",
                    "sentence_id": item.transition_target,
                    "owner_sentence_id": item.sentence_id,
                }

    timeline_map = {item.sentence_id: item for item in timeline_sentences}
    subtitle_events: list[dict[str, Any]] = []
    hotspot_events: list[dict[str, Any]] = []
    decisions: list[dict[str, Any]] = []
    hotspots_by_sentence: dict[str, list[dict[str, Any]]] = {}
    for hotspot in project.get("hotspots", []):
        hotspots_by_sentence.setdefault(hotspot["sentence_id"], []).append(hotspot)

    for sentence in ordered_sentences:
        item = timeline_map[sentence["id"]]
        subtitle = sentence["subtitle"]
        subtitle_interval = _anchor_interval(subtitle["anchor"], item.body_start, item.body_end)
        subtitle_ranges = [subtitle_interval]
        sentence_hotspots = sorted(
            hotspots_by_sentence.get(sentence["id"], []),
            key=lambda value: (int(value.get("race_priority", 0)), str(value["id"])),
        )
        hotspot_entries: list[dict[str, Any]] = []
        for hotspot in sentence_hotspots:
            requested = _anchor_interval(hotspot["anchor"], item.body_start, item.body_end)
            hotspot_entries.append(
                {
                    "hotspot": hotspot,
                    "requested": requested,
                    "ranges": [requested],
                }
            )

        winner_is_hotspot = project["race_policy"]["winner"] == "hotspot"
        if winner_is_hotspot:
            for entry in hotspot_entries:
                for subtitle_range in list(subtitle_ranges):
                    overlap_start = max(subtitle_range.start, entry["requested"].start)
                    overlap_end = min(subtitle_range.end, entry["requested"].end)
                    if overlap_start > overlap_end:
                        continue
                    overlap = Interval(overlap_start, overlap_end)
                    before = list(subtitle_ranges)
                    subtitle_ranges = _subtract(subtitle_ranges, overlap)
                    _add_decision(
                        decisions,
                        subtitle["event_id"],
                        entry["hotspot"]["id"],
                        subtitle["event_id"],
                        "hotspot",
                        subtitle["event_id"],
                        before,
                        subtitle_ranges,
                        overlap,
                    )
        else:
            for entry in hotspot_entries:
                for hotspot_range in list(entry["ranges"]):
                    overlap_start = max(subtitle_interval.start, hotspot_range.start)
                    overlap_end = min(subtitle_interval.end, hotspot_range.end)
                    if overlap_start > overlap_end:
                        continue
                    overlap = Interval(overlap_start, overlap_end)
                    before = list(entry["ranges"])
                    entry["ranges"] = _subtract(entry["ranges"], overlap)
                    _add_decision(
                        decisions,
                        entry["hotspot"]["id"],
                        subtitle["event_id"],
                        entry["hotspot"]["id"],
                        "subtitle",
                        entry["hotspot"]["id"],
                        before,
                        entry["ranges"],
                        overlap,
                    )

        subtitle_events.append(
            {
                "event_id": subtitle["event_id"],
                "sentence_id": sentence["id"],
                "text": subtitle["text"],
                "anchor": list(subtitle["anchor"]),
                "requested": subtitle_interval.as_list(),
                "ranges": _collect_ranges(subtitle_ranges),
                "active_frames": sum(interval.end - interval.start + 1 for interval in subtitle_ranges),
                "suppressed": not subtitle_ranges,
            }
        )
        for entry in hotspot_entries:
            hotspot = entry["hotspot"]
            hotspot_events.append(
                {
                    "hotspot_id": hotspot["id"],
                    "sentence_id": sentence["id"],
                    "label": hotspot.get("label", hotspot["id"]),
                    "anchor": list(hotspot["anchor"]),
                    "requested": entry["requested"].as_list(),
                    "ranges": _collect_ranges(entry["ranges"]),
                    "active_frames": sum(interval.end - interval.start + 1 for interval in entry["ranges"]),
                    "suppressed": not entry["ranges"],
                    "polygon": hotspot["polygon"],
                    "jump_to": hotspot.get("jump_to"),
                    "race_priority": int(hotspot.get("race_priority", 0)),
                }
            )

    coverage = [0] * frame_count
    for frame, segment in enumerate(frame_segments):
        if segment["kind"] != "unassigned":
            coverage[frame] += 1
    uncovered = [index for index, count in enumerate(coverage) if count == 0]
    overlaps = [index for index, count in enumerate(coverage) if count > 1]

    return {
        "fps": float(project["fps"]),
        "frame_count": frame_count,
        "race_policy": dict(project["race_policy"]),
        "sentences": [
            {
                "sentence_id": item.sentence_id,
                "body_range": [item.body_start, item.body_end],
                "transition_range": (
                    [item.transition_start, item.transition_end]
                    if item.transition_start is not None and item.transition_end is not None
                    else None
                ),
                "transition_owner": item.sentence_id if item.transition_start is not None else None,
                "transition_target": item.transition_target,
                "duration_frames": item.duration_frames,
                "char_count": item.char_count,
                "rhythm_weight": item.rhythm_weight,
                "time_budget_seconds": round(item.time_budget_seconds, 9),
            }
            for item in timeline_sentences
        ],
        "transitions": [
            {
                "owner_sentence_id": item.sentence_id,
                "target_sentence_id": item.transition_target,
                "range": [item.transition_start, item.transition_end],
            }
            for item in timeline_sentences
            if item.transition_start is not None and item.transition_end is not None
        ],
        "subtitle_events": subtitle_events,
        "hotspot_events": hotspot_events,
        "race_decisions": decisions,
        "frame_segments": frame_segments,
        "integrity": {
            "contiguous": not uncovered and not overlaps,
            "uncovered_frames": uncovered,
            "overlap_frames": overlaps,
        },
    }


def interval_lookup(timeline: dict[str, Any]) -> tuple[dict[str, list[list[int]]], dict[str, list[list[int]]]]:
    subtitles = {event["event_id"]: event["ranges"] for event in timeline["subtitle_events"]}
    hotspots = {event["hotspot_id"]: event["ranges"] for event in timeline["hotspot_events"]}
    return subtitles, hotspots


def frame_event_state(timeline: dict[str, Any], frame: int) -> tuple[str | None, list[str]]:
    subtitle_id: str | None = None
    for event in timeline["subtitle_events"]:
        if any(start <= frame <= end for start, end in event["ranges"]):
            subtitle_id = event["event_id"]
            break
    hotspot_ids = [
        event["hotspot_id"]
        for event in timeline["hotspot_events"]
        if any(start <= frame <= end for start, end in event["ranges"])
    ]
    return subtitle_id, hotspot_ids
