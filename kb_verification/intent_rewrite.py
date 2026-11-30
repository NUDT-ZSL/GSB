"""Deterministic intent classification and template-based query rewriting."""

from __future__ import annotations

import re
from typing import Iterable

from .text_utils import (
    compact_text,
    normalize_text,
    tokenize,
)


INTENTS = ("事实查询", "流程查询", "对比查询", "政策解释")

INTENT_KEYWORDS: dict[str, list[tuple[str, float]]] = {
    "对比查询": [
        ("对比", 4.0),
        ("比较", 3.0),
        ("区别", 3.5),
        ("差异", 3.5),
        ("相比", 3.0),
        ("哪个", 2.0),
        ("哪者", 2.0),
        ("不同", 2.5),
        ("高低", 2.0),
        ("优于", 2.0),
    ],
    "流程查询": [
        ("流程", 4.0),
        ("步骤", 4.0),
        ("如何办理", 4.0),
        ("怎么办理", 4.0),
        ("如何申请", 4.0),
        ("办理", 3.0),
        ("审批", 3.0),
        ("提交", 1.8),
        ("材料", 2.0),
        ("需要哪些", 2.0),
        ("需要什么", 2.0),
        ("多久", 1.8),
    ],
    "政策解释": [
        ("政策", 4.0),
        ("标准", 3.0),
        ("规定", 3.0),
        ("调整", 3.0),
        ("解释", 3.5),
        ("依据", 2.0),
        ("原则", 2.5),
        ("上限", 2.0),
        ("报销", 0.5),
        ("差旅", 0.5),
        ("分级", 2.0),
        ("生效", 2.0),
        ("适用范围", 2.5),
        ("适用范围", 2.5),
    ],
    "事实查询": [
        ("是什么", 3.5),
        ("多少", 3.0),
        ("何时", 3.0),
        ("什么时候", 3.5),
        ("哪里", 3.0),
        ("哪天", 2.5),
        ("谁", 2.0),
        ("是否", 2.0),
        ("具体", 2.0),
        ("金额", 2.0),
    ],
}

TIE_PRIORITY = {
    "对比查询": 4,
    "流程查询": 3,
    "事实查询": 2,
    "政策解释": 1,
}

INTENT_TEMPLATES = {
    "政策解释": "请解释以下政策规定的适用范围、标准与调整依据：{core}",
    "事实查询": "请给出以下事实问题的明确答案：{core}",
    "流程查询": "请按办理步骤说明以下事项的流程、审批和材料要求：{core}",
    "对比查询": "请对比以下对象在标准、范围和执行方式上的差异：{core}",
}

SYNONYM_EXPANSIONS: dict[str, list[str]] = {
    "住宿费": ["住宿费用", "酒店费用"],
    "出差报销": ["差旅报销"],
    "差旅报销": ["出差报销"],
    "上限": ["最高限额", "最高标准"],
    "审批": ["审核批准"],
    "提交": ["报送"],
    "差异": ["区别"],
    "流程": ["办理步骤"],
    "城市分级": ["城市等级"],
    "城市等级": ["城市分级"],
    "交通补贴": ["市内交通补贴"],
    "餐饮补贴": ["餐费补贴"],
    "无需": ["不需要"],
    "不得": ["不能"],
}


def classify_intent(query: str) -> dict:
    """Classify a query into one of four stable intent labels."""

    value = normalize_text(query)
    if not value:
        return {
            "label": "",
            "confidence": 0.0,
            "scores": {label: 0.0 for label in INTENTS},
            "matched_terms": [],
        }

    scores = {label: 0.0 for label in INTENTS}
    matched: dict[str, list[str]] = {label: [] for label in INTENTS}
    for label, keywords in INTENT_KEYWORDS.items():
        for keyword, weight in keywords:
            if keyword in value:
                scores[label] += weight
                if keyword not in matched[label]:
                    matched[label].append(keyword)

    # Unmarked factual questions should not automatically become policy questions.
    if not any(scores.values()):
        scores["事实查询"] = 1.0
        matched["事实查询"] = []

    label = max(
        INTENTS,
        key=lambda candidate: (scores[candidate], TIE_PRIORITY[candidate]),
    )
    total = sum(scores.values())
    confidence = scores[label] / total if total else 0.0
    return {
        "label": label,
        "confidence": round(confidence, 4),
        "scores": {key: round(value, 4) for key, value in scores.items()},
        "matched_terms": sorted(
            {term for terms in matched.values() for term in terms},
            key=lambda term: (value.find(term), term),
        ),
    }


def _core_query(query: str) -> str:
    value = compact_text(query)
    value = re.sub(
        r"^(请问|请|麻烦|帮我|能否|可否|想了解|想咨询|咨询一下)+", "", value
    )
    value = re.sub(r"[？?！!。；;，,]+$", "", value)
    return value or compact_text(query)


def _focus_terms(query: str, lexicon: set[str], maximum: int = 10) -> list[str]:
    tokens = list(dict.fromkeys(tokenize(query, lexicon)))
    return tokens[:maximum]


def _expand_synonyms(query: str) -> list[str]:
    expansions: list[str] = []
    for source, alternatives in SYNONYM_EXPANSIONS.items():
        if source in query:
            for alternative in alternatives:
                if alternative not in query and alternative not in expansions:
                    expansions.append(alternative)
    return expansions


def build_rewrites(
    query: str,
    intent: dict,
    lexicon: set[str] | None = None,
) -> list[dict]:
    """Build at least three ranked-candidate rewrite inputs.

    Ranking itself is performed after recall because evidence coverage is one of
    the required ranking components.
    """

    if lexicon is None:
        lexicon = set()
    original = compact_text(query)
    core = _core_query(query)
    label = intent["label"]
    focus_terms = _focus_terms(query, lexicon)
    expansions = _expand_synonyms(original)

    candidates: list[dict] = [
        {
            "candidate_id": "R1",
            "text": original,
            "rewrite_type": "原查询规范化",
            "source_intent": label,
            "intent_affinity": 0.90,
            "expanded_terms": [],
        }
    ]

    if expansions:
        expansion_text = original + " 同义检索词：" + " ".join(expansions)
    else:
        expansion_text = original + " 同义检索词：" + " ".join(focus_terms)
    candidates.append(
        {
            "candidate_id": "R2",
            "text": expansion_text,
            "rewrite_type": "同义术语扩展",
            "source_intent": label,
            "intent_affinity": 0.98,
            "expanded_terms": expansions,
        }
    )

    template = INTENT_TEMPLATES[label].format(core=core)
    candidates.append(
        {
            "candidate_id": "R3",
            "text": template,
            "rewrite_type": "意图模板重述",
            "source_intent": label,
            "intent_affinity": 1.0,
            "expanded_terms": [],
        }
    )

    focus_text = "检索焦点：" + " ".join(focus_terms if focus_terms else [core])
    candidates.append(
        {
            "candidate_id": "R4",
            "text": focus_text,
            "rewrite_type": "焦点检索式",
            "source_intent": label,
            "intent_affinity": 0.93,
            "expanded_terms": [],
        }
    )

    unique: list[dict] = []
    seen: set[str] = set()
    for candidate in candidates:
        text = candidate["text"].strip()
        if not text or text in seen:
            continue
        candidate["text"] = text
        unique.append(candidate)
        seen.add(text)

    # The template library guarantees three candidates even for very short
    # queries by adding explicit retrieval facets rather than dropping a slot.
    facets = [
        ("事实核验式", f"请核验以下内容的明确事实和数字：{core}"),
        ("证据检索式", f"请查找支持以下结论的原文证据：{core}"),
        ("政策溯源式", f"请定位以下说法的政策依据和适用条件：{core}"),
    ]
    facet_index = 0
    while len(unique) < 3:
        rewrite_type, text = facets[facet_index % len(facets)]
        if text not in seen:
            unique.append(
                {
                    "candidate_id": f"R{len(unique) + 1}",
                    "text": text,
                    "rewrite_type": rewrite_type,
                    "source_intent": label,
                    "intent_affinity": 0.9,
                    "expanded_terms": [],
                }
            )
            seen.add(text)
        facet_index += 1
        if facet_index > 10:
            break

    for index, candidate in enumerate(unique, start=1):
        candidate["candidate_id"] = f"R{index}"
    return unique


def intent_coverage(intent: dict, evidence_texts: Iterable[str]) -> float:
    """Small compatibility helper used by tests and report diagnostics."""

    text = " ".join(evidence_texts)
    matched = [
        term for term in intent.get("matched_terms", []) if term and term in text
    ]
    total = len(intent.get("matched_terms", []))
    return len(matched) / total if total else 1.0

