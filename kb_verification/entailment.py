"""Transparent statement-to-evidence entailment scoring."""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

from .text_utils import (
    TermStatistics,
    clamp,
    content_terms,
    strip_citations,
)


SUPPORT_LEVELS = ("强支持", "部分支持", "不支持", "存在矛盾")
SUPPORT_WEIGHTS = {
    "term_coverage": 0.60,
    "negation_consistency": 0.25,
    "number_unit_consistency": 0.15,
}

NUMERIC_RE = re.compile(
    r"(?P<num>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>万元|元/晚|元/人天|元/人|元/天|元每晚|元每人每晚|元|%|％|"
    r"个工作日|工作日|小时|分钟|天|日|年|月|人|次|倍)?"
)

NEGATION_RE = re.compile(
    r"无需|不需要|不得|不能|未能|没有|并未|禁止|取消|并非|不是|未(?!来)|不(?!再)"
)

ANTONYM_PAIRS = [
    ("高于", "低于"),
    ("提高", "降低"),
    ("增加", "减少"),
    ("允许", "禁止"),
    ("需要", "无需"),
]


def _canonical_number(value: float) -> int | float:
    return int(value) if float(value).is_integer() else round(value, 6)


def _normalize_number_unit(raw_unit: str | None) -> tuple[str, float]:
    unit = (raw_unit or "").strip()
    if unit == "万元":
        return "currency", 10000.0
    if unit in {"元/晚", "元每晚", "元每人每晚"}:
        return "currency_night", 1.0
    if unit in {"元/人天", "元/人", "元/天"}:
        return "currency_person", 1.0
    if unit.startswith("元"):
        return "currency", 1.0
    if unit in {"%", "％"}:
        return "percent", 1.0
    if unit in {"个工作日", "工作日"}:
        return "workday", 1.0
    if unit in {"天", "日"}:
        return "day", 1.0
    if unit == "小时":
        return "hour", 1.0
    if unit == "分钟":
        return "minute", 1.0
    if unit == "年":
        return "year", 1.0
    if unit == "月":
        return "month", 1.0
    if unit == "人":
        return "person", 1.0
    if unit == "次":
        return "count", 1.0
    if unit == "倍":
        return "multiple", 1.0
    return "number", 1.0


def extract_numeric_facts(text: str) -> list[dict]:
    """Extract numeric values and normalize common Chinese units."""

    value = strip_citations(text)
    facts: list[dict] = []
    for match in NUMERIC_RE.finditer(value):
        raw_number = match.group("num")
        raw_unit = match.group("unit")
        number = float(raw_number)
        family, multiplier = _normalize_number_unit(raw_unit)
        normalized = _canonical_number(number * multiplier)
        facts.append(
            {
                "raw": match.group(0).strip(),
                "value": normalized,
                "family": family,
                "unit": raw_unit or "",
            }
        )
    return facts


def _families_compatible(left: str, right: str) -> bool:
    if left == right:
        return True
    generic_currency = "currency"
    if left == generic_currency and right.startswith("currency_"):
        return True
    if right == generic_currency and left.startswith("currency_"):
        return True
    return False


def _facts_match(statement_fact: dict, evidence_fact: dict) -> bool:
    return (
        statement_fact["value"] == evidence_fact["value"]
        and _families_compatible(
            statement_fact["family"], evidence_fact["family"]
        )
    )


def _negation_profile(text: str) -> dict:
    value = strip_citations(text)
    value = value.replace("是否", "")
    value = value.replace("不同", "").replace("不再", "")
    for phrase in ("不断", "不仅", "不论", "不管", "不错", "不等"):
        value = value.replace(phrase, "")
    cues = NEGATION_RE.findall(value)
    return {
        "negative": len(cues) % 2 == 1,
        "count": len(cues),
        "cues": sorted(Counter(cues).items()),
    }


def _antonym_conflict(statement: str, evidence: str) -> tuple[bool, list[str]]:
    conflicts: list[str] = []
    for left, right in ANTONYM_PAIRS:
        if (left in statement and right in evidence) or (
            right in statement and left in evidence
        ):
            conflicts.append(f"{left}/{right}")
    return bool(conflicts), conflicts


def evaluate_entailment(
    statement: str,
    evidence_text: str,
    statistics: TermStatistics,
    lexicon: set[str],
) -> dict:
    """Score term coverage, negation polarity, and number/unit agreement."""

    statement_clean = strip_citations(statement)
    evidence_clean = strip_citations(evidence_text)
    statement_terms = content_terms(statement_clean, lexicon)
    evidence_terms = content_terms(evidence_clean, lexicon)
    coverage, matched_terms, missing_terms = statistics.weighted_overlap(
        statement_terms, evidence_terms
    )
    statement_numbers = extract_numeric_facts(statement_clean)
    evidence_numbers = extract_numeric_facts(evidence_clean)
    if not statement_terms and statement_numbers:
        # A terse numeric atom such as "800元。" has no lexical terms; its
        # numeric component carries the evidence signal instead of being
        # penalized twice by zero term coverage.
        coverage = 1.0

    statement_negation = _negation_profile(statement_clean)
    evidence_negation = _negation_profile(evidence_clean)
    negation_match = statement_negation["negative"] == evidence_negation["negative"]
    antonym_conflict, antonym_details = _antonym_conflict(
        statement_clean, evidence_clean
    )
    negation_score = 1.0 if negation_match and not antonym_conflict else 0.0

    number_conflict = False
    number_reason = "no_statement_numbers"
    if statement_numbers:
        if not evidence_numbers:
            number_score = 0.0
            number_reason = "evidence_has_no_number"
        else:
            missing_numbers = [
                fact
                for fact in statement_numbers
                if not any(
                    _facts_match(fact, evidence_fact)
                    for evidence_fact in evidence_numbers
                )
            ]
            if not missing_numbers:
                number_score = 1.0
                number_reason = "all_numbers_and_units_match"
            else:
                same_family = any(
                    _families_compatible(
                        missing["family"], evidence_fact["family"]
                    )
                    for missing in missing_numbers
                    for evidence_fact in evidence_numbers
                )
                same_value_other_family = any(
                    missing["value"] == evidence_fact["value"]
                    and not _families_compatible(
                        missing["family"], evidence_fact["family"]
                    )
                    for missing in missing_numbers
                    for evidence_fact in evidence_numbers
                )
                number_score = 0.0
                number_conflict = same_family or same_value_other_family
                number_reason = (
                    "numeric_value_or_unit_mismatch"
                    if number_conflict
                    else "evidence_does_not_contain_statement_number"
                )
    else:
        number_score = 1.0
        number_reason = "statement_has_no_number"

    score = (
        SUPPORT_WEIGHTS["term_coverage"] * coverage
        + SUPPORT_WEIGHTS["negation_consistency"] * negation_score
        + SUPPORT_WEIGHTS["number_unit_consistency"] * number_score
    )
    score = clamp(score)

    conflict = (not negation_match) or antonym_conflict or number_conflict
    if conflict:
        support_level = "存在矛盾"
    elif score >= 0.78 and coverage >= 0.80:
        support_level = "强支持"
    elif score >= 0.48:
        support_level = "部分支持"
    else:
        support_level = "不支持"

    gap_reasons: list[str] = []
    if missing_terms:
        gap_reasons.append("term_missing:" + ",".join(missing_terms[:8]))
    if not negation_match:
        gap_reasons.append("negation_polarity_mismatch")
    if antonym_conflict:
        gap_reasons.append("antonym_conflict:" + ",".join(antonym_details))
    if number_reason in {
        "evidence_has_no_number",
        "numeric_value_or_unit_mismatch",
        "evidence_does_not_contain_statement_number",
    }:
        gap_reasons.append(number_reason)
    if support_level == "不支持" and not gap_reasons:
        gap_reasons.append("low_weighted_term_coverage")

    return {
        "score": round(score, 4),
        "support_level": support_level,
        "conflict": bool(conflict),
        "gap_reasons": gap_reasons,
        "components": {
            "term_coverage": {
                "score": round(coverage, 4),
                "weight": SUPPORT_WEIGHTS["term_coverage"],
                "matched_terms": matched_terms,
                "missing_terms": missing_terms,
            },
            "negation_consistency": {
                "score": negation_score,
                "weight": SUPPORT_WEIGHTS["negation_consistency"],
                "statement": statement_negation,
                "evidence": evidence_negation,
            },
            "number_unit_consistency": {
                "score": number_score,
                "weight": SUPPORT_WEIGHTS["number_unit_consistency"],
                "statement_numbers": statement_numbers,
                "evidence_numbers": evidence_numbers,
                "reason": number_reason,
            },
        },
    }


def aggregate_support(citation_results: Iterable[dict]) -> dict:
    """Aggregate multiple citation-level results into one statement conclusion."""

    results = list(citation_results)
    if not results:
        return {
            "support_level": "不支持",
            "score": 0.0,
            "aggregation_rule": "no_citation",
            "citation_levels": [],
            "has_conflict": False,
        }

    levels = [result["support_level"] for result in results]
    scores = [float(result["score"]) for result in results]
    if "强支持" in levels:
        level = "强支持"
        rule = "任一引用强支持"
    elif "部分支持" in levels:
        level = "部分支持"
        rule = "无强支持，至少一个引用部分支持"
    elif "存在矛盾" in levels:
        level = "存在矛盾"
        rule = "无支持性引用，至少一个引用存在矛盾"
    else:
        level = "不支持"
        rule = "所有引用均不支持"

    return {
        "support_level": level,
        "score": round(max(scores), 4),
        "aggregation_rule": rule,
        "citation_levels": levels,
        "has_conflict": "存在矛盾" in levels,
    }


def is_supporting(level: str) -> bool:
    return level in {"强支持", "部分支持"}

