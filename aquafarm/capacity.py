"""Capacity interval index and event-time assignment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .timeutil import format_timestamp, parse_timestamp


@dataclass(frozen=True)
class CapacitySegment:
    segment_id: str
    site_id: str
    effective_start: int
    effective_end: int | None
    capacity_min: int
    capacity_max: int

    def covers(self, event_epoch: int) -> bool:
        if event_epoch < self.effective_start:
            return False
        return self.effective_end is None or event_epoch < self.effective_end

    def to_index_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "site_id": self.site_id,
            "effective_start": format_timestamp(self.effective_start),
            "effective_end": format_timestamp(self.effective_end) if self.effective_end is not None else None,
            "capacity_min": self.capacity_min,
            "capacity_max": self.capacity_max,
        }


def load_capacity_segments(rows: list[dict[str, str]]) -> list[CapacitySegment]:
    segments: list[CapacitySegment] = []
    for row in rows:
        segment_id = row["segment_id"].strip()
        site_id = row["site_id"].strip()
        start = parse_timestamp(row["effective_start"])
        end_text = (row.get("effective_end") or "").strip()
        end = parse_timestamp(end_text) if end_text else None
        capacity_min = int(float(row["capacity_min"]))
        capacity_max = int(float(row["capacity_max"]))
        if not segment_id or not site_id:
            raise ValueError(f"capacity row missing id/site: {row}")
        if end is not None and end <= start:
            raise ValueError(f"segment {segment_id} has non-positive effective range")
        if capacity_min < 0 or capacity_max < capacity_min:
            raise ValueError(f"segment {segment_id} has invalid capacity bounds")
        segments.append(
            CapacitySegment(
                segment_id=segment_id,
                site_id=site_id,
                effective_start=start,
                effective_end=end,
                capacity_min=capacity_min,
                capacity_max=capacity_max,
            )
        )
    return segments


def build_site_index(segments: list[CapacitySegment]) -> dict[str, list[CapacitySegment]]:
    index: dict[str, list[CapacitySegment]] = {}
    for segment in segments:
        index.setdefault(segment.site_id, []).append(segment)
    for site_segments in index.values():
        site_segments.sort(key=lambda item: (item.effective_start, item.segment_id))
    return index


def compile_index_payload(index: dict[str, list[CapacitySegment]]) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "interval_semantics": "[effective_start, effective_end); empty effective_end means open ended",
        "overlap_resolution": "choose candidate with latest effective_start, then deterministic segment_id",
        "sites": {
            site_id: [segment.to_index_dict() for segment in site_segments]
            for site_id, site_segments in sorted(index.items())
        },
    }


def assign_report(
    report: dict[str, Any], index: dict[str, list[CapacitySegment]]
) -> dict[str, Any]:
    """Return assignment fields for one normalized report."""

    site_id = str(report["site_id"])
    event_epoch = int(report["event_epoch"])
    candidates = [segment for segment in index.get(site_id, []) if segment.covers(event_epoch)]
    candidate_ids = [segment.segment_id for segment in candidates]

    if not candidates:
        reason = "no_capacity_interval_for_site" if site_id not in index else "event_time_outside_all_intervals"
        return {
            "assignment_status": "unmatched",
            "assigned_segment_id": "",
            "segment_capacity_min": "",
            "segment_capacity_max": "",
            "overlap_flag": False,
            "candidate_segment_ids": ";".join(candidate_ids),
            "overlap_segment_ids": "",
            "assignment_reason": reason,
        }

    chosen = max(candidates, key=lambda segment: (segment.effective_start, segment.segment_id))
    overlap = len(candidates) > 1
    return {
        "assignment_status": "matched",
        "assigned_segment_id": chosen.segment_id,
        "segment_capacity_min": chosen.capacity_min,
        "segment_capacity_max": chosen.capacity_max,
        "overlap_flag": overlap,
        "candidate_segment_ids": ";".join(candidate_ids),
        "overlap_segment_ids": ";".join(segment.segment_id for segment in candidates if segment.segment_id != chosen.segment_id),
        "assignment_reason": "overlap_latest_effective_start" if overlap else "unique_interval",
    }
