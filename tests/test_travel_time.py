from __future__ import annotations

import math

import numpy as np

from seismic_exhibit.travel_time import (
    resolve_ray,
    travel_time_to_point,
    travel_times_for_depths,
)


def test_generated_expected_arrival_matches_engine(project, sample_payload):
    base = travel_time_to_point(
        project.site,
        project.source,
        project.building.foundation.x,
        project.building.foundation.depth,
    )
    assert base["time"] == sample_payload["expected"]["base_arrival_s"]
    ray = resolve_ray(
        project.site,
        project.source,
        project.building.foundation.x,
        project.building.foundation.depth,
    )
    assert ray["mode"] == sample_payload["expected"]["ray_mode"]
    assert ray["path"][0]["z"] == project.source.depth
    assert abs(ray["path"][-1]["z"] - project.building.foundation.depth) < 1e-12
    assert abs(ray["path"][-1]["x"] - project.building.foundation.x) < 1e-9
    assert math.isclose(ray["travel_time"], base["time"], rel_tol=0.0, abs_tol=1e-12)


def test_layer_interface_arrivals_are_continuous(project):
    distances = [0.0, 10.0, 43.47]
    epsilon = 1e-7
    for interface in project.site.interfaces:
        times = travel_times_for_depths(
            project.site,
            project.source.depth,
            [interface - epsilon, interface, interface + epsilon],
            distances,
        )
        assert np.all(np.isfinite(times))
        assert np.max(np.abs(times[0] - times[1])) <= 1e-6
        assert np.max(np.abs(times[1] - times[2])) <= 1e-6


def test_source_inside_layer_has_partial_segments(project):
    assert project.site.layers[0].top_depth < project.source.depth < project.site.layers[-1].bottom_depth
    ray = resolve_ray(project.site, project.source, -100.0, 0.0)
    assert ray["failure"] is False
    assert ray["travel_time"] > 0.0
    assert ray["path"][0]["x"] == project.source.x
    assert abs(ray["path"][-1]["x"] + 100.0) < 1e-8


def test_travel_time_is_monotonic_in_distance_for_each_depth(project):
    distances = np.linspace(0.0, 100.0, 51)
    depths = [0.0, project.source.depth, project.site.total_depth]
    times = travel_times_for_depths(
        project.site,
        project.source.depth,
        depths,
        distances,
    )
    for row in times:
        assert np.all(np.diff(row) >= -1e-10)

