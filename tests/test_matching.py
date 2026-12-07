"""Req 3: region-to-component candidate matching."""

from acoustic_inspector.generator import generate_survey
from acoustic_inspector.pipeline import run_analysis


def _region_matches(result, region_id):
    return [m for m in result["matches"] if m["region_id"] == region_id]


def test_boundary_defect_keeps_multiple_candidates_uncertain():
    result = run_analysis(generate_survey(scenario="boundary"))
    resonance = [
        r for r in result["regions"] if r["kind"] == "resonance_narrowband"
    ]
    assert len(resonance) == 1
    matches = _region_matches(result, resonance[0]["region_id"])
    components = {m["component_id"] for m in matches}
    # both adjacent components are kept, not hard-assigned to the nearest
    assert {"wood_panel_a", "gypsum_panel_b"} <= components
    flagged = [m for m in matches if m["boundary_uncertain"]]
    assert len(flagged) >= 2


def test_resonance_region_matches_correct_component_top_score():
    result = run_analysis(generate_survey(scenario="coexist"))
    resonance = [
        r for r in result["regions"] if r["kind"] == "resonance_narrowband"
    ][0]
    matches = sorted(
        _region_matches(result, resonance["region_id"]),
        key=lambda m: m["score"],
        reverse=True,
    )
    assert matches[0]["component_id"] == "steel_duct"
    assert 0.0 <= matches[0]["score"] <= 1.0
    # the steel (630 Hz) reference closely matches the region signature
    assert matches[0]["spectral_similarity"] > 0.6


def test_match_pairs_carry_score_components():
    result = run_analysis(generate_survey(scenario="mixed"))
    assert result["matches"]
    for match in result["matches"]:
        assert set(match) == {
            "region_id",
            "component_id",
            "distance_m",
            "geo_score",
            "spectral_similarity",
            "score",
            "boundary_uncertain",
        }
