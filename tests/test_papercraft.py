from __future__ import annotations

import json
from pathlib import Path

from papercraft.acceptance import run_acceptance
from papercraft.generator import generate_samples
from papercraft.geometry import generate_geometry
from papercraft.parser import parse_plan
from papercraft.validation import validate_plan_data


def test_generated_samples_cover_all_required_categories(tmp_path: Path) -> None:
    sample_dir = tmp_path / "samples"
    paths = generate_samples(sample_dir, seed=20261207)
    assert len(paths) == 6

    categories = {}
    for path in paths:
        data = json.loads(path.read_text(encoding="utf-8"))
        categories[data["ground_truth"]["category"]] = data
        issues = validate_plan_data(data)
        errors = [issue for issue in issues if issue.severity == "error"]
        if data["ground_truth"]["expected_valid"]:
            assert not errors, (path.name, [(i.code, i.message) for i in errors])
        else:
            assert errors

    assert "closed_normal" in categories
    assert "connection_reference_out_of_range" in categories
    assert "angle_over_limit" in categories
    assert "texture_break" in categories
    assert "closure_failure" in categories
    assert "schema_malformed" in categories


def test_normal_cube_has_exact_closure_and_ninety_degree_angles(tmp_path: Path) -> None:
    sample_dir = tmp_path / "samples"
    generate_samples(sample_dir)
    plan_path = sample_dir / "PC-NORMAL-001.plan.json"
    plan = parse_plan(json.loads(plan_path.read_text(encoding="utf-8")), plan_path)
    result = generate_geometry(plan, closure_tolerance_mm=1e-9)

    assert len(result.connection_results) == 12
    for record in result.connection_results:
        assert record["raw_max_error_mm"] < 1e-9
        assert abs(record["actual_angle_deg"] - 90.0) < 1e-9

    cube_corners = {
        "V1_1": (1.0, 1.0, 0.0),
        "V2_1": (2.0, 1.0, 0.0),
        "V2_2": (2.0, 2.0, 0.0),
        "V1_2": (1.0, 2.0, 0.0),
    }
    base_points = result.face_points[0]
    for vertex_id, expected in cube_corners.items():
        assert all(abs(a - b) < 1e-9 for a, b in zip(base_points[vertex_id], expected))


def test_full_acceptance_suite_passes(tmp_path: Path) -> None:
    result = run_acceptance(tmp_path, seed=20261207)
    failed = [check for check in result["checks"] if not check["ok"]]
    assert result["ok"], failed
    assert len(result["checks"]) >= 90
