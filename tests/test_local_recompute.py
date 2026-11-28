from __future__ import annotations

import copy

from seismic_exhibit.engine import ProjectEngine
from seismic_exhibit.models import parse_project


def _run_change(raw_project, mutate, field):
    changed = copy.deepcopy(raw_project)
    mutate(changed)
    engine = ProjectEngine(parse_project(raw_project))
    computation = engine.update(
        parse_project(changed),
        changed_fields=[field],
    )
    verification = engine.verify_against_full()
    return computation, verification


def test_deep_layer_velocity_change_is_exact_and_reuses_early_slice(raw_project):
    def mutate(payload):
        payload["site"]["layers"][3]["vs"] *= 1.08

    computation, verification = _run_change(
        raw_project,
        mutate,
        "site.layers[3].vs",
    )
    assert verification["all_checks_passed"] is True
    assert computation.result_source == "local"
    assert computation.recompute["reused_slice_ids"]
    assert computation.recompute["recomputed_slice_ids"]
    assert computation.recompute["affected_depth_range"][1] > (
        raw_project["site"]["layers"][3]["top_depth"]
    )


def test_source_position_change_is_exact_and_recomputes_geometry(raw_project):
    def mutate(payload):
        payload["source"]["depth"] = 32.0

    computation, verification = _run_change(
        raw_project,
        mutate,
        "source.depth",
    )
    assert verification["all_checks_passed"] is True
    assert computation.recompute["travel_times_recomputed"] is True
    assert computation.recompute["reused_slice_ids"] == []
    assert computation.structure.onset_within_tolerance is True


def test_source_crosses_multiple_layer_interfaces(raw_project):
    def mutate(payload):
        payload["source"]["depth"] = 5.0

    computation, verification = _run_change(
        raw_project,
        mutate,
        "source.depth",
    )
    assert verification["all_checks_passed"] is True
    assert verification["local_vs_full"]["local_response_start_time"] == (
        verification["local_vs_full"]["full_response_start_time"]
    )
    assert computation.structure.onset_within_tolerance is True


def test_damping_change_reuses_wavefield_but_recomputes_base_prefix(raw_project):
    def mutate(payload):
        payload["site"]["layers"][1]["damping"] = 0.06

    computation, verification = _run_change(
        raw_project,
        mutate,
        "site.layers[1].damping",
    )
    assert verification["all_checks_passed"] is True
    assert computation.recompute["travel_times_recomputed"] is False
    assert len(computation.recompute["reused_slice_ids"]) == len(
        raw_project["time"]["slices"]
    )
    assert computation.recompute["response_recomputed_from_index"] > 0


def test_floor_stiffness_change_reuses_snapshots_and_recomputes_structure(raw_project):
    def mutate(payload):
        payload["building"]["floors"][2]["story_stiffness"] *= 1.1

    computation, verification = _run_change(
        raw_project,
        mutate,
        "building.floors[2].story_stiffness",
    )
    assert verification["all_checks_passed"] is True
    assert computation.recompute["amplification_recomputed"] is False
    assert len(computation.recompute["reused_slice_ids"]) == len(
        raw_project["time"]["slices"]
    )
    assert computation.structure.onset_within_tolerance is True


def test_boundary_source_interface_and_foundation_edge(raw_project):
    def mutate(payload):
        payload["source"]["depth"] = 23.27
        payload["building"]["foundation"]["x"] = -100.0

    computation, verification = _run_change(
        raw_project,
        mutate,
        "boundary.scenario",
    )
    assert verification["all_checks_passed"] is True
    assert computation.boundary_handling()["source_on_layer_interface"] is True
    assert computation.boundary_handling()["foundation_on_lateral_edge"] is True
    assert computation.structure.onset_within_tolerance is True
    geometry = computation.snapshots[4].geometry
    assert any(item["left_clipped"] or item["right_clipped"] for item in geometry)

