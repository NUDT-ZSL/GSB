"""Req 8: fixed-seed synthetic survey generator."""

from acoustic_inspector.generator import generate_survey, survey_to_bytes


def test_same_parameters_byte_identical():
    a = generate_survey(seed=42, scenario="mixed")
    b = generate_survey(seed=42, scenario="mixed")
    assert survey_to_bytes(a) == survey_to_bytes(b)


def test_different_seed_differs():
    a = generate_survey(seed=42, scenario="mixed")
    b = generate_survey(seed=43, scenario="mixed")
    assert survey_to_bytes(a) != survey_to_bytes(b)


def test_coexist_scenario_has_overlapping_defect_pair():
    survey = generate_survey(scenario="coexist")
    defects = survey["ground_truth"]["defects"]
    kinds = {d["kind"] for d in defects}
    assert kinds == {"reverberation", "resonance"}
    centers = [tuple(d["center"]) for d in defects]
    assert len(set(centers)) == 1  # spatially overlapping


def test_boundary_scenario_defect_carries_two_labels():
    survey = generate_survey(scenario="boundary")
    defects = survey["ground_truth"]["defects"]
    assert len(defects) == 1
    assert defects[0]["kind"] == "resonance"
    assert len(defects[0]["component_labels"]) == 2


def test_offset_injection_moves_only_that_point():
    clean = generate_survey(seed=1)
    moved = generate_survey(
        seed=1, inject_offset={"point_id": "p_0010", "dx": 0.5, "dy": -0.25}
    )
    for a, b in zip(clean["measurement_points"], moved["measurement_points"]):
        if a["point_id"] == "p_0010":
            assert abs(b["array_xy"][0] - a["array_xy"][0] - 0.5) < 1e-9
            assert abs(b["array_xy"][1] - a["array_xy"][1] + 0.25) < 1e-9
        else:
            assert a["array_xy"] == b["array_xy"]
