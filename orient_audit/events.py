"""Checkpoint arrival / departure evaluation along the sampled trajectory.

For every checkpoint the kernel evaluates:

* per-sample membership in the allowed radius disk (boundary attribution is
  driven by the declared ``radius_boundary`` rule; the generated kernel uses
  ``include`` so samples exactly on ``dist == radius`` count as inside);
* per-segment intersections of the sample-to-sample chord with the radius
  circle, using exact quadratic coefficients and the exact sign of the
  discriminant; root parameters/times are reported;
* maximal consecutive runs of inside samples and the qualifying dwell run
  (at least ``min_consecutive_inside`` samples).
"""

from __future__ import annotations

import math
from fractions import Fraction
from typing import List, Optional

from .spatial import min_distance_point_segment, num6, to_number


def circle_segment(cp: dict, p0: dict, p1: dict) -> dict:
    """Evaluate one trajectory segment against a checkpoint radius circle.

    Crossing direction is taken from the quadratic derivative sign at the
    root (negative -> entering the disk, positive -> leaving).  Roots whose
    raw parameter falls outside ``[0, 1]`` are discarded instead of being
    clamped, so a circle intersection behind a segment endpoint never
    fabricates an event.
    """
    cx, cy, radius = cp["x"], cp["y"], cp["radius"]
    radius_sq = radius * radius
    ax, ay = to_number(p0["x"]), to_number(p0["y"])
    bx, by = to_number(p1["x"]), to_number(p1["y"])

    dx, dy = bx - ax, by - ay
    fx, fy = ax - cx, ay - cy

    q0 = fx * fx + fy * fy - radius_sq
    q1 = (bx - cx) ** 2 + (by - cy) ** 2 - radius_sq
    a_coef = dx * dx + dy * dy
    b_coef = 2 * (fx * dx + fy * dy)
    c_coef = q0
    discriminant = b_coef * b_coef - 4 * a_coef * c_coef

    roots: List[dict] = []
    if a_coef > 0 and discriminant >= 0:
        sqrt_delta = math.sqrt(float(discriminant))
        b_f = float(b_coef)
        a_f = float(a_coef)
        raw_roots = [
            ("entry", (-b_f - sqrt_delta) / (2 * a_f)),
            ("exit", (-b_f + sqrt_delta) / (2 * a_f)),
        ]
        seen_t: List[float] = []
        eps = 1e-9
        for direction, t_raw in raw_roots:
            if t_raw < -eps or t_raw > 1.0 + eps:
                continue
            t_clamped = max(0.0, min(1.0, t_raw))
            if any(abs(t_clamped - old) < 1e-9 for old in seen_t):
                continue
            seen_t.append(t_clamped)
            t0 = p0["t"]
            t1 = p1["t"]
            try:
                time_value = t0 + t_clamped * (t1 - t0)
            except TypeError:
                time_value = None
            roots.append(
                {
                    "direction": "tangent" if discriminant == 0 else direction,
                    "t_param": num6(Fraction(t_clamped).limit_denominator(10**6)),
                    "time": num6(time_value) if isinstance(time_value, (int, float)) else None,
                    "at_segment_start": abs(t_clamped) < 1e-9,
                    "at_segment_end": abs(t_clamped - 1.0) < 1e-9,
                }
            )
        roots.sort(
            key=lambda item: item["t_param"]
            if isinstance(item["t_param"], (int, float))
            else 0
        )

    if a_coef > 0:
        t_star = Fraction(-b_coef, 2 * a_coef)
        if t_star < 0:
            t_star = Fraction(0)
        elif t_star > 1:
            t_star = Fraction(1)
        q_min = c_coef + b_coef * t_star + a_coef * t_star * t_star
    else:
        q_min = q0

    return {
        "seg_key": [p0["sid"], p1["sid"]],
        "t_start": p0["t"],
        "t_end": p1["t"],
        "q_start_sq_minus_r2": num6(q0),
        "q_end_sq_minus_r2": num6(q1),
        "discriminant": num6(discriminant),
        "roots": roots,
        "intersects_closed_disk": bool(q_min <= 0),
        "intersects_interior": bool(q_min < 0),
        "tangent_only": bool(discriminant == 0 and q_min >= 0),
    }


def _membership(sample: dict, cp: dict, include_boundary: bool) -> dict:
    cx, cy, radius = cp["x"], cp["y"], cp["radius"]
    dx = to_number(sample["x"]) - cx
    dy = to_number(sample["y"]) - cy
    dist_sq = dx * dx + dy * dy
    radius_sq = radius * radius
    on_boundary = dist_sq == radius_sq
    inside = (dist_sq <= radius_sq) if include_boundary else (dist_sq < radius_sq)
    return {
        "index": sample.get("_index"),
        "sid": sample["sid"],
        "t": sample["t"],
        "x": sample["x"],
        "y": sample["y"],
        "dist_sq": num6(dist_sq),
        "radius_sq": radius_sq,
        "on_boundary": bool(on_boundary),
        "inside": bool(inside),
    }


def _run_arrival_departure(run: dict, circle_by_segment: List[dict]) -> dict:
    """Derive entry/exit instants for one consecutive inside-sample run."""
    start_idx = run["start_index"]
    end_idx = run["end_index"]

    arrival = None
    if start_idx > 0:
        seg = circle_by_segment[start_idx - 1]
        entries = [
            root
            for root in seg["roots"]
            if root["direction"] == "entry" and root["time"] is not None
        ]
        if entries:
            root = min(entries, key=lambda r: float(r["t_param"]))
            arrival = {
                "time": root["time"],
                "source": "segment_crossing",
                "segment_index": start_idx - 1,
                "segment_key": seg["seg_key"],
                "t_param": root["t_param"],
            }
    if arrival is None:
        boundary = start_idx in run["boundary_indices"]
        arrival = {
            "time": run["start_t"],
            "source": "boundary_sample" if boundary else "sample",
            "sample_index": start_idx,
            "sample_sid": run["start_sid"],
        }

    departure = None
    if end_idx < len(circle_by_segment):
        seg = circle_by_segment[end_idx]
        exits = [
            root
            for root in seg["roots"]
            if root["direction"] == "exit" and root["time"] is not None
        ]
        if exits:
            root = max(exits, key=lambda r: float(r["t_param"]))
            departure = {
                "time": root["time"],
                "source": "segment_crossing",
                "segment_index": end_idx,
                "segment_key": seg["seg_key"],
                "t_param": root["t_param"],
            }
    if departure is None:
        if end_idx >= len(circle_by_segment):
            departure = {
                "time": None,
                "source": "trajectory_end_inside",
                "sample_index": end_idx,
                "sample_sid": run["end_sid"],
            }
        else:
            at_boundary = end_idx in run.get("boundary_indices", [])
            departure = {
                "time": run["end_t"],
                "source": "boundary_sample_exit" if at_boundary else "last_inside_sample",
                "sample_index": end_idx,
                "sample_sid": run["end_sid"],
            }
    return {"arrival": arrival, "departure": departure}


def analyze_checkpoint(
    cp: dict,
    points: List[dict],
    params: dict,
    circle_results: Optional[List[dict]] = None,
) -> dict:
    """Full event analysis for one checkpoint over the ordered track."""
    include_boundary = params["radius_boundary"] == "include"
    min_consecutive = params["min_consecutive_inside"]

    indexed_points = []
    for i, point in enumerate(points):
        enriched = dict(point)
        enriched["_index"] = i
        indexed_points.append(enriched)

    memberships = [_membership(point, cp, include_boundary) for point in indexed_points]

    if circle_results is None:
        circle_results = [
            circle_segment(cp, indexed_points[i], indexed_points[i + 1])
            for i in range(len(indexed_points) - 1)
        ]

    runs: List[dict] = []
    n = len(memberships)
    i = 0
    while i < n:
        if not memberships[i]["inside"]:
            i += 1
            continue
        j = i
        boundary_indices = []
        if memberships[i]["on_boundary"]:
            boundary_indices.append(i)
        while j + 1 < n and memberships[j + 1]["inside"]:
            if memberships[j]["on_boundary"]:
                boundary_indices.append(j)
            j += 1
        if memberships[j]["on_boundary"]:
            boundary_indices.append(j)
        run = {
            "start_index": i,
            "end_index": j,
            "start_sid": memberships[i]["sid"],
            "end_sid": memberships[j]["sid"],
            "start_t": memberships[i]["t"],
            "end_t": memberships[j]["t"],
            "sample_count": j - i + 1,
            "boundary_indices": sorted(set(boundary_indices)),
            "qualifies": (j - i + 1) >= min_consecutive,
        }
        timing = _run_arrival_departure(run, circle_results)
        run["arrival"] = timing["arrival"]
        run["departure"] = timing["departure"]
        runs.append(run)
        i = j + 1

    boundary_samples = [
        {
            "index": m["index"],
            "sid": m["sid"],
            "t": m["t"],
            "x": m["x"],
            "y": m["y"],
            "dist_sq": m["dist_sq"],
            "boundary_attribution": (
                "inside_per_include_rule"
                if include_boundary
                else "outside_per_exclude_rule"
            ),
            "counted_inside": m["inside"],
        }
        for m in memberships
        if m["on_boundary"]
    ]

    segment_crossings = []
    for seg_index, seg in enumerate(circle_results):
        if seg["roots"] or seg["tangent_only"]:
            segment_crossings.append(
                {
                    "segment_index": seg_index,
                    "segment_key": seg["seg_key"],
                    "time_interval": [seg["t_start"], seg["t_end"]],
                    "roots": seg["roots"],
                    "tangent_only": seg["tangent_only"],
                    "intersects_closed_disk": seg["intersects_closed_disk"],
                }
            )

    qualifying_runs = [run for run in runs if run["qualifies"]]
    primary_run = qualifying_runs[0] if qualifying_runs else None

    any_disk_contact = any(seg["intersects_closed_disk"] for seg in circle_results) or any(
        m["inside"] for m in memberships
    )
    any_boundary_contact = bool(boundary_samples) or any(
        seg["tangent_only"]
        or any(root["direction"] == "tangent" for root in seg["roots"])
        for seg in circle_results
    )

    arrival_candidates = []
    for run in runs:
        if run["arrival"].get("time") is not None:
            arrival_candidates.append(run["arrival"])
    for crossing in segment_crossings:
        for root in crossing["roots"]:
            if root["direction"] == "entry" and root["time"] is not None:
                arrival_candidates.append(
                    {
                        "time": root["time"],
                        "source": "segment_crossing",
                        "segment_index": crossing["segment_index"],
                        "segment_key": crossing["segment_key"],
                        "t_param": root["t_param"],
                    }
                )
    overall_arrival = None
    if arrival_candidates:
        overall_arrival = min(
            arrival_candidates,
            key=lambda event: (
                float(event["time"]),
                {"segment_crossing": 0, "boundary_sample": 1, "sample": 2}.get(
                    event.get("source"), 3
                ),
                event.get("segment_index", event.get("sample_index", 0)),
            ),
        )

    departure_candidates = []
    for run in runs:
        dep = run["departure"]
        if dep and dep.get("time") is not None:
            departure_candidates.append(dep)
    for crossing in segment_crossings:
        for root in crossing["roots"]:
            if root["direction"] == "exit" and root["time"] is not None:
                departure_candidates.append(
                    {
                        "time": root["time"],
                        "source": "segment_crossing",
                        "segment_index": crossing["segment_index"],
                        "segment_key": crossing["segment_key"],
                        "t_param": root["t_param"],
                    }
                )
    overall_departure = None
    if departure_candidates:
        overall_departure = max(
            departure_candidates,
            key=lambda event: (float(event["time"]), event.get("segment_index", 0)),
        )
    ended_inside = bool(memberships and memberships[-1]["inside"])

    if indexed_points:
        if len(indexed_points) > 1:
            min_distance = min(
                min_distance_point_segment(
                    cp["x"],
                    cp["y"],
                    p0["x"],
                    p0["y"],
                    p1["x"],
                    p1["y"],
                )
                for p0, p1 in zip(indexed_points, indexed_points[1:])
            )
        else:
            min_distance = math.hypot(
                indexed_points[0]["x"] - cp["x"], indexed_points[0]["y"] - cp["y"]
            )
    else:
        min_distance = None

    return {
        "cp_id": cp["cp_id"],
        "order": cp["order"],
        "center": [cp["x"], cp["y"]],
        "radius": cp["radius"],
        "radius_boundary_rule": params["radius_boundary"],
        "min_consecutive_inside": min_consecutive,
        "sample_membership": memberships,
        "dwell_runs": runs,
        "qualifying_run": primary_run,
        "passed": primary_run is not None,
        "boundary_samples": boundary_samples,
        "segment_crossings": segment_crossings,
        "overall_arrival": overall_arrival,
        "overall_departure": overall_departure,
        "ended_inside_at_track_end": ended_inside,
        "has_disk_contact": bool(any_disk_contact),
        "has_boundary_contact": bool(any_boundary_contact),
        "min_distance_to_center": num6(min_distance) if min_distance is not None else None,
        "circle_results": circle_results,
    }
