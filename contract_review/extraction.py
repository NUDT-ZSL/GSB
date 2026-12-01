from __future__ import annotations

import re
from typing import Any

from .config import ClauseType
from .normalization import (
    chinese_number,
    percent_value,
    sentence_split,
    split_sentences_with_offsets,
    to_number,
)


def _keyword_score(text: str, keywords: list[str], weight: int) -> tuple[int, list[str]]:
    score = 0
    matched: list[str] = []
    for keyword in keywords:
        if keyword and keyword in text:
            occurrences = text.count(keyword)
            score += weight * min(occurrences, 3)
            matched.append(keyword)
    return score, matched


def classify_clause(
    title: str, body: str, clause_types: list[ClauseType]
) -> tuple[ClauseType | None, int, list[str], list[dict[str, Any]]]:
    candidates: list[tuple[int, int, ClauseType, list[str]]] = []
    for order, clause_type in enumerate(clause_types):
        heading_score, heading_matches = _keyword_score(
            title, clause_type.heading_keywords or clause_type.keywords, 6
        )
        body_score, body_matches = _keyword_score(body, clause_type.keywords, 1)
        exact_bonus = 0
        if title and title.strip() == clause_type.label:
            exact_bonus = 8
        score = heading_score + body_score + exact_bonus
        if score <= 0:
            continue
        matched = list(dict.fromkeys(heading_matches + body_matches))
        candidates.append((score, -order, clause_type, matched))
    candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
    if not candidates:
        return None, 0, [], []
    best_score = candidates[0][0]
    tied = [item for item in candidates if item[0] == best_score]
    ambiguity = [
        {
            "clause_type": item[2].type_id,
            "label": item[2].label,
            "score": item[0],
        }
        for item in tied[1:]
    ]
    winner = candidates[0]
    return winner[2], winner[0], winner[3], ambiguity


def _best_quote(body: str, extractor: str, elements: dict[str, Any] | None = None) -> str:
    sentences = split_sentences_with_offsets(body)
    if not sentences:
        return body.strip()
    if extractor == "rent":
        terms = ("租金", "递增", "调整", "评估价", "市场价", "%", "百分之")
    elif extractor == "termination":
        terms = ("终止", "解除", "违约", "逾期", "拖欠")
    else:
        terms = ()
    best: tuple[int, int, str] = (-1, 0, sentences[0][0])
    for offset, (sentence, _char_offset) in enumerate(sentences):
        score = sum(2 if term in sentence else 0 for term in terms)
        score += len(sentence) // 80
        candidate = (score, -offset, sentence)
        if candidate[0] > best[0]:
            best = candidate
    return best[2]


def _extract_rent(body: str) -> tuple[dict[str, Any], list[str]]:
    elements: dict[str, Any] = {}
    used_required: list[str] = []
    amount_patterns = [
        re.compile(
            r"(?P<prefix>月租金|年租金|租金总额|总租金|租金)"
            r"[^。；\n]{0,24}?(?:为|是|按|共计|合计)?\s*"
            r"(?:人民币|RMB|CNY|￥|¥)?\s*"
            r"(?P<value>\d[\d,]*(?:\.\d+)?)\s*(?P<unit>万元|元)"
            r"(?:\s*/\s*(?P<period>月|年))?",
            re.IGNORECASE,
        )
    ]
    for pattern in amount_patterns:
        match = pattern.search(body)
        if not match:
            continue
        value = to_number(match.group("value"))
        unit = match.group("unit")
        if value is not None and unit == "万元":
            value *= 10000
        period = match.group("period") or ("月" if "月租金" in match.group("prefix") else "")
        elements["rent_amount"] = {
            "value": value,
            "currency": "CNY",
            "unit": "元",
            "period": period,
            "raw": match.group(0).strip(),
        }
        used_required.append("rent_amount")
        break

    rate, rate_raw = percent_value(body)
    if rate is not None:
        elements["adjustment_rate"] = {
            "value": rate,
            "unit": "%",
            "raw": rate_raw,
        }
    method: str | None = None
    method_label: str | None = None
    method_raw: str | None = None
    if re.search(r"市场评估价|市场评估|评估价|市场价", body):
        method = "market_valuation"
        method_label = "按市场评估价调整"
        method_raw = _matching_clause_fragment(body, r"市场评估价|市场评估|评估价|市场价")
    elif rate is not None:
        method = "fixed_percentage"
        method_label = "按固定比例调整"
        method_raw = _matching_clause_fragment(body, r"(?:每年|年度|次年|第[一二三四五六七八九十0-9]+年)[^。；\n]{0,30}%")
    elif re.search(r"固定(?:金额|租金)", body):
        method = "fixed_amount"
        method_label = "按固定金额调整"
        method_raw = _matching_clause_fragment(body, r"固定(?:金额|租金)")
    if method:
        elements["adjustment_method"] = {
            "value": method,
            "label": method_label,
            "raw": method_raw or method_label,
        }
        used_required.append("adjustment_method")

    cycle_match = re.search(r"每(?:年|一(?:个)?租赁年度|两年|二(?:个)?租赁年度)", body)
    if cycle_match:
        elements["adjustment_cycle"] = {"value": cycle_match.group(0), "raw": cycle_match.group(0)}
    start_match = re.search(
        r"自\s*(第[一二三四五六七八九十0-9]+(?:个)?(?:租赁)?年度|第[一二三四五六七八九十0-9]+年|次年起)",
        body,
    )
    if start_match:
        elements["adjustment_start"] = {
            "value": start_match.group(1),
            "raw": start_match.group(0),
        }
    return elements, used_required


def _matching_clause_fragment(body: str, pattern: str) -> str:
    for sentence, _offset in split_sentences_with_offsets(body):
        if re.search(pattern, sentence):
            return sentence
    return ""


def _extract_termination(body: str) -> tuple[dict[str, Any], list[str]]:
    elements: dict[str, Any] = {}
    used_required: list[str] = []
    sentences = sentence_split(body)
    triggers = [
        sentence
        for sentence in sentences
        if re.search(r"终止|解除|违约|逾期|拖欠|不履行", sentence)
    ]
    if triggers:
        elements["termination_trigger"] = {
            "value": triggers,
            "label": "终止/解除触发情形",
        }
        used_required.append("termination_trigger")

    threshold_match = re.search(
        r"(?:逾期|超过|满|迟延|拖欠)[^。；\n]{0,20}?"
        r"(?P<number>[零〇○一二三四五六七八九十百两0-9]+)\s*(?P<unit>日|天|个月|月|年)",
        body,
    )
    if threshold_match:
        number_value = chinese_number(threshold_match.group("number"))
        unit = threshold_match.group("unit")
        days = None
        if number_value is not None:
            if unit in {"日", "天"}:
                days = number_value
            elif unit in {"个月", "月"}:
                days = number_value * 30
            elif unit == "年":
                days = number_value * 365
        elements["threshold"] = {
            "value": number_value,
            "unit": unit,
            "normalized_days": days,
            "raw": threshold_match.group(0),
        }

    notice_match = re.search(
        r"提前\s*(?P<number>[零〇○一二三四五六七八九十百两0-9]+)\s*(?P<unit>日|天|个月|月)\s*(?:书面)?通知",
        body,
    )
    if notice_match:
        number_value = chinese_number(notice_match.group("number"))
        elements["notice_period"] = {
            "value": number_value,
            "unit": notice_match.group("unit"),
            "raw": notice_match.group(0),
        }

    rights: list[str] = []
    if re.search(r"甲方[^。；\n]{0,25}?(?:有权|可以)[^。；\n]{0,10}?(?:终止|解除)", body):
        rights.append("甲方")
    if re.search(r"乙方[^。；\n]{0,25}?(?:有权|可以)[^。；\n]{0,10}?(?:终止|解除)", body):
        rights.append("乙方")
    if rights:
        elements["right_holder"] = {"value": rights, "raw": "、".join(rights)}
    return elements, used_required


def _extract_generic(body: str) -> tuple[dict[str, Any], list[str]]:
    elements: dict[str, Any] = {}
    used: list[str] = []
    period = re.search(
        r"(?:租赁期限|租期)[^。；\n]{0,20}?(?:为|自)?\s*"
        r"([零〇○一二三四五六七八九十百两0-9]+)\s*(年|个月|月)",
        body,
    )
    if period:
        elements["lease_period"] = {
            "value": chinese_number(period.group(1)),
            "unit": period.group(2),
            "raw": period.group(0),
        }
        used.append("lease_period")
    money = re.search(
        r"(?:人民币|RMB|CNY|￥|¥)?\s*(\d[\d,]*(?:\.\d+)?)\s*(万元|元)", body, re.IGNORECASE
    )
    if money:
        elements["money"] = {
            "value": to_number(money.group(1)),
            "unit": money.group(2),
            "raw": money.group(0),
        }
    return elements, used


_MISSING_REASONS = {
    "rent_amount": "条款正文中未找到可识别的租金金额",
    "adjustment_method": "条款正文中未找到租金递增比例、市场评估或其他调整方式",
    "termination_trigger": "条款正文中未找到终止、解除、违约或逾期等触发情形",
    "lease_period": "条款正文中未找到可识别的租赁期限",
}


def classify_and_extract(
    title: str,
    body: str,
    clause_id: str,
    config: list[ClauseType],
) -> dict[str, Any]:
    clause_type, score, matched, ambiguities = classify_clause(title, body, config)
    missing: list[dict[str, str]] = []
    if clause_type is None:
        elements: dict[str, Any] = {}
        quote = body.strip()
        missing.append(
            {
                "element": "clause_type",
                "reason": "条款标题和正文均未命中条款类型词表中的关键词",
            }
        )
        return {
            "clause_type": "unclassified",
            "type_label": "未分类",
            "topic": "unclassified",
            "type_score": score,
            "matched_keywords": matched,
            "elements": elements,
            "missing_elements": missing,
            "quote": quote,
            "type_ambiguities": ambiguities,
        }

    if clause_type.extractor == "rent":
        elements, used = _extract_rent(body)
    elif clause_type.extractor == "termination":
        elements, used = _extract_termination(body)
    else:
        elements, used = _extract_generic(body)

    for required in clause_type.required_elements:
        if required in elements or required in used:
            continue
        missing.append(
            {
                "element": required,
                "reason": _MISSING_REASONS.get(required, f"未从条款正文中抽取到 {required}"),
            }
        )
    if ambiguities:
        missing.append(
            {
                "element": "clause_type",
                "reason": "多个条款类型的匹配得分相同，已按词表顺序选取并保留候选",
                "candidates": ambiguities,
            }
        )
    quote = _best_quote(body, clause_type.extractor, elements)
    if not quote:
        quote = title
    return {
        "clause_type": clause_type.type_id,
        "type_label": clause_type.label,
        "topic": clause_type.topic,
        "type_score": score,
        "matched_keywords": matched,
        "elements": elements,
        "missing_elements": missing,
        "quote": quote,
        "type_ambiguities": ambiguities,
    }
