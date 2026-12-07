"""Req 5: ground-truth verification of detections and matches."""

from acoustic_inspector.evaluation import evaluate
from acoustic_inspector.generator import generate_survey
from acoustic_inspector.pipeline import run_analysis


def test_mixed_scenario_fully_consistent():
    survey = generate_survey(scenario="mixed")
    result = run_analysis(survey)
    counts = result["evaluation"]["counts"]
    assert counts["missed"] == 0
    assert counts["false_alarms"] == 0
    assert counts["mismatches"] == 0
    assert result["evaluation"]["first_inconsistent"] is None
    # position error evidence is recorded per truth defect
    assert len(result["evaluation"]["position_checks"]) == counts["truth_defects"]


def test_sparse_area_detection_is_unverifiable_not_counted():
    survey = generate_survey(scenario="boundary")
    meas_points = survey["measurement_points"]
    truth = survey["ground_truth"]["defects"]
    # a detection far from any measurement point (sparse area)
    regions = [
        {
            "region_id": "r_sparse",
            "kind": "reverberation_broadband",
            "center": [7.9, 5.9],
            "box": [7.5, 5.5, 8.0, 6.0],
        }
    ]
    # remove measurement points near that corner to make it sparse
    kept = [
        p
        for p in meas_points
        if not (p["plan_xy"][0] > 6.5 and p["plan_xy"][1] > 4.5)
    ]
    report = evaluate(regions, [], truth, kept)
    assert report["counts"]["unverifiable"] == 1
    assert report["counts"]["false_alarms"] == 0
    assert report["counts"]["mismatches"] == 0
    assert report["unverifiable_regions"][0]["region_id"] == "r_sparse"


def test_first_inconsistent_region_reports_position_evidence():
    survey = generate_survey(scenario="boundary")
    truth = survey["ground_truth"]["defects"]
    meas_points = survey["measurement_points"]
    # detected at the right place but matched to a wrong component
    regions = [
        {
            "region_id": "r_bad",
            "kind": "resonance_narrowband",
            "center": list(truth[0]["center"]),
            "box": truth[0]["box"],
        }
    ]
    matches = [
        {
            "region_id": "r_bad",
            "component_id": "steel_duct",
            "score": 0.9,
        }
    ]
    report = evaluate(regions, matches, truth, meas_points)
    assert report["counts"]["mismatches"] == 1
    first = report["first_inconsistent"]
    assert first["issue"] == "component_mismatch"
    assert first["evidence"]["position_error_m"] == 0.0
    assert first["evidence"]["predicted_label"] == "steel_duct"
    assert set(first["evidence"]["expected_labels"]) == {
        "wood_panel_a",
        "gypsum_panel_b",
    }
