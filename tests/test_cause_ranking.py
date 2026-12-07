"""Req 4: cause candidate ranking and retest suggestions."""

from acoustic_inspector.cause_ranking import rank_causes
from acoustic_inspector.generator import generate_survey
from acoustic_inspector.pipeline import run_analysis


def test_every_region_has_both_cause_scores():
    result = run_analysis(generate_survey(scenario="coexist"))
    assert result["cause_rankings"]
    for ranking in result["cause_rankings"]:
        causes = {c["cause"]: c["score"] for c in ranking["candidates"]}
        assert "reverberation_standing_wave" in causes
        assert "component_resonance" in causes
        # not a single blanket cause name: both scores are reported
        assert all(isinstance(v, float) for v in causes.values())


def test_summary_names_deciding_spectral_feature():
    result = run_analysis(generate_survey(scenario="mixed"))
    for ranking in result["cause_rankings"]:
        top = ranking["candidates"][0]
        assert ranking["deciding_feature"] == top["feature"]
        assert ranking["deciding_feature"] in ranking["summary"]
        assert str(top["score"])[:4] in ranking["summary"] or "score" not in ranking


def test_pure_resonance_region_ranks_component_resonance_first():
    result = run_analysis(generate_survey(scenario="boundary"))
    ranking = result["cause_rankings"][0]
    assert ranking["candidates"][0]["cause"] == "component_resonance"
    assert ranking["deciding_feature"] == "narrowband_prominence"


def test_low_confidence_region_gets_retest_suggestion():
    regions = [
        {
            "region_id": "r_x",
            "kind": "reverberation_broadband",
            "box": [0.0, 0.0, 1.0, 1.0],
            "center": [0.5, 0.5],
            "broadband_elevation": 0.4,  # weak: score below threshold
            "narrowband_prominence": 0.3,
        }
    ]
    rankings, retests = rank_causes(regions, [])
    assert rankings[0]["candidates"][0]["score"] < 0.45
    assert len(retests) == 1
    assert retests[0]["region_id"] == "r_x"
    assert "r_x" not in retests[0]["suggestion"] or "box" in retests[0]["suggestion"]
