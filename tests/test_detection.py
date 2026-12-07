"""Req 2: defect candidate detection on the registered maps."""

import math

from acoustic_inspector.generator import generate_survey
from acoustic_inspector.pipeline import run_analysis


def _dist(a, b):
    return math.hypot(a[0] - b[0], a[1] - b[1])


def test_overlapping_anomalies_yield_two_independent_boxes():
    result = run_analysis(generate_survey(scenario="coexist"))
    target = (1.75, 4.45)
    near = [r for r in result["regions"] if _dist(r["center"], target) < 0.8]
    kinds = {r["kind"] for r in near}
    assert kinds == {"reverberation_broadband", "resonance_narrowband"}
    # two independent boxes, not one merged candidate
    assert len(near) == 2
    assert near[0]["region_id"] != near[1]["region_id"]


def test_boxes_reported_in_plan_coordinates_near_truth():
    survey = generate_survey(scenario="mixed")
    result = run_analysis(survey)
    for defect in survey["ground_truth"]["defects"]:
        kind = {
            "reverberation": "reverberation_broadband",
            "resonance": "resonance_narrowband",
        }[defect["kind"]]
        matches = [
            r
            for r in result["regions"]
            if r["kind"] == kind and _dist(r["center"], defect["center"]) < 0.8
        ]
        assert matches, f"no {kind} region near {defect['center']}"
        box = matches[0]["box"]
        assert box[0] <= defect["center"][0] <= box[2]
        assert box[1] <= defect["center"][1] <= box[3]


def test_resonance_region_reports_peak_band_and_strength():
    result = run_analysis(generate_survey(scenario="coexist"))
    resonance = [r for r in result["regions"] if r["kind"] == "resonance_narrowband"]
    assert resonance
    # steel duct material resonates at 630 Hz
    assert resonance[0]["peak_band_hz"] == 630
    assert resonance[0]["strength"] > 0
    reverberation = [r for r in result["regions"] if r["kind"] == "reverberation_broadband"]
    assert reverberation[0]["peak_band_hz"] is None
