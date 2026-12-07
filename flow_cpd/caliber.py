"""Cross-reference detected segments with caliber version changes.

Each caliber event is matched against segments in two ways:

* ``interior``  - the effective month lies strictly inside the segment;
* ``boundary``  - the event is within ``caliber_boundary_months`` of a
  segment start/end, i.e. the change coincides with a detected boundary.

Segments matching a caliber event are flagged for review so a measurement
change is not misreported as a genuine flow anomaly.
"""

from __future__ import annotations

from .config import DetectConfig
from .detection import Segment
from .monthutil import month_diff


def annotate(segments: list[Segment],
             caliber_events: list[tuple[int, str, float]],
             config: DetectConfig) -> list[Segment]:
    for seg in segments:
        matches = []
        for event_month, version, shift in caliber_events:
            relation = _relation(seg, event_month, config)
            if relation is None:
                continue
            matches.append({
                "event_month": event_month,
                "version": version,
                "shift": float(shift),
                "relation": relation,
                "distance_to_start": month_diff(
                    seg.start_month, event_month),
                "distance_to_end": month_diff(
                    event_month, seg.end_month),
            })
        seg.caliber_matches = matches
    return segments


def _relation(seg: Segment, event_month: int,
              config: DetectConfig) -> str | None:
    near = config.caliber_boundary_months
    dist_start = abs(month_diff(seg.start_month, event_month))
    dist_end = abs(month_diff(seg.end_month, event_month))
    if dist_start <= near or dist_end <= near:
        return "boundary"
    if seg.start_month < event_month < seg.end_month:
        return "interior"
    return None


def review_list(segments: list[Segment]) -> list[dict]:
    """Segments needing manual review because of a caliber association."""
    items = []
    for seg in segments:
        if not seg.caliber_matches:
            continue
        relations = {m["relation"] for m in seg.caliber_matches}
        if "interior" in relations:
            advice = ("caliber change inside segment: verify whether the "
                      "anomaly is a measurement artifact")
        else:
            advice = ("caliber change on segment boundary: confirm the "
                      "change point is not the caliber switch")
        items.append({
            "segment_index": seg.index,
            "start_month": seg.start_month,
            "end_month": seg.end_month,
            "category": seg.category,
            "anomaly_score": round(seg.anomaly_score, 4),
            "relations": sorted(relations),
            "events": seg.caliber_matches,
            "advice": advice,
        })
    return items


def caliber_event_months(caliber_table: dict, station: str):
    schedule = caliber_table.get(station, [])
    # Only events carrying an actual measurement offset change the observed
    # series; version bumps with zero shift are bookkeeping, not confounders.
    return [(month, version, shift)
            for month, version, shift in schedule[1:] if shift != 0.0]
