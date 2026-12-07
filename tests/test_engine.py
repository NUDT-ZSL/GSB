from __future__ import annotations

import json
from pathlib import Path

from app.engine import ArchiveReviewEngine
from app.sample_loader import SampleLoader


ROOT = Path(__file__).resolve().parents[1]


def load_state():
    payload, annotation = SampleLoader(ROOT / "sample_data").load("case_a")
    payload = json.loads(json.dumps(payload, ensure_ascii=False))
    payload["annotation"] = annotation
    return ArchiveReviewEngine().review(payload)


def test_boundary_and_sensitive_acceptance_metrics():
    state = load_state()
    metrics = state["metrics"]
    assert metrics["boundary_recall"] == 1.0
    assert metrics["boundary_precision"] == 1.0
    assert metrics["sensitive_recall"] == 1.0
    assert metrics["sensitive_precision"] == 1.0
    assert metrics["predicted_boundaries"] == [0, 3, 5, 7]


def test_shared_sentence_structure_and_oov_original_form():
    state = load_state()
    assert all(
        {"position", "word", "pos", "head_position", "relation", "original_form"}
        <= set(token)
        for sentence in state["sentences"]
        for token in sentence["tokens"]
    )
    unknown = [
        token
        for sentence in state["sentences"]
        for token in sentence["tokens"]
        if token["is_oov"]
    ]
    assert unknown
    assert all(token["original_form"] == token["word"] for token in unknown)
    assert all(token["oov_marker"] == f"[OOV:{token['original_form']}]" for token in unknown)
    assert all(
        edge["head_position"] >= -1 and edge["relation"]
        for sentence in state["sentences"]
        for edge in sentence["dependencies"]
    )


def test_cross_paragraph_reference_prevents_bad_split():
    state = load_state()
    boundary = next(
        item for item in state["boundaries"] if item["after_paragraph_index"] == 6
    )
    assert boundary["status"] == "rejected"
    assert boundary["dependency_link_strength"] >= 0.55
    assert "上述办法" in boundary["reason"]
    assert any(
        reference["word"] == "上述办法"
        for reference in boundary["cross_references"]
    )


def test_sensitive_negation_and_ambiguity_branches():
    state = load_state()
    p5 = [
        item
        for item in state["sensitive_items"]
        if item["sentence_id"] == "p5-s2"
    ]
    assert p5
    assert {item["status"] for item in p5} == {"negated"}
    assert all(item["is_sensitive"] is False for item in p5)
    assert all(item["negation_detected"] for item in p5)

    warning = next(
        item
        for item in state["sensitive_items"]
        if item["sentence_id"] == "p9-s1"
    )
    assert warning["status"] == "needs_review"
    assert warning["role_check"]["complete"] is False

    quoted = next(
        item
        for item in state["sensitive_items"]
        if item["sentence_id"] == "p9-s2" and item["matched_terms"] == ["处分"]
    )
    assert quoted["status"] == "quoted_mention"
    assert quoted["is_sensitive"] is False


def test_review_queue_covers_all_required_reasons():
    state = load_state()
    reasons = {item["reason"] for item in state["review_queue"]}
    assert {"主题渐变", "混段", "否定语境", "论元歧义"} <= reasons
    near = [
        item
        for item in state["review_queue"]
        if item["type"] == "boundary" and item["reason"] == "主题渐变"
    ]
    assert near
    assert near[0]["provisional_status"] == "confirmed"


def test_analysis_is_deterministic():
    first = load_state()
    second = load_state()
    assert first["result_fingerprint"] == second["result_fingerprint"]
    assert first["boundaries"] == second["boundaries"]
    assert first["sensitive_items"] == second["sensitive_items"]


def test_double_negative_is_queued_as_ambiguous_negation():
    payload = {
        "case_id": "AMBIG-NEG",
        "paragraphs": [
            {
                "paragraph_id": "p1",
                "text": "市档案馆不排除存在违规情形，尚待进一步核实。",
            }
        ],
        "sensitive_words": [
            {"term": "违规", "category": "违规行为", "severity": "high"}
        ],
        "sensitive_rules": [
            {
                "rule_id": "R-VIOLATION",
                "trigger_terms": ["违规"],
                "categories": ["违规行为"],
                "required_roles": {
                    "subject": ["organization"],
                    "reason": ["event"],
                },
            }
        ],
    }
    state = ArchiveReviewEngine().review(payload)
    item = next(
        item
        for item in state["sensitive_items"]
        if item["matched_terms"] == ["违规"]
    )
    assert item["status"] == "needs_review"
    assert item["evidence"]["ambiguous_negation"] is True
    assert any(
        queued["target_id"] == item["item_id"]
        and queued["reason"] == "论元歧义"
        for queued in state["review_queue"]
    )


def test_negation_scope_does_not_leak_into_positive_clause():
    payload = {
        "case_id": "NEG-SCOPE",
        "paragraphs": [
            {
                "paragraph_id": "p1",
                "text": "该同志因工作失误受到通报，未发现违规情形。",
            }
        ],
        "sensitive_words": [
            {"term": "通报", "category": "人事处分", "severity": "high"},
            {"term": "违规", "category": "违规行为", "severity": "high"},
        ],
        "sensitive_rules": [
            {
                "rule_id": "R-PERSONNEL",
                "trigger_terms": ["通报"],
                "categories": ["人事处分"],
                "required_roles": {
                    "subject": ["person"],
                    "reason": ["event"],
                },
            },
            {
                "rule_id": "R-VIOLATION",
                "trigger_terms": ["违规"],
                "categories": ["违规行为"],
                "required_roles": {"subject": ["person"]},
            },
        ],
    }
    state = ArchiveReviewEngine().review(payload)
    positive = next(
        item for item in state["sensitive_items"] if item["matched_terms"] == ["通报"]
    )
    negative = next(
        item for item in state["sensitive_items"] if item["matched_terms"] == ["违规"]
    )
    assert positive["status"] == "confirmed"
    assert positive["evidence"]["positive_hit_terms"] == ["通报"]
    assert negative["status"] == "negated"
    assert negative["evidence"]["negative_hit_terms"] == ["违规"]
