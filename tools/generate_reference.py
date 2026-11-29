#!/usr/bin/env python3
"""Build an independent, deliberately small analytical reference.

This script intentionally does not import clockwork_demo. It re-parses the
JSON, applies revisions, and computes the acceptance values with closed-form
gear ratios and a direct oscillator phase count.
"""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path


TAU = 2.0 * math.pi


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    project = json.loads(
        (root / "data" / "clock_project.json").read_text(encoding="utf-8")
    )
    revisions = json.loads(
        (root / "data" / "revisions.json").read_text(encoding="utf-8")
    )
    revised_raw = apply_revisions(project, revisions)
    baseline = analyze(project)
    revised = analyze(revised_raw)
    affected_segments = first_running_suffix(project)
    reference = {
        "schema_version": "1.0",
        "generator_seed": project["generator"]["seed"],
        "source_project": "data/clock_project.json",
        "source_revisions": "data/revisions.json",
        "method": {
            "train": "closed-form tooth ratio with alternating external-mesh sign",
            "oscillator": "T = 2*pi*sqrt(I/k), releases counted by phase crossings",
            "hands": "independent angular integration from each arbor speed",
        },
        "baseline": baseline,
        "revised": revised,
        "revision_expectation": {
            "changed_mesh_id": "mesh_center_hour",
            "affected_axes": ["axis_hour"],
            "affected_branches": ["branch_motion_works"],
            "affected_segments": affected_segments,
            "unaffected_segments": [
                segment["id"]
                for segment in project["timeline"]["segments"]
                if segment["id"] not in affected_segments
            ],
        },
    }
    output_dir = root / "reference"
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "independent_reference.json"
    path.write_text(
        json.dumps(reference, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"wrote {path}")


def analyze(raw: dict) -> dict:
    units = raw["units"]
    length_scale = {"mm": 1e-3, "cm": 1e-2, "m": 1.0}[units["length"]]
    inertia_scale = {
        "kg_m2": 1.0,
        "kg_mm2": 1e-6,
        "g_cm2": 1e-7,
        "g_mm2": 1e-9,
    }[units["inertia"]]
    stiffness_scale = {
        "N_m_per_rad": 1.0,
        "N_mm_per_rad": 1e-3,
        "mN_m_per_rad": 1e-3,
    }[units["stiffness"]]
    time_scale = {"s": 1.0, "ms": 1e-3, "min": 60.0}[units["time"]]
    del length_scale

    gears = {gear["id"]: gear for gear in raw["gears"]}
    axes = {axis["id"]: axis for axis in raw["axes"]}
    meshes = {mesh["id"]: mesh for mesh in raw["meshes"]}
    children = {axis_id: [] for axis_id in axes}
    pending = {axis_id: None for axis_id in axes}
    for mesh in meshes.values():
        driver_axis = gears[mesh["driver_gear_id"]]["axis_id"]
        driven_axis = gears[mesh["driven_gear_id"]]["axis_id"]
        children[driver_axis].append((driven_axis, mesh["id"]))
        pending[driven_axis] = driver_axis

    cumulative = {axis_id: None for axis_id in axes}
    cumulative[raw["drive_root_axis_id"]] = 1.0
    order = [raw["drive_root_axis_id"]]
    index = 0
    while index < len(order):
        parent = order[index]
        index += 1
        for child, mesh_id in sorted(children[parent]):
            mesh = meshes[mesh_id]
            ratio = (
                gears[mesh["driver_gear_id"]]["teeth"]
                / gears[mesh["driven_gear_id"]]["teeth"]
            )
            sign = -1 if mesh["engagement"] == "external" else 1
            cumulative[child] = cumulative[parent] * ratio * sign
            order.append(child)

    escapement = raw["escapement"]
    inertia = escapement["inertia"] * inertia_scale
    stiffness = escapement["stiffness"] * stiffness_scale
    period = TAU * math.sqrt(inertia / stiffness)
    escape_axis = escapement["axis_id"]
    escape_rpm = (
        escapement["releases_per_period"]
        / period
        * escapement["wheel_step_angle"]
        / 360.0
        * 60.0
    )
    root_rpm = escape_rpm / cumulative[escape_axis]
    speeds = {
        axis_id: root_rpm * cumulative[axis_id] for axis_id in axes
    }

    mismatch = []
    for mesh_id, mesh in sorted(meshes.items()):
        actual = (
            gears[mesh["driver_gear_id"]]["teeth"]
            / gears[mesh["driven_gear_id"]]["teeth"]
        )
        design = raw["design_reference"]["mesh_ratios"][mesh_id]
        if not math.isclose(actual, design, rel_tol=1e-10, abs_tol=1e-12):
            mismatch.append(
                {
                    "mesh_id": mesh_id,
                    "branch_id": mesh["branch_id"],
                    "actual_ratio": actual,
                    "design_ratio": design,
                    "absolute_deviation": actual - design,
                }
            )

    state = {
        "turns": raw["timeline"]["initial_state"]["mainspring_turns"],
        "oscillating": raw["timeline"]["initial_state"]["oscillating"],
        "phase_deg": raw["timeline"]["initial_state"].get(
            "oscillator_phase", 0.0
        ),
        "angles": {
            axis_id: axis.get("initial_angle", 0.0) for axis_id, axis in axes.items()
        },
    }
    operations_by_segment: dict[str, list[dict]] = {
        segment["id"]: [] for segment in raw["timeline"]["segments"]
    }
    for operation in raw["operations"]:
        operations_by_segment[operation["segment_id"]].append(operation)
    for segment_id in operations_by_segment:
        operations_by_segment[segment_id].sort(
            key=lambda operation: operation["sequence"]
        )

    segment_reference = []
    elapsed = 0.0
    for segment in sorted(
        raw["timeline"]["segments"], key=lambda item: item["sequence"]
    ):
        for operation in operations_by_segment[segment["id"]]:
            kind = operation["type"]
            if kind == "wind":
                state["turns"] += operation["amount_turns"]
            elif kind == "start_oscillation":
                if not state["oscillating"]:
                    state["phase_deg"] = 0.0
                state["oscillating"] = True
            elif kind == "stop_oscillation":
                state["oscillating"] = False
            elif kind == "set_hands":
                target_axis = operation["target_axis_id"]
                current = state["angles"][target_axis]
                target = operation["target_angle"]
                delta = (target - current) % 360.0
                if delta > 180.0:
                    delta -= 360.0
                root_delta = delta / cumulative[target_axis]
                for axis_id in axes:
                    state["angles"][axis_id] += root_delta * cumulative[axis_id]

        duration = segment["duration"] * time_scale
        running = state["oscillating"] and state["turns"] > 1e-12
        phase_start = state["phase_deg"] % 360.0
        releases = 0
        if running:
            rate = 360.0 / period
            for release_phase in escapement["release_phases"]:
                advance = (release_phase - phase_start) % 360.0
                first = advance / rate
                if first < 1e-10:
                    first += period
                if first > duration + 1e-10:
                    continue
                releases += (
                    int(math.floor((duration - first) / period + 1e-10)) + 1
                )
            for axis_id in axes:
                state["angles"][axis_id] += speeds[axis_id] * 6.0 * duration
            state["phase_deg"] = (
                phase_start + 360.0 * duration / period
            ) % 360.0

        hands = {}
        for hand in raw["hands"]:
            hands[hand["id"]] = (
                state["angles"][hand["axis_id"]]
                + hand.get("offset_angle", 0.0)
            ) % 360.0
        segment_reference.append(
            {
                "segment_id": segment["id"],
                "sequence": segment["sequence"],
                "start_s": round(elapsed, 9),
                "end_s": round(elapsed + duration, 9),
                "running": running,
                "release_count": releases,
                "hands_deg": hands,
            }
        )
        elapsed += duration

    return {
        "period_s": period,
        "escape_wheel_rpm": escape_rpm,
        "axes": {
            axis_id: {
                "cumulative_ratio": cumulative[axis_id],
                "speed_rpm": speeds[axis_id],
                "direction_sign": (
                    1 if cumulative[axis_id] > 0 else -1
                ),
            }
            for axis_id in order
        },
        "mismatched_meshes": mismatch,
        "segments": segment_reference,
    }


def apply_revisions(project: dict, revision_file: dict) -> dict:
    result = copy.deepcopy(project)
    for revision in sorted(
        revision_file["revisions"], key=lambda item: item["order"]
    ):
        target_type = revision["target_type"]
        target_id = revision["target_id"]
        field = revision["field"]
        if target_type == "gear":
            target = next(
                item for item in result["gears"] if item["id"] == target_id
            )
        elif target_type == "escapement":
            target = result["escapement"]
            assert target["id"] == target_id
        elif target_type == "axis":
            target = next(
                item for item in result["axes"] if item["id"] == target_id
            )
        else:
            raise AssertionError(target_type)
        if target_type == "axis" and field.startswith("position_"):
            component = field.removeprefix("position_")
            current = target["position"][component]
        else:
            current = target[field]
        assert math.isclose(
            float(current),
            float(revision["old_value"]),
            rel_tol=1e-12,
            abs_tol=1e-12,
        )
        if target_type == "axis" and field.startswith("position_"):
            component = field.removeprefix("position_")
            target["position"][component] = revision["new_value"]
        else:
            target[field] = revision["new_value"]
    return result


def first_running_suffix(project: dict) -> list[str]:
    operations_by_segment: dict[str, list[dict]] = {
        segment["id"]: [] for segment in project["timeline"]["segments"]
    }
    for operation in project["operations"]:
        operations_by_segment[operation["segment_id"]].append(operation)
    turns = project["timeline"]["initial_state"]["mainspring_turns"]
    oscillating = project["timeline"]["initial_state"]["oscillating"]
    segments = sorted(
        project["timeline"]["segments"], key=lambda item: item["sequence"]
    )
    first = None
    for segment in segments:
        for operation in sorted(
            operations_by_segment[segment["id"]],
            key=lambda item: item["sequence"],
        ):
            if operation["type"] == "wind":
                turns += operation["amount_turns"]
            elif operation["type"] == "start_oscillation":
                oscillating = True
            elif operation["type"] == "stop_oscillation":
                oscillating = False
        if oscillating and turns > 0:
            first = segment["sequence"]
            break
    return [
        segment["id"] for segment in segments if segment["sequence"] >= first
    ]


if __name__ == "__main__":
    main()
