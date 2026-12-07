"""Tests for deterministic exact-character coverage tiers."""

from __future__ import annotations

from legal_verify.coverage import exact_coverage, evaluate_position_coverage

CLAUSE = (
    "当事人一方不履行合同义务或者履行合同义务不符合约定的，应当承担继续履行、"
    "采取补救措施或者赔偿损失等违约责任。"
)


def test_full_verbatim_claim_is_support():
    result = exact_coverage(CLAUSE, CLAUSE)
    assert result.label == "支持"
    assert result.ratio == 1.0
    assert result.covered_units == result.total_units
    assert result.evidence_text


def test_verbatim_fragments_plus_extra_is_partial():
    claim = CLAUSE + "。系统还主张惩罚性赔偿一倍。"
    result = exact_coverage(claim, CLAUSE)
    assert result.label == "部分支持"
    assert 0.0 < result.ratio < 1.0
    assert any(not span["matched"] for span in result.evidence)


def test_unrelated_claim_is_unsupported_even_with_shared_words():
    claim = "出租人应当按照约定将租赁物交付承租人，并保持租赁物符合用途。"
    result = exact_coverage(claim, CLAUSE)
    assert result.label == "不支持"
    assert result.ratio == 0.0


def test_negation_is_not_promoted_by_similarity():
    result = exact_coverage("当事人不承担违约责任", CLAUSE)
    assert result.label == "不支持"


def test_empty_clause_text_is_unsupported_with_reason():
    result = exact_coverage("任何主张", "")
    assert result.label == "不支持"
    assert "正文为空" in result.reason


def test_out_of_range_position_is_unsupported():
    version = {
        "version_no": "v3",
        "provisions": [
            {"locator": "第一款", "text": "第一款正文"},
            {"locator": "第二款", "text": "第二款正文"},
        ],
    }
    result = evaluate_position_coverage(version, "第三款", "主张")
    assert result.label == "不支持"
    assert "越界" in result.reason
    assert "第一款" in result.available_positions


def test_numeric_position_index_and_empty_second_clause():
    version = {
        "version_no": "v2",
        "provisions": [
            {"locator": "第一款", "text": "有效正文"},
            {"locator": "第二款", "text": "   "},
        ],
    }
    assert evaluate_position_coverage(version, 1, "有效正文").label == "支持"
    empty = evaluate_position_coverage(version, 2, "任意主张")
    assert empty.label == "不支持"
    assert "正文为空" in empty.reason
    out = evaluate_position_coverage(version, 9, "任意主张")
    assert out.label == "不支持" and "越界" in out.reason
