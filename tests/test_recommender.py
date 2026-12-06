from __future__ import annotations

import json
from pathlib import Path

import pytest

from battery_lab.db import PROJECT_ROOT, LabRepository, load_config
from battery_lab.recommender import RecommendationEngine


@pytest.fixture()
def engine(tmp_path: Path) -> RecommendationEngine:
    config = load_config()
    config = dict(config)
    config["database_path"] = str(tmp_path / "battery_lab_test.sqlite3")
    repository = LabRepository(config)
    repository.initialize(reset=True)
    return RecommendationEngine(repository, config)


def test_ranking_has_config_weights_and_tie_breaker(engine: RecommendationEngine) -> None:
    result = engine.recommend("B-2026-003")
    recommendations = result["recommendations"]
    assert recommendations
    assert result["ranking_policy"]["tie_breaker"] == "test_item_id ascending"
    assert result["ranking_policy"]["weights"] == {"similarity": 0.55, "urgency": 0.25, "cost": 0.2}

    ordered = sorted(recommendations, key=lambda item: (-item["evidence_score"], item["test_item_id"]))
    assert [item["test_item_id"] for item in ordered] == [
        item["test_item_id"] for item in recommendations
    ]
    for item in recommendations:
        breakdown = item["score_breakdown"]
        assert {"similarity_score", "urgency_score", "cost_penalty", "total"} <= set(breakdown)
        assert breakdown["total"] == item["evidence_score"]


def test_rule_exclusions_are_audited_by_rule_id(engine: RecommendationEngine) -> None:
    result = engine.recommend("B-2026-010")
    exclusions = {item["test_item_id"]: item for item in result["excluded_candidates"]}

    assert exclusions["T-002"]["exclusion_rule_ids"] == ["RULE-CYCLE-T-002"]
    assert exclusions["T-002"]["exclusion_rules"][0]["reason_code"] == "CYCLE_RANGE_NO_OVERLAP"
    assert "RULE-CHEM-T-003" in exclusions["T-003"]["exclusion_rule_ids"]
    assert any(
        rule["reason_code"] == "CHEMISTRY_MISMATCH"
        for rule in exclusions["T-003"]["exclusion_rules"]
    )


def test_no_same_chemistry_basis_is_explicit(engine: RecommendationEngine) -> None:
    result = engine.recommend("B-2026-019")
    assert result["basis_status"] == "NO_SAME_CHEMISTRY_EVIDENCE"
    assert result["same_chemistry_case_count"] == 0
    assert result["recommendations"] == []
    assert "静默空列表" in result["basis_message"]


def test_low_confidence_observations_cover_temperature_and_platform(engine: RecommendationEngine) -> None:
    no_temperature = engine.recommend("B-2026-020")
    reasons = {item["reason"] for item in no_temperature["suggested_observations"]}
    assert "missing_temperature_observations" in reasons

    too_short = engine.recommend("B-2026-022")
    reasons = {item["reason"] for item in too_short["suggested_observations"]}
    assert "insufficient_cycles_for_platform_stability" in reasons
    assert too_short["recommendations"]
    assert any(item["low_confidence"] for item in too_short["recommendations"])


def test_evidence_chain_references_persisted_cases_and_modes(engine: RecommendationEngine) -> None:
    result = engine.recommend("B-2026-002")
    recommendation = result["recommendations"][0]
    chain = recommendation["evidence_chain"]
    assert chain["adopted_case_ids"] == recommendation["supporting_case_ids"]
    assert chain["matched_features"]
    assert chain["cases"]

    repository = engine.repository
    for case_id in chain["adopted_case_ids"]:
        assert repository.get_case(case_id) is not None
    for mode in chain["failure_modes"]:
        assert repository.get_failure_mode(mode["failure_mode_id"]) is not None

    for feature in chain["matched_features"]:
        assert feature["case_ids"]
        assert set(feature["case_ids"]) <= set(chain["adopted_case_ids"])
        assert feature["normalized_value"] is not None


def test_known_failure_labels_are_covered_by_recommendations(engine: RecommendationEngine) -> None:
    with (PROJECT_ROOT / "data" / "samples" / "known_failure_labels.json").open(
        "r", encoding="utf-8"
    ) as handle:
        labels = json.load(handle)["labels"]

    for label in labels:
        result = engine.recommend(label["batch_id"])
        by_id = {item["test_item_id"]: item for item in result["recommendations"]}
        expected = [item for item in label["expected_test_items"] if item in by_id]
        assert expected, label["batch_id"]
        matching_mode = any(
            mode["failure_mode_id"] == label["known_failure_mode"]
            for item in expected
            for mode in by_id[item]["failure_modes"]
        )
        assert matching_mode, label["batch_id"]
