from __future__ import annotations

import importlib.util
from pathlib import Path

from seismic_exhibit.models import parse_project
from seismic_exhibit.travel_time import travel_time_to_point

ROOT = Path(__file__).resolve().parents[1]


def _generator_module():
    path = ROOT / "scripts" / "generate_sample.py"
    spec = importlib.util.spec_from_file_location("generate_sample", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def test_sample_is_reproduced_by_repository_generator(sample_payload):
    generator = _generator_module()
    regenerated = generator.build_project(20261129)
    assert regenerated == sample_payload


def test_sample_expected_arrival_is_analytic(sample_payload):
    project = parse_project(sample_payload)
    base = travel_time_to_point(
        project.site,
        project.source,
        project.building.foundation.x,
        project.building.foundation.depth,
    )
    assert base["time"] == sample_payload["expected"]["base_arrival_s"]

