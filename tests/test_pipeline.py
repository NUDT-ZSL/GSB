from __future__ import annotations

import copy
import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

import numpy as np
import pytest

from blade_inspection.centerline import build_centerline
from blade_inspection.errors import GeometryError, PipelineError, SchemaError, VersionError
from blade_inspection.mesh import TriangleMesh
from blade_inspection.pipeline import AnalysisOptions, analyze_sample
from blade_inspection.runner import run_new_snapshot
from blade_inspection.sample_gen import generate_sample
from blade_inspection.schema import validate_sample
from blade_inspection.snapshot import snapshot_dir, validate_version_request
from blade_inspection.util import write_json


@pytest.fixture(scope="module")
def critical_raw() -> dict:
    return generate_sample(seed=42, scenario="critical")


@pytest.fixture(scope="module")
def critical_analysis(critical_raw: dict) -> dict:
    sample = validate_sample(copy.deepcopy(critical_raw))
    return analyze_sample(sample, AnalysisOptions())


def test_generator_is_deterministic_and_complete() -> None:
    first = generate_sample(seed=123, scenario="critical")
    second = generate_sample(seed=123, scenario="critical")
    assert first["sample_digest"] == second["sample_digest"]
    assert first["mesh"]["vertices"] == second["mesh"]["vertices"]
    assert first["path"]["points"] == second["path"]["points"]
    assert len(first["deformation"]["vertex_displacements"]) == len(first["mesh"]["vertices"])
    assert first["cylinder_truth"]["radius"] > 0
    assert first["cylinder_truth"]["analytic_widths"]
    assert first["cylinder_truth"]["analytic_joins"]
    assert set(first["mesh"]["regions"][0]) == {"region", "x_range"}


def test_missing_field_returns_e_schema_with_field_path(critical_raw: dict) -> None:
    broken = copy.deepcopy(critical_raw)
    broken["path"].pop("connections")
    with pytest.raises(SchemaError) as caught:
        validate_sample(broken)
    error = caught.value
    assert error.code == "E_SCHEMA"
    assert error.field_path == "path.connections"


def test_displacement_count_returns_e_geom(critical_raw: dict) -> None:
    broken = copy.deepcopy(critical_raw)
    broken["deformation"]["vertex_displacements"].pop()
    with pytest.raises(GeometryError) as caught:
        validate_sample(broken)
    error = caught.value.as_dict()
    assert error["code"] == "E_GEOM"
    assert error["region"] == "all"
    assert error["field_path"] == "deformation.vertex_displacements"
    assert error["details"]["mesh_vertices"] != error["details"]["displacement_count"]


def test_connection_cycle_returns_e_geom(critical_raw: dict) -> None:
    broken = copy.deepcopy(critical_raw)
    points = broken["path"]["points"]
    broken["path"]["connections"].append([points[-1]["index"], points[0]["index"]])
    with pytest.raises(GeometryError) as caught:
        validate_sample(broken)
    assert caught.value.code == "E_GEOM"
    assert "cycle" in caught.value.message.lower()
    assert caught.value.path_segment_index is not None


def test_non_monotonic_path_indices_and_width_layers(critical_raw: dict) -> None:
    broken = copy.deepcopy(critical_raw)
    broken["path"]["points"][1]["index"] = 0
    with pytest.raises(GeometryError) as caught:
        validate_sample(broken)
    assert caught.value.field_path == "path.points[1].index"

    broken = copy.deepcopy(critical_raw)
    broken["stroke"]["layers"][1]["half_width"] = 0.20
    with pytest.raises(GeometryError) as caught:
        validate_sample(broken)
    assert caught.value.field_path == "stroke.layers[1].half_width"
    assert caught.value.region == "all"


def test_unknown_path_region_returns_region_and_segment(critical_raw: dict) -> None:
    broken = copy.deepcopy(critical_raw)
    broken["path"]["points"][6]["region"] = "does-not-exist"
    with pytest.raises(GeometryError) as caught:
        validate_sample(broken)
    assert caught.value.region == "does-not-exist"
    assert caught.value.path_segment_index in {4, 5, 6}
    assert caught.value.path_segment_id is not None


def test_cylinder_analytic_truth(critical_analysis: dict, critical_raw: dict) -> None:
    check = critical_analysis["verification"]["cylinder_analytic"]
    assert check["passed"]
    assert check["failed_count"] == 0
    for expected in critical_raw["cylinder_truth"]["analytic_widths"]:
        actual = next(
            item
            for item in check["items"]
            if item["check"] == "width"
            and item["layer_id"] == expected["layer_id"]
            and item["path_point_index"] == expected["path_point_index"]
        )
        assert actual["actual"] == pytest.approx(expected["analytic_width"], abs=1e-9)
    turn = critical_raw["cylinder_truth"]["turn_angle_rad"]
    analytic_ratio = 1.0 / math.cos(turn * 0.5)
    for expected in critical_raw["cylinder_truth"]["analytic_joins"]:
        if expected["path_point_index"] == 1:
            actual = next(
                item
                for item in check["items"]
                if item["check"] == "miter"
                and item["layer_id"] == expected["layer_id"]
                and item["path_point_index"] == 1
            )
            assert actual["method"] == "miter"
            assert actual["classification"] == "outer"
            assert actual["actual"] == pytest.approx(
                expected["analytic_miter_amount"], abs=1e-4
            )
            assert expected["miter_ratio"] == pytest.approx(analytic_ratio, abs=1e-9)


def test_critical_detections_are_complete_and_located(critical_analysis: dict) -> None:
    critical = critical_analysis["verification"]["critical_fixture"]
    assert critical["required"]
    assert critical["passed"]
    detections = critical_analysis["detections_after"]
    self_intersections = [item for item in detections if item["kind"] == "self_intersection"]
    width_jumps = [item for item in detections if item["kind"] == "width_jump"]
    gaps = [item for item in detections if item["kind"] == "coverage_gap"]
    assert self_intersections
    assert width_jumps
    assert gaps
    assert all(len(item["intersection"]) == 3 for item in self_intersections)
    assert all(item["segment_indices"] for item in self_intersections)
    assert all(item["before_width"] != item["after_width"] for item in width_jumps)
    assert all(item["arc_length_end"] >= item["arc_length_start"] for item in gaps)
    comparison = critical_analysis["detection_comparison"]
    assert comparison["counts"]["new"] > 0
    assert comparison["materially_changed_segments"]
    assert any(item["relation"] == "new_after_deformation" for item in comparison["differences"])


def test_region_report_arc_weighting(critical_analysis: dict) -> None:
    report = critical_analysis["region_report"]
    assert report["arc_weighting_consistency"]["passed"]
    assert report["arc_length_consistency"]["passed"]
    assert report["over_limit_regions"] == ["main"]
    main = report["regions"]["main"]["combined"]
    assert main["weighted_rms"] > report["deviation_threshold"]
    assert main["max_abs_deviation"] > report["deviation_threshold"]
    assert main["over_limit_segment_ids"]
    for region in report["regions"].values():
        for layer in region["layers"]:
            assert layer["arc_length"] >= 0
            assert layer["weighted_rms"] >= 0
            expected_count = len(layer["segment_aggregates"])
            assert expected_count > 0


def test_projection_failure_marks_segment(critical_raw: dict) -> None:
    raw = copy.deepcopy(critical_raw)
    raw["path"]["points"][12]["position"][2] += 10.0
    sample = validate_sample(raw)
    mesh = TriangleMesh(
        sample.vertices_after,
        sample.triangles,
        {
            "radius": sample.data["cylinder_truth"]["radius"],
            "cylinder_range": sample.data["cylinder_truth"]["cylinder_range"],
        },
    )
    centerline = build_centerline(sample, mesh)
    failed = {item["segment_index"] for item in centerline["failed_projection_segments"]}
    assert {11, 12}.issubset(failed)


def test_diagnostic_view_files(tmp_path: Path, critical_raw: dict) -> None:
    sample_path = tmp_path / "sample"
    write_json(sample_path / "sample.json", critical_raw)
    output = tmp_path / "output"
    result = run_new_snapshot(
        sample_path=sample_path,
        out_dir=output,
        version=1,
        options=AnalysisOptions(),
    )
    svg = Path(result["files"]["svg"])
    html = Path(result["files"]["html"])
    assert svg.exists() and html.exists()
    root = ET.parse(svg).getroot()
    assert root.tag.endswith("svg")
    assert "self-intersection" in svg.read_text(encoding="utf-8")
    assert (output / "detection_list.json").exists()
    assert (output / "stroke_geometry.json").exists()


def test_incremental_snapshots_and_version_errors(tmp_path: Path, critical_raw: dict) -> None:
    sample_path = tmp_path / "sample"
    write_json(sample_path / "sample.json", critical_raw)
    output = tmp_path / "output"
    v1 = run_new_snapshot(
        sample_path=sample_path,
        out_dir=output,
        version=1,
        options=AnalysisOptions(),
    )
    assert v1["snapshot_version"] == 1

    adjustment_dir = tmp_path / "adjustments"
    width_adjustment = adjustment_dir / "width.json"
    write_json(
        width_adjustment,
        {"width_segment_updates": [{"segment_index": 12, "start_scale": 0.52, "end_scale": 0.66}]},
    )
    v2 = run_new_snapshot(
        sample_path=sample_path,
        out_dir=output,
        version=2,
        options=AnalysisOptions(),
        adjustment_path=width_adjustment,
    )
    assert v2["incremental_vs_full_passed"] is True
    comparison = json.loads((output / "incremental_vs_full.json").read_text())
    assert comparison["max_vertex_difference"] == 0.0
    assert comparison["max_width_difference"] == 0.0
    assert comparison["region_integral_comparison"]["passed"]
    snapshot = json.loads((snapshot_dir(output, 2) / "snapshot.json").read_text())
    assert snapshot["affected_sections"]["directly_affected_segments"] == [12]
    assert snapshot["affected_sections"]["affected_segments"] == [11, 12, 13]

    region_adjustment = adjustment_dir / "region.json"
    write_json(
        region_adjustment,
        {
            "deformation_region_updates": [
                {"region": "tip", "set": {"fold": 0.10, "twist": 0.09}}
            ]
        },
    )
    v3 = run_new_snapshot(
        sample_path=sample_path,
        out_dir=output,
        version=3,
        options=AnalysisOptions(),
        adjustment_path=region_adjustment,
    )
    assert v3["incremental_vs_full_passed"] is True
    snapshot3 = json.loads((snapshot_dir(output, 3) / "snapshot.json").read_text())
    assert "tip" in snapshot3["affected_sections"]["affected_regions"]

    point = critical_raw["path"]["points"][12]["position"]
    path_adjustment = adjustment_dir / "path.json"
    write_json(
        path_adjustment,
        {
            "path_point_updates": [
                {
                    "index": 12,
                    "position": [point[0] + 0.02, point[1] + 0.03, point[2] + 0.01],
                }
            ]
        },
    )
    v4 = run_new_snapshot(
        sample_path=sample_path,
        out_dir=output,
        version=4,
        options=AnalysisOptions(),
        adjustment_path=path_adjustment,
    )
    assert v4["incremental_vs_full_passed"] is True
    assert v4["snapshot_versions"] == [1, 2, 3, 4]

    with pytest.raises(VersionError) as out_of_order:
        validate_version_request(output, 1, has_adjustment=False)
    assert out_of_order.value.code == "E_VERSION"

    with pytest.raises(VersionError) as skipped:
        validate_version_request(output, 6, has_adjustment=True)
    assert skipped.value.missing_versions == [5]

    empty_output = tmp_path / "empty_output"
    with pytest.raises(VersionError) as missing_prior:
        validate_version_request(empty_output, 2, has_adjustment=True)
    assert missing_prior.value.missing_versions == [1]

    gapped_output = tmp_path / "gapped_output"
    (gapped_output / "snapshots" / "v0002").mkdir(parents=True)
    write_json(gapped_output / "snapshots" / "v0002" / "snapshot.json", {"snapshot_version": 2})
    with pytest.raises(VersionError) as incomplete:
        validate_version_request(gapped_output, 3, has_adjustment=False)
    assert incomplete.value.missing_versions == [1]


def test_severe_fixture_keeps_critical_findings() -> None:
    sample = validate_sample(generate_sample(seed=7, scenario="severe"))
    analysis = analyze_sample(sample, AnalysisOptions())
    assert analysis["verification"]["critical_fixture"]["passed"]
    assert analysis["verification"]["cylinder_analytic"]["passed"]
    assert any(
        item["kind"] == "width_jump" for item in analysis["detections_after"]
    )
