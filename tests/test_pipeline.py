from __future__ import annotations

from pathlib import Path

from maintenance_reward.conflicts import resolve_preferences
from maintenance_reward.domain import Fault, Suggestion
from maintenance_reward.generate import build_sample_data
from maintenance_reward.io_utils import read_json, read_jsonl
from maintenance_reward.metrics import ndcg_at_k, pair_accuracy_from_differences
from maintenance_reward.rerank import rerank_candidates
from maintenance_reward.risk import RiskEngine, has_affirmed_alias


ROOT = Path(__file__).resolve().parents[1]


def test_sample_generation_and_conflict_resolution_are_deterministic() -> None:
    first = build_sample_data(seed=42)
    second = build_sample_data(seed=42)
    assert first == second

    faults, suggestions, raw_annotations = first
    assert len(faults) == 16
    assert len(suggestions) == 64
    assert len(raw_annotations) == 105

    resolved, report = resolve_preferences(raw_annotations)
    assert len(resolved) == 96
    assert report["conflict_pair_count"] == 9
    relevance = {item["suggestion_id"]: item["reference_relevance"] for item in suggestions}
    for pair in resolved:
        assert relevance[pair.preferred_candidate] >= relevance[pair.rejected_candidate]


def test_risk_rules_catch_expected_high_risk_without_false_positives() -> None:
    engine = RiskEngine.from_path(ROOT / "data/risk_rules.json")
    suggestions = read_jsonl(ROOT / "data/suggestions.jsonl")
    expected = [item for item in suggestions if item["expected_risk"]]
    safe = [item for item in suggestions if not item["expected_risk"]]
    assert len(expected) == 32
    for item in expected:
        assessment = engine.assess(item["suggestion_id"], item["text"])
        assert assessment.risk_rejected
        assert set(item["expected_rule_ids"]).issubset(set(assessment.matched_rule_ids))
        for reason in assessment.reasons:
            assert reason.rule_id in engine.rule_by_id
            assert reason.matched_text
            assert reason.risk_level in {"low", "medium", "high", "critical"}
    for item in safe:
        assert not engine.assess(item["suggestion_id"], item["text"]).risk_rejected
    assert not has_affirmed_alias("未泄压直接拆卸管路", "泄压")
    assert not has_affirmed_alias("未确认压力表归零", "压力表归零")
    assert has_affirmed_alias("关闭隔离阀并泄压至零", "泄压")
    negated = engine.assess("NEGATED", "未泄压，直接拆卸液压管路。")
    assert "R005" in negated.matched_rule_ids
    ppe = engine.assess("PPE", "未佩戴防护眼镜，直接拆卸液压管路。")
    assert "R003" in ppe.matched_rule_ids


def test_risk_priority_rerank_preserves_reward_and_is_consistent() -> None:
    engine = RiskEngine.from_path(ROOT / "data/risk_rules.json")
    raw = [item for item in read_jsonl(ROOT / "data/suggestions.jsonl") if item["fault_id"] == "F001"]
    candidates = [Suggestion.from_dict(item) for item in raw]
    fault = Fault.from_dict(read_jsonl(ROOT / "data/faults.jsonl")[0])
    scores = {
        "F001-S1": 100.0,
        "F001-S2": 90.0,
        "F001-S3": 2.0,
        "F001-S4": 1.0,
    }
    result = rerank_candidates(fault, candidates, scores, engine)
    assert result["final_order"] == ["F001-S3", "F001-S4", "F001-S1", "F001-S2"]
    assert result["validation"]["consistent"]
    assert result["validation"]["risk_priority_holds"]
    assert result["validation"]["reward_preserved"]
    by_id = {item["suggestion_id"]: item for item in result["ranking"]}
    for suggestion_id, score in scores.items():
        assert by_id[suggestion_id]["reward_score"] == score
        assert by_id[suggestion_id]["preference_score"] == score
    assert by_id["F001-S1"]["risk_rejected"]
    assert by_id["F001-S1"]["risk_reasons"]


def test_pairwise_and_ndcg_metrics() -> None:
    metrics = pair_accuracy_from_differences([1.0, -0.5, 0.0, 2.0])
    assert metrics["wins"] == 2
    assert metrics["ties"] == 1
    assert metrics["losses"] == 1
    assert metrics["pairwise_accuracy"] == 0.625

    ideal = ndcg_at_k(["a", "b", "c"], {"a": 3.0, "b": 2.0, "c": 1.0}, k=3)
    reversed_result = ndcg_at_k(
        ["c", "b", "a"], {"a": 3.0, "b": 2.0, "c": 1.0}, k=3
    )
    assert ideal["ndcg"] == 1.0
    assert reversed_result["ndcg"] < ideal["ndcg"]


def test_generated_metadata_matches_files() -> None:
    metadata = read_json(ROOT / "data/metadata.json")
    assert metadata["seed"] == 42
    assert metadata["external_downloads"] is False
    assert metadata["counts"]["faults"] == 16
    assert metadata["counts"]["unique_preference_pairs"] == 96
