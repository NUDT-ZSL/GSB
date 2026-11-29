from __future__ import annotations

import pytest

from diveplan.errors import BusinessError
from diveplan.generate import generate_project
from diveplan.impact import build_revision_report
from diveplan.revision import apply_revisions
from diveplan.simulate import simulate_project


def test_revision_scope_and_local_vs_full():
    project = generate_project()
    report = build_revision_report(project, project["revisions"])
    assert report["status"] == "ok"
    assert report["errors"] == []
    assert report["invalidation_verification"]["matches"] is True
    assert report["local_vs_full"]["matches"] is True
    assert report["local_vs_full"]["first_divergence"] is None

    verification = report["invalidation_verification"]
    assert verification["declared_segments"] == verification["observed_changed_segments"]
    assert verification["declared_actions"] == verification["observed_changed_actions"]
    assert report["union_scope"]["segments"] == ["S2", "S3"]
    assert report["union_scope"]["actions"] == ["A3", "A4", "A5", "A6", "A8"]


def test_each_revision_maps_to_segments_actions_and_zones():
    project = generate_project()
    report = build_revision_report(project, project["revisions"])
    revisions = {item["id"]: item for item in report["revisions"]}

    assert [item["id"] for item in revisions["R1"]["affected_segments"]] == ["S2"]
    assert [item["id"] for item in revisions["R1"]["affected_actions"]] == ["A3"]
    assert "TZ_MID" in revisions["R1"]["affected_zone_ids"]

    assert [item["id"] for item in revisions["R2"]["affected_segments"]] == ["S2", "S3"]
    assert [item["id"] for item in revisions["R2"]["affected_actions"]] == [
        "A4",
        "A5",
        "A6",
    ]
    assert "TZ_DEEP" in revisions["R2"]["affected_zone_ids"]

    assert revisions["R3"]["affected_segments"] == []
    assert [item["id"] for item in revisions["R3"]["affected_actions"]] == ["A8"]
    assert revisions["R3"]["turbidity_segment_mapping"] == []

    assert [item["id"] for item in revisions["R4"]["affected_segments"]] == ["S2", "S3"]
    assert [item["id"] for item in revisions["R4"]["affected_actions"]] == ["A6"]
    assert "TZ_DEEP" in revisions["R4"]["affected_zone_ids"]


def test_local_recompute_reuses_outside_scope_and_matches():
    project = generate_project()
    report = build_revision_report(project, project["revisions"])
    local = report["local_vs_full"]
    assert local["recomputed_segments"] == ["S2", "S3"]
    assert local["recomputed_actions"] == ["A3", "A4", "A5", "A6", "A8"]
    assert local["reused_actions"] == ["A1", "A2", "A7", "A9", "A10"]
    assert all(item["match"] for item in local["node_comparisons"])
    assert all(item["match"] for item in local["segment_comparisons"])


def test_revision_flips_expected_actions():
    project = generate_project()
    baseline = simulate_project(project)
    report = build_revision_report(project, project["revisions"])
    revised_project, _applied = apply_revisions(project, project["revisions"])
    revised = simulate_project(
        revised_project,
        validate=False,
    )
    baseline_actions = {a["id"]: a for a in baseline["actions"]}
    revised_actions = {a["id"]: a for a in revised["actions"]}
    assert baseline_actions["A3"]["pass"] is False
    assert revised_actions["A3"]["pass"] is True
    assert baseline_actions["A8"]["pass"] is True
    assert revised_actions["A8"]["pass"] is False
    assert report["revised_summary"]["failure_ids"] == ["A2", "A4", "A5", "A6", "A8"]


def test_invalid_revision_value_and_path_business_codes():
    project = generate_project()
    with pytest.raises(BusinessError) as error:
        apply_revisions(
            project,
            [
                {
                    "id": "X1",
                    "type": "route_segment",
                    "target_id": "S2",
                    "path": "samples.2.depth_m",
                    "value": 30.0,
                }
            ],
        )
    assert error.value.code == "DIVE-E013"

    with pytest.raises(BusinessError) as error:
        apply_revisions(
            project,
            [
                {
                    "id": "X2",
                    "type": "route_segment",
                    "target_id": "S2",
                    "path": "samples.99.depth_m",
                    "value": 10.0,
                }
            ],
        )
    assert error.value.code == "DIVE-E012"
