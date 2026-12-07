from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from typing import Any, Iterable

import numpy as np

from app.nlp import (
    CROSS_DOCUMENT_REFS,
    EVENT_SUFFIXES,
    NEGATION_WORDS,
    PASSIVE_WORDS,
    PUNCTUATION,
    PRONOUN_WORDS,
    REASON_PREPOSITIONS,
    STOPWORDS,
    ChineseNlp,
    dependency_edges,
    split_sentences,
)
from app.schemas import DEFAULT_THRESHOLDS, validated_thresholds


ROLE_ALIASES = {
    "主语": "subject",
    "宾语": "object",
    "施事": "subject",
    "受事": "object",
    "人名": "person",
    "人员": "person",
    "机构": "organization",
    "单位": "organization",
    "处分": "penalty",
    "处罚": "penalty",
    "事由": "reason",
    "原因": "reason",
    "事件": "event",
    "否定": "negation",
    "被动": "passive",
    "日期": "date",
    "地点": "location",
}
ROLE_TYPE_ALIASES = {
    "人物": "person",
    "人": "person",
    "人名": "person",
    "机构": "organization",
    "组织": "organization",
    "单位": "organization",
    "文件": "document",
    "文书": "document",
    "事由": "event",
    "原因": "event",
    "处分": "penalty",
    "处罚": "penalty",
    "名词": "noun",
    "动词": "verb",
    "代词": "pronoun",
    "地点": "location",
    "日期": "date",
}

CATEGORY_SENSITIVE_HINTS = {
    "人事处分",
    "纪律处分",
    "违规行为",
    "违法违纪",
}
CATEGORY_PERSONAL_INFO = {"个人信息", "隐私", "身份信息", "联系方式"}
DEFAULT_SENSITIVE_ADVICE = (
    "遮盖姓名、具体处分事由、文号及可反向识别信息；保留必要的时间与层级信息，"
    "改为概括性表述后重新复核。"
)


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    if isinstance(value, tuple):
        return list(value)
    return [value]


def _first(mapping: dict[str, Any], keys: Iterable[str], default: Any = None) -> Any:
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return default


def normalize_topic_entries(values: list[Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if isinstance(item, str):
            term = item.strip()
            if not term:
                continue
            entries.append(
                {
                    "entry_id": f"topic-{index + 1}",
                    "term": term,
                    "topic": term,
                    "aliases": [],
                    "weight": 1.0,
                }
            )
            continue
        if not isinstance(item, dict):
            continue
        term = str(_first(item, ("term", "word", "name", "词", "主题词"), "")).strip()
        if not term:
            continue
        topic = str(
            _first(item, ("topic", "label", "category", "subject", "主题", "标签"), term)
        ).strip()
        aliases = [
            str(alias).strip()
            for alias in _as_list(_first(item, ("aliases", "variants", "同义词"), []))
            if str(alias).strip()
        ]
        try:
            weight = float(item.get("weight", 1.0))
        except (TypeError, ValueError):
            weight = 1.0
        entries.append(
            {
                "entry_id": str(item.get("entry_id", item.get("id", f"topic-{index + 1}"))),
                "term": term,
                "topic": topic or term,
                "aliases": aliases,
                "weight": max(0.05, weight),
            }
        )
    return entries


def topic_term_map(entries: list[dict[str, Any]]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        result[entry["topic"]].add(entry["term"])
        result[entry["topic"]].update(entry["aliases"])
    return {label: terms for label, terms in result.items()}


def normalize_sensitive_words(values: list[Any]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if isinstance(item, str):
            term = item.strip()
            if term:
                result.append(
                    {
                        "word_id": f"sensitive-word-{index + 1}",
                        "term": term,
                        "category": "敏感表述",
                        "severity": "medium",
                        "desensitization": DEFAULT_SENSITIVE_ADVICE,
                    }
                )
            continue
        if not isinstance(item, dict):
            continue
        term = str(_first(item, ("term", "word", "name", "词", "敏感词"), "")).strip()
        if not term:
            continue
        result.append(
            {
                "word_id": str(item.get("word_id", item.get("id", f"sensitive-word-{index + 1}"))),
                "term": term,
                "category": str(
                    _first(item, ("category", "label", "类别", "敏感类别"), "敏感表述")
                ),
                "severity": str(_first(item, ("severity", "级别", "等级"), "medium")),
                "desensitization": str(
                    _first(item, ("desensitization", "advice", "脱敏建议"), DEFAULT_SENSITIVE_ADVICE)
                ),
            }
        )
    return result


def sensitive_term_map(words: list[dict[str, Any]]) -> dict[str, set[str]]:
    result: dict[str, set[str]] = defaultdict(set)
    for word in words:
        result[word["category"]].add(word["term"])
    return {category: terms for category, terms in result.items()}


def normalize_required_roles(value: Any) -> dict[str, list[str]]:
    if value is None:
        return {}
    if isinstance(value, list):
        return {ROLE_ALIASES.get(str(item), str(item)): [] for item in value}
    if not isinstance(value, dict):
        return {}
    result: dict[str, list[str]] = {}
    for raw_role, raw_types in value.items():
        role = ROLE_ALIASES.get(str(raw_role), str(raw_role))
        if raw_types is True or raw_types is None:
            types: list[str] = []
        elif raw_types is False:
            continue
        else:
            types = [
                ROLE_TYPE_ALIASES.get(str(item), str(item))
                for item in _as_list(raw_types)
            ]
        result[role] = sorted(types)
    return {role: result[role] for role in sorted(result)}


def normalize_sensitive_rules(values: list[Any]) -> list[dict[str, Any]]:
    rules: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if not isinstance(item, dict):
            continue
        rule_id = str(item.get("rule_id", item.get("id", f"rule-{index + 1}")))
        triggers = [
            str(term).strip()
            for term in _as_list(
                _first(item, ("trigger_terms", "triggers", "terms", "sensitive_terms"), [])
            )
            if str(term).strip()
        ]
        if not triggers:
            continue
        categories = [
            str(category).strip()
            for category in _as_list(
                _first(item, ("categories", "category", "敏感类别"), [])
            )
            if str(category).strip()
        ]
        rules.append(
            {
                "rule_id": rule_id,
                "name": str(_first(item, ("name", "label", "名称"), rule_id)),
                "trigger_terms": sorted(set(triggers)),
                "categories": categories or ["敏感表述"],
                "required_roles": normalize_required_roles(
                    _first(item, ("required_roles", "roles", "论元角色"), {})
                ),
                "severity": str(_first(item, ("severity", "级别", "等级"), "high")),
                "desensitization": str(
                    _first(item, ("desensitization", "advice", "脱敏建议"), DEFAULT_SENSITIVE_ADVICE)
                ),
                "negation_sensitive": bool(item.get("negation_sensitive", False)),
            }
        )
    return rules


def normalize_catalog_entries(values: list[Any]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for index, item in enumerate(values):
        if isinstance(item, str):
            item = {"title": item}
        if not isinstance(item, dict):
            continue
        entries.append(
            {
                "entry_id": str(item.get("entry_id", item.get("id", f"catalog-{index + 1}"))),
                "title": str(_first(item, ("title", "name", "题名"), "")),
                "subject_terms": [
                    str(term)
                    for term in _as_list(
                        _first(item, ("subject_terms", "topics", "主题词"), [])
                    )
                ],
                "start_paragraph_index": item.get(
                    "start_paragraph_index", item.get("start_index")
                ),
                "end_paragraph_index": item.get("end_paragraph_index", item.get("end_index")),
            }
        )
    return entries


def normalize_annotation(annotation: dict[str, Any] | None) -> dict[str, Any]:
    annotation = annotation or {}
    boundaries = []
    raw_boundaries = _first(
        annotation,
        ("boundary_indices", "boundaries", "boundary_after_paragraph_indices", "章节边界"),
        [],
    )
    for item in _as_list(raw_boundaries):
        if isinstance(item, int):
            boundaries.append({"after_paragraph_index": item})
        elif isinstance(item, dict):
            value = _first(
                item,
                (
                    "after_paragraph_index",
                    "after_index",
                    "boundary_index",
                    "index",
                    "位置",
                ),
            )
            try:
                value = int(value)
            except (TypeError, ValueError):
                continue
            boundaries.append(
                {
                    "after_paragraph_index": value,
                    "reason": item.get("reason", item.get("依据", "")),
                }
            )
    sensitive_entries = []
    for item in _as_list(
        _first(annotation, ("sensitive_entries", "sensitive_items", "敏感条目"), [])
    ):
        if not isinstance(item, dict):
            continue
        sentence_id = str(
            _first(item, ("sentence_id", "sentence", "句子编号"), "")
        )
        category = str(
            _first(item, ("category", "type", "类别", "敏感类别"), "敏感表述")
        )
        sensitive_entries.append(
            {
                "sentence_id": sentence_id,
                "category": category,
                "evidence": str(item.get("evidence", item.get("说明", ""))),
            }
        )
    return {
        "boundaries": boundaries,
        "sensitive_entries": sensitive_entries,
        "paragraph_annotations": _first(
            annotation,
            (
                "paragraph_annotations",
                "paragraph_labels",
                "逐段标注",
            ),
            [],
        ),
        "negative_mentions": _first(
            annotation, ("negative_mentions", "否定语境标注"), []
        ),
        "ambiguous_mentions": _first(
            annotation, ("ambiguous_mentions", "论元歧义标注"), []
        ),
        "cross_paragraph_chains": _first(
            annotation, ("cross_paragraph_chains", "跨段指代标注"), []
        ),
        "notes": annotation.get("notes", annotation.get("说明", {})),
    }


def cosine_similarity(left: dict[str, float], right: dict[str, float]) -> float:
    keys = sorted(set(left) | set(right))
    if not keys:
        return 0.0
    a = np.asarray([float(left.get(key, 0.0)) for key in keys], dtype=float)
    b = np.asarray([float(right.get(key, 0.0)) for key in keys], dtype=float)
    denominator = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denominator <= 1e-12:
        return 0.0
    return float(np.clip(np.dot(a, b) / denominator, -1.0, 1.0))


def cosine_distance(left: dict[str, float], right: dict[str, float]) -> float:
    if not left and not right:
        return 0.0
    if not left or not right:
        return 1.0
    return float(np.clip(1.0 - cosine_similarity(left, right), 0.0, 1.0))


def normalized_vector(vector: dict[str, float]) -> dict[str, float]:
    total = sum(max(0.0, value) for value in vector.values())
    if total <= 1e-12:
        return {key: 0.0 for key in vector}
    return {key: round(max(0.0, value) / total, 6) for key, value in vector.items()}


def top_topics(vector: dict[str, float], limit: int = 3) -> list[dict[str, Any]]:
    ranked = sorted(
        ((label, value) for label, value in vector.items() if value > 0),
        key=lambda item: (-item[1], item[0]),
    )
    return [{"topic": label, "weight": round(value, 6)} for label, value in ranked[:limit]]


def _merge_vectors(vectors: Iterable[dict[str, float]]) -> dict[str, float]:
    result: dict[str, float] = defaultdict(float)
    for vector in vectors:
        for label, value in vector.items():
            result[label] += float(value)
    return dict(result)


def deterministic_id(prefix: str, *parts: Any) -> str:
    digest = hashlib.sha1(
        "|".join(str(part) for part in parts).encode("utf-8")
    ).hexdigest()[:12]
    return f"{prefix}-{digest}"


def _paragraph_sentences(paragraph: dict[str, Any], index: int) -> tuple[str, list[dict[str, Any]]]:
    paragraph_id = str(
        paragraph.get("paragraph_id") or paragraph.get("id") or f"p{index + 1}"
    )
    supplied = paragraph.get("sentences")
    text = paragraph.get("text") or ""
    if supplied:
        sentence_records: list[dict[str, Any]] = []
        cursor = 0
        for sentence_index, item in enumerate(supplied):
            if isinstance(item, dict):
                sentence_text = str(
                    _first(item, ("text", "sentence", "句子", "内容"), "")
                ).strip()
                start = item.get("start_char", item.get("start"))
                end = item.get("end_char", item.get("end"))
            else:
                sentence_text = str(item).strip()
                start = None
                end = None
            if not sentence_text:
                continue
            if start is None:
                found = text.find(sentence_text, cursor) if text else -1
                start = found if found >= 0 else cursor
            start = int(start)
            if end is None:
                end = start + len(sentence_text)
            cursor = int(end)
            sentence_records.append(
                {
                    "text": sentence_text,
                    "start": start,
                    "end": int(end),
                }
            )
        if not text:
            text = "".join(record["text"] for record in sentence_records)
        return paragraph_id, sentence_records
    return paragraph_id, split_sentences(text)


class ArchiveReviewEngine:
    def __init__(self) -> None:
        self.threshold_defaults = dict(DEFAULT_THRESHOLDS)

    def review(self, payload: dict[str, Any]) -> dict[str, Any]:
        thresholds = validated_thresholds(payload.get("thresholds"))
        window_size = int(payload.get("window_size", 5))
        topics = normalize_topic_entries(payload.get("topic_lexicon") or [])
        sensitive_words = normalize_sensitive_words(payload.get("sensitive_words") or [])
        sensitive_rules = normalize_sensitive_rules(payload.get("sensitive_rules") or [])
        catalog = normalize_catalog_entries(payload.get("catalog_entries") or [])
        annotation = normalize_annotation(payload.get("annotation"))
        topic_terms = topic_term_map(topics)
        sensitive_terms = sensitive_term_map(sensitive_words)
        all_known_terms = set().union(*(set(values) for values in topic_terms.values())) if topic_terms else set()
        all_sensitive_terms = (
            set().union(*(set(values) for values in sensitive_terms.values()))
            if sensitive_terms
            else set()
        )
        all_sensitive_terms.update(
            term for rule in sensitive_rules for term in rule["trigger_terms"]
        )
        custom_terms = sorted(
            all_known_terms
            | all_sensitive_terms
            | {
                alias
                for entry in topics
                for alias in entry["aliases"]
            }
            | set(PRONOUN_WORDS)
        )
        nlp = ChineseNlp(custom_terms)

        paragraphs: list[dict[str, Any]] = []
        sentences: list[dict[str, Any]] = []
        entity_registry: list[dict[str, Any]] = []
        last_subject: dict[str, Any] | None = None
        sentence_global_index = 0

        for paragraph_index, raw_paragraph in enumerate(payload.get("paragraphs") or []):
            paragraph_id, sentence_records = _paragraph_sentences(raw_paragraph, paragraph_index)
            paragraph_text = raw_paragraph.get("text") or "".join(
                record["text"] for record in sentence_records
            )
            paragraph_sentences: list[dict[str, Any]] = []
            for sentence_index, record in enumerate(sentence_records):
                sentence_text = record["text"]
                sentence_id = f"{paragraph_id}-s{sentence_index + 1}"
                tokens = nlp.tokenize(sentence_text, topic_terms, sensitive_terms)
                topic_hits = self._find_topic_hits(sentence_text, tokens, topics)
                sensitive_hits = self._find_sensitive_hits(
                    sentence_text, tokens, sensitive_words, sensitive_rules
                )
                for token in tokens:
                    content = token["semantic"] in {
                        "noun",
                        "verb",
                        "adjective",
                        "person",
                        "organization",
                        "document",
                        "event",
                        "proper_noun",
                        "place",
                        "foreign",
                        "abbreviation",
                        "idiom",
                        "other",
                    }
                    if content and token["word"] not in STOPWORDS:
                        if token["word"] not in all_known_terms and token["word"] not in all_sensitive_terms:
                            token["is_oov"] = True
                            token["oov_marker"] = f"[OOV:{token['original_form']}]"
                    if token["word"] in all_sensitive_terms:
                        for category, terms in sensitive_terms.items():
                            if token["word"] in terms and category not in token["sensitive_categories"]:
                                token["sensitive_categories"].append(category)
                topic_vector, topic_density = self._sentence_topic_vector(topic_hits, tokens)
                refs, inherited = self._resolve_references(
                    sentence_id, tokens, entity_registry, last_subject
                )
                chain_value = self._chain_value(refs, inherited)
                sentence = {
                    "sentence_id": sentence_id,
                    "paragraph_id": paragraph_id,
                    "paragraph_index": paragraph_index,
                    "sentence_index": sentence_index,
                    "global_index": sentence_global_index,
                    "text": sentence_text,
                    "start_char": int(record["start"]),
                    "end_char": int(record["end"]),
                    "tokens": tokens,
                    "dependencies": dependency_edges(tokens),
                    "topic_hits": topic_hits,
                    "sensitive_hits": sensitive_hits,
                    "topic_vector": topic_vector,
                    "topic_density": round(topic_density, 6),
                    "dominant_topic": (
                        top_topics(topic_vector, 1)[0]["topic"]
                        if topic_vector and sum(topic_vector.values()) > 0
                        else "未分类"
                    ),
                    "references": refs,
                    "inherited_subject": inherited,
                    "chain_continuity": round(chain_value, 6),
                    "oov_terms": [
                        token["original_form"] for token in tokens if token["is_oov"]
                    ],
                }
                paragraph_sentences.append(sentence)
                sentences.append(sentence)
                sentence_global_index += 1
                self._register_entities(sentence_id, tokens, entity_registry)
                subjects = [
                    token
                    for token in tokens
                    if token["relation"] == "nsubj"
                    and token["semantic"]
                    in {
                        "person",
                        "organization",
                        "person_ref",
                        "organization_ref",
                        "pronoun",
                    }
                ]
                if subjects:
                    last_subject = {
                        "sentence_id": sentence_id,
                        "word": subjects[0]["word"],
                        "semantic": subjects[0]["semantic"],
                    }
            paragraph = {
                "paragraph_id": paragraph_id,
                "paragraph_index": paragraph_index,
                "heading": raw_paragraph.get("heading"),
                "text": paragraph_text,
                "sentence_count": len(paragraph_sentences),
                "sentences": paragraph_sentences,
            }
            paragraphs.append(paragraph)

        paragraph_metrics = [
            self._score_paragraph(paragraph, window_size) for paragraph in paragraphs
        ]
        boundaries = [
            self._evaluate_boundary(
                left=paragraph_metrics[index],
                right=paragraph_metrics[index + 1],
                left_sentences=paragraphs[index]["sentences"],
                right_sentences=paragraphs[index + 1]["sentences"],
                thresholds=thresholds,
            )
            for index in range(max(0, len(paragraph_metrics) - 1))
        ]
        chapters = self._build_chapters(paragraph_metrics, boundaries, catalog)
        sensitive_items = self._build_sensitive_items(
            paragraphs, sentences, sensitive_words, sensitive_rules, chapters
        )
        chapters = self._attach_sensitive_to_chapters(chapters, sensitive_items, paragraph_metrics)
        review_queue = self._build_review_queue(
            boundaries, paragraph_metrics, sensitive_items, thresholds
        )
        open_opinions = self._build_open_opinions(chapters, sensitive_items, review_queue)
        metrics = self.evaluate(annotation, boundaries, sensitive_items)
        summary = {
            "sentence_count": len(sentences),
            "paragraph_count": len(paragraphs),
            "chapter_count": len(chapters),
            "boundary_count": len(boundaries),
            "confirmed_boundary_count": sum(
                1 for boundary in boundaries if boundary["status"] == "confirmed"
            ),
            "sensitive_item_count": len(
                [item for item in sensitive_items if item.get("is_sensitive") is True]
            ),
            "needs_review_count": len(
                [item for item in review_queue if item.get("status") == "pending"]
            ),
            "evaluation": metrics,
        }
        chapter_boundary_list = [
            {
                "boundary_id": boundary["boundary_id"],
                "after_paragraph_index": boundary["after_paragraph_index"],
                "after_paragraph_id": boundary["after_paragraph_id"],
                "before_paragraph_index": boundary["before_paragraph_index"],
                "before_paragraph_id": boundary["before_paragraph_id"],
                "left_topic": boundary["left_topic"],
                "right_topic": boundary["right_topic"],
                "topic_diff": boundary["topic_diff"],
                "dependency_link_strength": boundary[
                    "dependency_link_strength"
                ],
                "reason": boundary["reason"],
            }
            for boundary in boundaries
            if boundary["status"] == "confirmed"
        ]
        paragraph_topic_differences = [
            {
                "between_paragraph_indices": [
                    boundary["after_paragraph_index"],
                    boundary["before_paragraph_index"],
                ],
                "topic_diff": boundary["topic_diff"],
                "edge_topic_diff": boundary["edge_topic_diff"],
                "aggregate_topic_diff": boundary["aggregate_topic_diff"],
                "left_topic": boundary["left_topic"],
                "right_topic": boundary["right_topic"],
                "lexical_overlap": boundary["lexical_overlap"],
                "dependency_link_strength": boundary[
                    "dependency_link_strength"
                ],
                "status": boundary["status"],
                "reason": boundary["reason"],
            }
            for boundary in boundaries
        ]
        result = {
            "engine_version": "1.0.0",
            "case_id": str(payload.get("case_id")),
            "title": payload.get("title", ""),
            "kind": "machine",
            "status": "reviewed",
            "parameters": {
                "window_size": window_size,
                "thresholds": thresholds,
            },
            "catalog_entries": catalog,
            "topic_lexicon": topics,
            "sensitive_words": sensitive_words,
            "sensitive_rules": sensitive_rules,
            "annotation": annotation,
            "paragraphs": paragraph_metrics,
            "sentences": sentences,
            "boundaries": boundaries,
            "chapter_boundary_list": chapter_boundary_list,
            "paragraph_topic_differences": paragraph_topic_differences,
            "chapters": chapters,
            "sensitive_items": sensitive_items,
            "review_queue": review_queue,
            "open_opinions": open_opinions,
            "metrics": metrics,
            "summary": summary,
            "ruling_history": [],
            "affected_chapter_ids": [],
        }
        result["result_fingerprint"] = self.result_fingerprint(result)
        return result

    def _find_topic_hits(
        self,
        sentence: str,
        tokens: list[dict[str, Any]],
        topics: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        candidates: list[dict[str, Any]] = []
        for entry in topics:
            for term in [entry["term"], *entry["aliases"]]:
                for match in re.finditer(re.escape(term), sentence):
                    if match.start() == match.end():
                        continue
                    candidates.append(
                        {
                            "term": term,
                            "topic": entry["topic"],
                            "entry_id": entry["entry_id"],
                            "weight": entry["weight"],
                            "start": match.start(),
                            "end": match.end(),
                        }
                    )
        candidates.sort(key=lambda hit: (-(hit["end"] - hit["start"]), hit["start"], hit["term"]))
        accepted: list[dict[str, Any]] = []
        occupied: list[tuple[int, int, str]] = []
        for hit in candidates:
            overlaps = [
                (start, end, topic)
                for start, end, topic in occupied
                if not (hit["end"] <= start or hit["start"] >= end)
            ]
            if any(topic == hit["topic"] for _, _, topic in overlaps):
                continue
            occupied.append((hit["start"], hit["end"], hit["topic"]))
            token_positions = [
                token["position"]
                for token in tokens
                if not (token["end_char"] <= hit["start"] or token["start_char"] >= hit["end"])
            ]
            accepted.append(
                {
                    "term": hit["term"],
                    "topic": hit["topic"],
                    "entry_id": hit["entry_id"],
                    "weight": round(float(hit["weight"]), 6),
                    "start_char": hit["start"],
                    "end_char": hit["end"],
                    "token_positions": token_positions,
                }
            )
            for token in tokens:
                if token["position"] in token_positions and hit["topic"] not in token["topic_labels"]:
                    token["topic_labels"].append(hit["topic"])
        return sorted(accepted, key=lambda hit: (hit["start_char"], hit["term"]))

    def _find_sensitive_hits(
        self,
        sentence: str,
        tokens: list[dict[str, Any]],
        words: list[dict[str, Any]],
        rules: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        terms: dict[str, dict[str, Any]] = {}
        for word in words:
            terms.setdefault(word["term"], word)
        for rule in rules:
            for term in rule["trigger_terms"]:
                terms.setdefault(
                    term,
                    {
                        "term": term,
                        "category": rule["categories"][0],
                        "severity": rule["severity"],
                        "desensitization": rule["desensitization"],
                        "word_id": rule["rule_id"],
                    },
                )
        result: list[dict[str, Any]] = []
        for term, metadata in sorted(terms.items(), key=lambda item: (-len(item[0]), item[0])):
            for match in re.finditer(re.escape(term), sentence):
                token_positions = [
                    token["position"]
                    for token in tokens
                    if not (token["end_char"] <= match.start() or token["start_char"] >= match.end())
                ]
                result.append(
                    {
                        "term": term,
                        "category": metadata["category"],
                        "severity": metadata["severity"],
                        "desensitization": metadata["desensitization"],
                        "word_id": metadata["word_id"],
                        "start_char": match.start(),
                        "end_char": match.end(),
                        "token_positions": token_positions,
                    }
                )
        return sorted(result, key=lambda hit: (hit["start_char"], -len(hit["term"])))

    def _sentence_topic_vector(
        self, hits: list[dict[str, Any]], tokens: list[dict[str, Any]]
    ) -> tuple[dict[str, float], float]:
        vector: dict[str, float] = defaultdict(float)
        for hit in hits:
            vector[hit["topic"]] += float(hit["weight"])
        content_count = sum(
            1
            for token in tokens
            if token["semantic"] not in {"punctuation", "particle", "conjunction"}
            and token["word"] not in STOPWORDS
        )
        weighted_hits = sum(hit["weight"] for hit in hits)
        density = weighted_hits / max(1, content_count)
        return dict(vector), min(1.0, density)

    def _resolve_references(
        self,
        sentence_id: str,
        tokens: list[dict[str, Any]],
        registry: list[dict[str, Any]],
        last_subject: dict[str, Any] | None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        refs: list[dict[str, Any]] = []
        inherited: list[dict[str, Any]] = []
        for token in tokens:
            word = token["word"]
            expected: str | None = None
            if token["semantic"] == "person_ref":
                expected = "person"
            elif token["semantic"] == "organization_ref":
                expected = "organization"
            elif token["semantic"] == "document_ref":
                expected = "document"
            elif word in PRONOUN_WORDS or token["semantic"] == "pronoun":
                expected = "any"
            elif word == "原" and token["position"] + 1 < len(tokens):
                next_token = tokens[token["position"] + 1]
                if next_token["semantic"] in {"noun", "document", "event"}:
                    expected = "document"
            if expected is None:
                continue
            antecedent = self._find_antecedent(word, expected, registry)
            refs.append(
                {
                    "word": word,
                    "token_position": token["position"],
                    "expected_type": expected,
                    "resolved": antecedent is not None,
                    "antecedent": antecedent,
                }
            )
            if antecedent and token["semantic"] in {"person_ref", "organization_ref", "document_ref"}:
                token["antecedent_id"] = antecedent.get("sentence_id")
                token["antecedent_word"] = antecedent.get("word")
        # Mark omitted subjects from parsed clause evidence.
        for token in tokens:
            if token["relation"] != "root":
                continue
            clause_index = token.get("clause_index")
            clause_tokens = [
                candidate for candidate in tokens if candidate.get("clause_index") == clause_index
            ]
            if not any(candidate["relation"] == "nsubj" for candidate in clause_tokens):
                resolved = last_subject is not None
                inherited.append(
                    {
                        "clause_index": clause_index,
                        "root_word": token["word"],
                        "resolved": resolved,
                        "antecedent": last_subject,
                    }
                )
        return refs, inherited

    def _find_antecedent(
        self, word: str, expected: str, registry: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        head = word
        for prefix in ("上述", "该", "此", "前项", "该项", "此项"):
            if head.startswith(prefix):
                head = head[len(prefix):]
                break
        candidates = list(reversed(registry[-14:]))
        compatible = [
            item
            for item in candidates
            if expected == "any"
            or item["semantic"] in {expected, f"{expected}_ref"}
            or (expected == "document" and item["semantic"] in {"event", "verb", "document_ref"})
            or (expected == "person" and item["semantic"] in {"person_ref", "pronoun"})
            or (expected == "organization" and item["semantic"] in {"organization_ref"})
        ]
        if head and len(head) >= 2:
            exact = [item for item in compatible if head in item["word"] or item["word"] in head]
            if exact:
                return exact[0]
        return compatible[0] if compatible else None

    def _register_entities(
        self,
        sentence_id: str,
        tokens: list[dict[str, Any]],
        registry: list[dict[str, Any]],
    ) -> None:
        accepted = {
            "noun",
            "person",
            "organization",
            "person_ref",
            "organization_ref",
            "document",
            "document_ref",
            "event",
            "proper_noun",
            "verb",
        }
        for token in tokens:
            if token["semantic"] not in accepted:
                continue
            if token["word"] in STOPWORDS or len(token["word"]) < 2:
                continue
            registry.append(
                {
                    "sentence_id": sentence_id,
                    "word": token["word"],
                    "semantic": token["semantic"],
                    "position": token["position"],
                }
            )
        del registry[:-80]

    def _chain_value(
        self, refs: list[dict[str, Any]], inherited: list[dict[str, Any]]
    ) -> float:
        checks = len(refs) + len(inherited)
        if checks == 0:
            return 0.6
        resolved = sum(1 for ref in refs if ref["resolved"]) + sum(
            1 for item in inherited if item["resolved"]
        )
        return resolved / checks

    def _score_paragraph(
        self, paragraph: dict[str, Any], window_size: int
    ) -> dict[str, Any]:
        sentence_items = paragraph["sentences"]
        count = len(sentence_items)
        vector = _merge_vectors(item["topic_vector"] for item in sentence_items)
        normalized = normalized_vector(vector)
        densities = [item["topic_density"] for item in sentence_items]
        chains = [item["chain_continuity"] for item in sentence_items]
        curves = []
        if count:
            effective_window = min(max(2, window_size), count)
            starts = (
                range(0, count - effective_window + 1)
                if count >= effective_window
                else range(0, 1)
            )
            previous_density: float | None = None
            for start in starts:
                end = min(count, start + effective_window) - 1
                window_items = sentence_items[start:end + 1]
                window_density = float(np.mean([item["topic_density"] for item in window_items]))
                window_chain = float(np.mean([item["chain_continuity"] for item in window_items]))
                window_vector = _merge_vectors(item["topic_vector"] for item in window_items)
                sudden_drop = (
                    previous_density is not None
                    and previous_density - window_density >= 0.08
                    and window_density < previous_density * 0.6
                )
                score = 100.0 * (
                    0.68 * min(1.0, window_density / 0.25)
                    + 0.32 * window_chain
                )
                if sudden_drop:
                    score -= 12.0
                curves.append(
                    {
                        "window_index": len(curves),
                        "start_sentence_index": start,
                        "end_sentence_index": end,
                        "start_sentence_id": window_items[0]["sentence_id"],
                        "end_sentence_id": window_items[-1]["sentence_id"],
                        "topic_density": round(window_density, 6),
                        "chain_continuity": round(window_chain, 6),
                        "topic_scores": normalized_vector(window_vector),
                        "sudden_drop": sudden_drop,
                        "score": round(max(0.0, score), 4),
                    }
                )
                previous_density = window_density
        lead_count = min(2, count)
        tail_count = min(2, count)
        lead_vector = _merge_vectors(
            item["topic_vector"] for item in sentence_items[:lead_count]
        )
        tail_vector = _merge_vectors(
            item["topic_vector"] for item in sentence_items[count - tail_count:]
        ) if count else {}
        best_split = None
        best_shift = 0.0
        best_mixed = False
        for split in range(1, count):
            first_segment = sentence_items[:split]
            second_segment = sentence_items[split:]
            first_vector = _merge_vectors(item["topic_vector"] for item in first_segment)
            second_vector = _merge_vectors(item["topic_vector"] for item in second_segment)
            shift = cosine_distance(
                normalized_vector(first_vector), normalized_vector(second_vector)
            )
            first_density = float(np.mean([item["topic_density"] for item in first_segment]))
            second_density = float(np.mean([item["topic_density"] for item in second_segment]))
            first_segment_topics = top_topics(normalized_vector(first_vector), 1)
            second_segment_topics = top_topics(normalized_vector(second_vector), 1)
            if (
                first_segment_topics
                and second_segment_topics
                and first_segment_topics[0]["topic"]
                != second_segment_topics[0]["topic"]
                and first_density >= 0.12
                and second_density >= 0.12
                and shift >= 0.30
                and shift > best_shift
            ):
                best_shift = shift
                best_split = split
                best_mixed = True
        half = best_split or max(1, count // 2)
        first_half = _merge_vectors(item["topic_vector"] for item in sentence_items[:half])
        second_half = _merge_vectors(item["topic_vector"] for item in sentence_items[half:])
        topic_shift = cosine_distance(normalized_vector(first_half), normalized_vector(second_half))
        mixed = best_mixed
        split_sentence_index = None
        if mixed:
            split_sentence_index = max(0, half - 1)
        top = top_topics(normalized, 3)
        return {
            **paragraph,
            "topic_vector": vector,
            "normalized_topic_vector": normalized,
            "dominant_topic": top[0]["topic"] if top else "未分类",
            "top_topics": top,
            "topic_density": round(float(np.mean(densities)) if densities else 0.0, 6),
            "chain_continuity": round(float(np.mean(chains)) if chains else 0.0, 6),
            "score_curve": curves,
            "lead_topic_vector": lead_vector,
            "tail_topic_vector": tail_vector,
            "mixed_paragraph": mixed,
            "internal_topic_shift": round(topic_shift, 6),
            "candidate_split_after_sentence_index": split_sentence_index,
            "mean_window_score": round(
                float(np.mean([point["score"] for point in curves])) if curves else 0.0,
                4,
            ),
        }

    def _evaluate_boundary(
        self,
        left: dict[str, Any],
        right: dict[str, Any],
        left_sentences: list[dict[str, Any]],
        right_sentences: list[dict[str, Any]],
        thresholds: dict[str, float],
    ) -> dict[str, Any]:
        local_diff = cosine_distance(left["normalized_topic_vector"], right["normalized_topic_vector"])
        edge_diff = cosine_distance(
            normalized_vector(left["tail_topic_vector"]),
            normalized_vector(right["lead_topic_vector"]),
        )
        topic_diff = 0.58 * edge_diff + 0.42 * local_diff
        left_tokens = {
            token["word"]
            for sentence in left_sentences
            for token in sentence["tokens"]
            if token["semantic"]
            in {
                "noun",
                "verb",
                "adjective",
                "person",
                "organization",
                "document",
                "event",
                "proper_noun",
            }
            and token["word"] not in STOPWORDS
        }
        right_tokens = {
            token["word"]
            for sentence in right_sentences
            for token in sentence["tokens"]
            if token["semantic"]
            in {
                "noun",
                "verb",
                "adjective",
                "person",
                "organization",
                "document",
                "event",
                "proper_noun",
            }
            and token["word"] not in STOPWORDS
        }
        union = left_tokens | right_tokens
        shared_terms = sorted(left_tokens & right_tokens)
        lexical_overlap = len(shared_terms) / max(1, len(union))
        dep_strength, cross_references = self._cross_dependency_strength(
            left_sentences, right_sentences
        )
        chain_break = max(0.0, 1.0 - right["chain_continuity"])
        label_switch = (
            left["dominant_topic"] != right["dominant_topic"]
            and not (
                left["dominant_topic"] == "未分类"
                and right["dominant_topic"] == "未分类"
            )
        )
        candidate = bool(
            (topic_diff >= thresholds["boundary_candidate"] and label_switch)
            or chain_break >= 0.55
        )
        boundary_id = f"boundary-{right['paragraph_id']}"
        after_index = int(left["paragraph_index"])
        status = "rejected"
        reason = "主题连续、代称链完整，未构成新章节"
        confidence = "high"
        manual = False
        if candidate:
            if dep_strength >= thresholds["dependency_link_strong"]:
                status = "rejected"
                reason = (
                    f"后段通过“{cross_references[0]['word']}”等跨段指代承接前段论元，"
                    "强依存连接要求并入同一章节"
                )
                confidence = "medium"
            elif (
                topic_diff >= thresholds["boundary_confirm"]
                and label_switch
            ):
                status = "confirmed"
                reason = (
                    f"局部主题差异 {topic_diff:.3f} 超过确认阈值 "
                    f"{thresholds['boundary_confirm']:.3f}，"
                    f"主题由“{left['dominant_topic']}”转向“{right['dominant_topic']}”，"
                    f"跨段依存连接仅 {dep_strength:.3f}"
                )
                confidence = "high" if topic_diff >= thresholds["boundary_confirm"] + 0.08 else "medium"
            else:
                status = "needs_review"
                reason = (
                    f"主题差异 {topic_diff:.3f} 接近阈值或存在主题渐变，"
                    "需人工确认是否单独成章"
                )
                confidence = "low"
        elif dep_strength >= thresholds["dependency_link_strong"] and cross_references:
            reason = (
                f"主题差异仅 {topic_diff:.3f}，未达候选阈值 "
                f"{thresholds['boundary_candidate']:.3f}；后段以"
                f"“{cross_references[0]['word']}”承接前段论元，"
                f"跨段依存连接 {dep_strength:.3f}，维持同一章节"
            )
            confidence = "medium"
        elif not candidate:
            reason = (
                f"主题差异 {topic_diff:.3f} 未达候选阈值 "
                f"{thresholds['boundary_candidate']:.3f}，"
                f"词汇重合度 {lexical_overlap:.3f}，"
                f"跨段依存连接 {dep_strength:.3f}，判为同一主题段"
            )
        return {
            "boundary_id": boundary_id,
            "after_paragraph_index": after_index,
            "after_paragraph_id": left["paragraph_id"],
            "before_paragraph_index": after_index + 1,
            "before_paragraph_id": right["paragraph_id"],
            "candidate": candidate,
            "status": status,
            "confirm": status == "confirmed",
            "topic_diff": round(topic_diff, 6),
            "edge_topic_diff": round(edge_diff, 6),
            "aggregate_topic_diff": round(local_diff, 6),
            "threshold": thresholds["boundary_confirm"],
            "near_threshold": abs(topic_diff - thresholds["boundary_confirm"])
            <= thresholds["near_margin"],
            "left_topic": left["dominant_topic"],
            "right_topic": right["dominant_topic"],
            "left_top_topics": left["top_topics"],
            "right_top_topics": right["top_topics"],
            "lexical_overlap": round(lexical_overlap, 6),
            "shared_terms": shared_terms[:20],
            "dependency_link_strength": round(dep_strength, 6),
            "cross_references": cross_references,
            "chain_break": round(chain_break, 6),
            "confidence": confidence,
            "reason": reason,
            "manual": manual,
            "evidence": {
                "left_boundary_window": left["score_curve"][-1] if left["score_curve"] else None,
                "right_boundary_window": right["score_curve"][0] if right["score_curve"] else None,
                "left_tail_vector": normalized_vector(left["tail_topic_vector"]),
                "right_lead_vector": normalized_vector(right["lead_topic_vector"]),
            },
        }

    def _cross_dependency_strength(
        self,
        left_sentences: list[dict[str, Any]],
        right_sentences: list[dict[str, Any]],
    ) -> tuple[float, list[dict[str, Any]]]:
        references: list[dict[str, Any]] = []
        score = 0.0
        left_words = {
            token["word"]
            for sentence in left_sentences
            for token in sentence["tokens"]
            if token["semantic"]
            in {"noun", "verb", "document", "event", "proper_noun", "organization", "person"}
        }
        inspected = right_sentences[:2]
        for sentence in inspected:
            for token in sentence["tokens"]:
                word = token["word"]
                if word not in CROSS_DOCUMENT_REFS and token["semantic"] != "document_ref":
                    continue
                head = word
                for prefix in ("上述", "该", "此项", "该项", "前述", "前项"):
                    if head.startswith(prefix):
                        head = head[len(prefix):]
                        break
                antecedent = next(
                    (value for value in left_words if head and (head in value or value in head)),
                    None,
                )
                strength = 0.42 if antecedent else 0.22
                score += strength
                references.append(
                    {
                        "word": word,
                        "head_term": head,
                        "antecedent": antecedent,
                        "dependency": token["relation"],
                        "head_position": token["head_position"],
                        "strength": round(strength, 6),
                    }
                )
            for token in sentence["tokens"]:
                if token["semantic"] in {"person_ref", "organization_ref", "pronoun"}:
                    antecedent = next(
                        (
                            value
                            for value in left_words
                            if token["word"].replace("该", "").replace("上述", "") in value
                            or value in token["word"]
                        ),
                        None,
                    )
                    if antecedent:
                        strength = 0.12
                        score += strength
                        references.append(
                            {
                                "word": token["word"],
                                "head_term": antecedent,
                                "antecedent": antecedent,
                                "dependency": token["relation"],
                                "head_position": token["head_position"],
                                "strength": strength,
                            }
                        )
        # A forward-looking document reference in a command/definition predicate
        # is strong evidence that the next paragraph elaborates the same chapter.
        first_right = inspected[0] if inspected else None
        if first_right:
            words = [token["word"] for token in first_right["tokens"]]
            if any(word in {"要求", "明确", "规定", "须", "须经"} for word in words):
                if any(ref["word"] in CROSS_DOCUMENT_REFS for ref in references):
                    score += 0.2
        score = min(1.0, score)
        return round(score, 6), references

    def _build_chapters(
        self,
        paragraph_metrics: list[dict[str, Any]],
        boundaries: list[dict[str, Any]],
        catalog: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        if not paragraph_metrics:
            return []
        confirmed_boundaries = [
            boundary for boundary in boundaries if boundary["status"] == "confirmed"
        ]
        starts = [0] + [
            int(boundary["before_paragraph_index"]) for boundary in confirmed_boundaries
        ]
        starts = sorted(set(starts))
        chapters: list[dict[str, Any]] = []
        for chapter_index, start in enumerate(starts):
            end = (
                starts[chapter_index + 1] - 1
                if chapter_index + 1 < len(starts)
                else len(paragraph_metrics) - 1
            )
            selected = paragraph_metrics[start:end + 1]
            vector = _merge_vectors(item["topic_vector"] for item in selected)
            normalized = normalized_vector(vector)
            topics = top_topics(normalized, 4)
            label = topics[0]["topic"] if topics else "未分类"
            boundary = next(
                (
                    item
                    for item in confirmed_boundaries
                    if int(item["before_paragraph_index"]) == start
                ),
                None,
            )
            chapter_id = f"chapter-{paragraph_metrics[start]['paragraph_id']}"
            chapter_catalog = []
            for entry in catalog:
                entry_start = entry.get("start_paragraph_index")
                entry_end = entry.get("end_paragraph_index")
                try:
                    entry_start = int(entry_start) if entry_start is not None else start
                    entry_end = int(entry_end) if entry_end is not None else end
                except (TypeError, ValueError):
                    continue
                if entry_start <= end and entry_end >= start:
                    chapter_catalog.append(entry["entry_id"])
            chapters.append(
                {
                    "chapter_id": chapter_id,
                    "chapter_no": chapter_index + 1,
                    "theme_label": label,
                    "theme_labels": topics,
                    "topic_vector": normalized,
                    "start_paragraph_index": start,
                    "end_paragraph_index": end,
                    "start_paragraph_id": paragraph_metrics[start]["paragraph_id"],
                    "end_paragraph_id": paragraph_metrics[end]["paragraph_id"],
                    "sentence_count": sum(
                        item["sentence_count"] for item in selected
                    ),
                    "boundary_id": boundary["boundary_id"] if boundary else None,
                    "boundary_reason": (
                        boundary["reason"]
                        if boundary
                        else "卷宗起始段，无前置章节边界"
                    ),
                    "boundary_evidence": boundary["evidence"] if boundary else None,
                    "topic_difference_from_previous": (
                        boundary["topic_diff"] if boundary else 0.0
                    ),
                    "boundary_metrics": (
                        {
                            "topic_diff": boundary["topic_diff"],
                            "edge_topic_diff": boundary["edge_topic_diff"],
                            "aggregate_topic_diff": boundary[
                                "aggregate_topic_diff"
                            ],
                            "lexical_overlap": boundary["lexical_overlap"],
                            "dependency_link_strength": boundary[
                                "dependency_link_strength"
                            ],
                            "cross_references": boundary["cross_references"],
                            "left_topic": boundary["left_topic"],
                            "right_topic": boundary["right_topic"],
                            "confidence": boundary["confidence"],
                        }
                        if boundary
                        else None
                    ),
                    "catalog_refs": chapter_catalog,
                    "sensitive_item_ids": [],
                    "pending_review_item_ids": [],
                    "opening_opinion": None,
                }
            )
        return chapters

    def _chapter_for_paragraph(
        self, chapters: list[dict[str, Any]], paragraph_index: int
    ) -> dict[str, Any] | None:
        return next(
            (
                chapter
                for chapter in chapters
                if chapter["start_paragraph_index"] <= paragraph_index
                <= chapter["end_paragraph_index"]
            ),
            None,
        )

    def _scope_map(self, tokens: list[dict[str, Any]]) -> None:
        """Mark local coordination/negation scope without changing dependency labels."""
        scope = 0
        separators = {
            "与",
            "和",
            "以及",
            "或",
            "或者",
            "但",
            "但是",
            "然而",
            "而",
            "同时",
            "并且",
            "并",
            "且",
        }
        for token in tokens:
            if (
                token["semantic"] == "punctuation"
                or token["word"] in PUNCTUATION
                or token["word"] in separators
            ):
                token["scope_index"] = None
                scope += 1
                continue
            token["scope_index"] = scope

    def _argument_evidence(
        self,
        sentence: dict[str, Any],
        hit_terms: list[str],
    ) -> dict[str, Any]:
        tokens = sentence["tokens"]
        self._scope_map(tokens)
        hit_positions = {
            position
            for hit in sentence["sensitive_hits"]
            if hit["term"] in hit_terms
            for position in hit["token_positions"]
        }
        clause_ids = {
            tokens[position].get("clause_index")
            for position in hit_positions
            if 0 <= position < len(tokens)
        }
        clause_ids.discard(None)
        scope_ids = {
            tokens[position].get("scope_index")
            for position in hit_positions
            if 0 <= position < len(tokens)
        }
        scope_ids.discard(None)

        def in_scope(token: dict[str, Any]) -> bool:
            return not scope_ids or token.get("scope_index") in scope_ids

        def mention(token: dict[str, Any], role: str, type_name: str) -> dict[str, Any]:
            return {
                "role": role,
                "type": type_name,
                "text": token["word"],
                "token_position": token["position"],
                "relation": token["relation"],
                "head_position": token["head_position"],
                "clause_index": token.get("clause_index"),
            }

        evidence: dict[str, Any] = {
            "subject": [],
            "object": [],
            "person": [],
            "organization": [],
            "document": [],
            "reason": [],
            "event": [],
            "penalty": [],
            "location": [],
            "date": [],
            "negation_tokens": [],
            "passive_tokens": [],
            "ambiguous_negation": False,
            "negative_hit_terms": [],
            "positive_hit_terms": [],
            "scope_ids": sorted(scope_ids),
            "clause_ids": sorted(clause_ids),
        }
        negative_scope_ids: set[int] = set()
        for token in tokens:
            semantic = token["semantic"]
            if token["word"] in NEGATION_WORDS or token["relation"] == "neg":
                if in_scope(token):
                    if token.get("scope_index") is not None:
                        negative_scope_ids.add(token["scope_index"])
                    evidence["negation_tokens"].append(
                        {
                            "word": token["word"],
                            "token_position": token["position"],
                            "relation": token["relation"],
                            "head_position": token["head_position"],
                        }
                    )
            if token["word"] in PASSIVE_WORDS:
                if in_scope(token):
                    evidence["passive_tokens"].append(
                        {
                            "word": token["word"],
                            "token_position": token["position"],
                            "relation": token["relation"],
                            "head_position": token["head_position"],
                        }
                    )
            if not in_scope(token):
                continue
            if semantic in {"person", "person_ref"}:
                evidence["person"].append(
                    mention(token, "person", "person")
                )
            if semantic in {"organization", "organization_ref"}:
                evidence["organization"].append(
                    mention(token, "organization", "organization")
                )
            if semantic in {"document", "document_ref"}:
                evidence["document"].append(
                    mention(token, "document", "document")
                )
            if semantic in {"event"} or token["word"] in EVENT_SUFFIXES:
                evidence["event"].append(mention(token, "event", "event"))
            if token["relation"] in {"nsubj", "nsubj:pass"} and semantic in {
                "person",
                "organization",
                "person_ref",
                "organization_ref",
                "pronoun",
            }:
                evidence["subject"].append(
                    mention(token, "subject", semantic.replace("_ref", ""))
                )
            if token["relation"] in {
                "obj",
                "obl:patient",
                "xcomp",
                "obj:patient",
                "iobj",
            } and semantic in {
                "person",
                "organization",
                "person_ref",
                "organization_ref",
                "document",
                "document_ref",
                "event",
                "noun",
            }:
                evidence["object"].append(
                    mention(token, "object", semantic.replace("_ref", ""))
                )
            if token["relation"] == "obl:reason":
                evidence["reason"].append(mention(token, "reason", "event"))
            if semantic == "place":
                evidence["location"].append(mention(token, "location", "location"))
            if semantic == "time":
                evidence["date"].append(mention(token, "date", "date"))
        evidence["penalty"] = [
            {
                "role": "penalty",
                "type": "penalty",
                "text": term,
                "token_positions": [
                    hit["token_positions"]
                    for hit in sentence["sensitive_hits"]
                    if hit["term"] == term
                ],
            }
            for term in hit_terms
        ]
        for term in hit_terms:
            term_scopes = {
                tokens[position].get("scope_index")
                for hit in sentence["sensitive_hits"]
                if hit["term"] == term
                for position in hit["token_positions"]
                if 0 <= position < len(tokens)
            }
            term_scopes.discard(None)
            target = (
                evidence["negative_hit_terms"]
                if term_scopes & negative_scope_ids
                else evidence["positive_hit_terms"]
            )
            target.append(term)
        # Surface reason extraction supplements the dependency output for
        # patterns such as “因工作失误受到通报”.
        text = sentence["text"]
        for prep in REASON_PREPOSITIONS:
            marker = text.find(prep)
            if marker < 0:
                continue
            for token in tokens:
                if token["semantic"] in {"event", "noun"} and token["start_char"] > marker:
                    exists = any(
                        item["token_position"] == token["position"]
                        for item in evidence["reason"]
                    )
                    if not exists and token["word"] not in STOPWORDS:
                        evidence["reason"].append(
                            mention(token, "reason", "event")
                        )
                        break
        contexts = [
            sentence["text"][
                max(0, hit["start_char"] - 12):min(
                    len(sentence["text"]), hit["end_char"] + 12
                )
            ]
            for hit in sentence["sensitive_hits"]
            if hit["term"] in hit_terms
        ]
        evidence["ambiguous_negation"] = any(
            marker in context
            for context in contexts
            for marker in (
                "不排除",
                "不能排除",
                "难以排除",
                "不否认",
                "未必",
                "可能",
                "尚待",
                "无法确认",
            )
        )
        return evidence

    def _role_check(
        self, required_roles: dict[str, list[str]], evidence: dict[str, Any]
    ) -> tuple[bool, list[dict[str, Any]]]:
        missing: list[dict[str, Any]] = []
        for role, allowed_types in sorted(required_roles.items()):
            candidates = list(evidence.get(role, []))
            if role == "event":
                candidates.extend(evidence.get("reason", []))
            if role in {"penalty", "decision"}:
                candidates.extend(evidence.get("penalty", []))
            if allowed_types:
                allowed_types = sorted(allowed_types)
                filtered = [
                    item for item in candidates if item.get("type") in allowed_types
                ]
            else:
                filtered = candidates
            if not filtered:
                missing.append(
                    {"role": role, "allowed_types": sorted(allowed_types)}
                )
        return not missing, missing

    def _automatic_role_check(
        self,
        categories: list[str],
        evidence: dict[str, Any],
        matched_terms: list[str],
        sentence_text: str = "",
    ) -> tuple[bool, list[dict[str, Any]]]:
        if any(category in CATEGORY_PERSONAL_INFO for category in categories):
            concrete_terms = {
                "身份证号",
                "身份证号码",
                "手机号",
                "手机号码",
                "电话号码",
                "联系方式",
                "家庭住址",
                "住址",
                "银行卡号",
                "护照号",
            }
            has_concrete_term = any(term in concrete_terms for term in matched_terms)
            has_identifier = bool(
                re.search(
                    r"(?:身份证|证件|账号|卡号|电话|手机)[：: ]*[0-9A-Za-z*]{6,}|"
                    r"[0-9]{8,}|1[3-9]\d{9}",
                    sentence_text,
                )
            )
            complete = has_concrete_term or has_identifier
            return complete, (
                []
                if complete
                else [{"role": "identifiable_personal_value"}]
            )
        if any(category in CATEGORY_SENSITIVE_HINTS for category in categories):
            has_person = bool(evidence["person"])
            has_subject = bool(evidence["subject"])
            missing = []
            if not has_person:
                missing.append({"role": "person"})
            if not has_subject:
                missing.append({"role": "subject"})
            return has_person and has_subject, missing
        return bool(matched_terms), (
            [] if matched_terms else [{"role": "sensitive_term"}]
        )

    def _quoted_mention(self, sentence: str, hit: dict[str, Any]) -> bool:
        start = hit["start_char"]
        end = hit["end_char"]
        context = sentence[max(0, start - 10):min(len(sentence), end + 10)]
        markers = ("“", "”", "‘", "’", "一词", "误写", "误用", "所谓", "字样", "引号")
        return any(marker in context for marker in markers)

    def _build_sensitive_items(
        self,
        paragraphs: list[dict[str, Any]],
        sentences: list[dict[str, Any]],
        words: list[dict[str, Any]],
        rules: list[dict[str, Any]],
        chapters: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        for sentence in sentences:
            if not sentence["sensitive_hits"]:
                continue
            sentence_hit_terms = {hit["term"] for hit in sentence["sensitive_hits"]}
            matched_rules = [
                rule
                for rule in rules
                if sentence_hit_terms & set(rule["trigger_terms"])
            ]
            groups: list[dict[str, Any]] = []
            if matched_rules:
                for rule in matched_rules:
                    terms = sorted(sentence_hit_terms & set(rule["trigger_terms"]))
                    groups.append(
                        {
                            "group_id": rule["rule_id"],
                            "categories": rule["categories"],
                            "severity": rule["severity"],
                            "desensitization": rule["desensitization"],
                            "required_roles": rule["required_roles"],
                            "matched_terms": terms,
                            "rule": rule,
                        }
                    )
                covered_terms = {
                    term for group in groups for term in group["matched_terms"]
                }
                for category, terms in sensitive_term_map(words).items():
                    matched = sorted((sentence_hit_terms - covered_terms) & terms)
                    if not matched:
                        continue
                    severity = next(
                        (
                            word["severity"]
                            for word in words
                            if word["term"] in matched
                        ),
                        "medium",
                    )
                    advice = next(
                        (
                            word["desensitization"]
                            for word in words
                            if word["term"] in matched
                        ),
                        DEFAULT_SENSITIVE_ADVICE,
                    )
                    groups.append(
                        {
                            "group_id": f"leftover-{category}",
                            "categories": [category],
                            "severity": severity,
                            "desensitization": advice,
                            "required_roles": {},
                            "matched_terms": matched,
                            "rule": None,
                        }
                    )
                    covered_terms.update(matched)
            else:
                for category, terms in sensitive_term_map(words).items():
                    matched = sorted(sentence_hit_terms & terms)
                    if not matched:
                        continue
                    categories = [category]
                    severity = next(
                        (
                            word["severity"]
                            for word in words
                            if word["term"] in matched
                        ),
                        "medium",
                    )
                    advice = next(
                        (
                            word["desensitization"]
                            for word in words
                            if word["term"] in matched
                        ),
                        DEFAULT_SENSITIVE_ADVICE,
                    )
                    groups.append(
                        {
                            "group_id": f"category-{category}",
                            "categories": categories,
                            "severity": severity,
                            "desensitization": advice,
                            "required_roles": {},
                            "matched_terms": matched,
                            "rule": None,
                        }
                    )
            for group in groups:
                hit_records = [
                    hit
                    for hit in sentence["sensitive_hits"]
                    if hit["term"] in group["matched_terms"]
                ]
                if not hit_records:
                    continue
                evidence = self._argument_evidence(sentence, group["matched_terms"])
                negated = bool(evidence["negation_tokens"])
                ambiguous_negation = bool(evidence.get("ambiguous_negation"))
                group_terms = set(group["matched_terms"])
                negative_terms = group_terms & set(
                    evidence.get("negative_hit_terms", [])
                )
                positive_terms = group_terms & set(
                    evidence.get("positive_hit_terms", [])
                )
                negation_mixed = bool(negative_terms and positive_terms)
                negation_applies_to_group = bool(
                    negative_terms and not positive_terms
                )
                quoted = any(
                    self._quoted_mention(sentence["text"], hit) for hit in hit_records
                )
                passive = bool(evidence["passive_tokens"])
                if group["required_roles"]:
                    complete, missing = self._role_check(
                        group["required_roles"], evidence
                    )
                else:
                    complete, missing = self._automatic_role_check(
                        group["categories"],
                        evidence,
                        group["matched_terms"],
                        sentence["text"],
                    )
                if negation_mixed:
                    status = "needs_review"
                    is_sensitive = False
                    grading = "pending"
                    reason = "同一敏感规则命中跨越否定与肯定分句，需人工分离论元归属"
                elif negation_applies_to_group and ambiguous_negation:
                    status = "needs_review"
                    is_sensitive = False
                    grading = "pending"
                    reason = "否定成分与不排除/可能等模糊限定并存，需人工判断语境"
                elif negation_applies_to_group:
                    status = "negated"
                    is_sensitive = False
                    grading = "none"
                    reason = "命中敏感词所在小句含否定成分，按否定语境排除"
                elif quoted:
                    status = "quoted_mention"
                    is_sensitive = False
                    grading = "none"
                    reason = "敏感词处于引述、误写或术语说明语境，不指向现实处分事实"
                elif not complete:
                    status = "needs_review"
                    is_sensitive = False
                    grading = "pending"
                    reason = "敏感词命中，但主语、宾语、事由或处分论元证据不足"
                else:
                    status = "confirmed"
                    is_sensitive = True
                    grading = group["severity"]
                    reason = "敏感词命中且依存论元组合完整"
                first = min(hit_records, key=lambda hit: hit["start_char"])
                last = max(hit_records, key=lambda hit: hit["end_char"])
                chapter = self._chapter_for_paragraph(
                    chapters, sentence["paragraph_index"]
                )
                item_id = deterministic_id(
                    "sens",
                    sentence["sentence_id"],
                    "|".join(group["categories"]),
                    group["group_id"],
                )
                dependency_evidence = [
                    {
                        "word": token["word"],
                        "head_position": token["head_position"],
                        "head_word": (
                            sentence["tokens"][token["head_position"]]["word"]
                            if 0 <= token["head_position"] < len(sentence["tokens"])
                            else None
                        ),
                        "relation": token["relation"],
                        "clause_index": token.get("clause_index"),
                    }
                    for position in {
                        pos
                        for hit in hit_records
                        for pos in hit["token_positions"]
                    }
                    if 0 <= position < len(sentence["tokens"])
                    for token in [sentence["tokens"][position]]
                ]
                dependency_evidence.extend(
                    {
                        "word": item["text"],
                        "head_position": item["head_position"],
                        "relation": item["relation"],
                        "role": item["role"],
                    }
                    for role in ("subject", "object", "reason")
                    for item in evidence[role]
                )
                advice = group["desensitization"]
                if status == "negated":
                    advice = "否定语境无需脱敏；开放意见中保留“未发现/不构成”等否定限定语"
                elif status == "quoted_mention":
                    advice = "保留引述语境并核对原文，不得仅凭词形判定为敏感事实"
                elif status == "needs_review":
                    advice = "暂缓脱敏执行，待审核员核对人名、机构、事由与处分论元"
                items.append(
                    {
                        "item_id": item_id,
                        "sentence_id": sentence["sentence_id"],
                        "paragraph_id": sentence["paragraph_id"],
                        "paragraph_index": sentence["paragraph_index"],
                        "sentence_index": sentence["sentence_index"],
                        "chapter_id": chapter["chapter_id"] if chapter else None,
                        "chapter_no": chapter["chapter_no"] if chapter else None,
                        "text": sentence["text"],
                        "start_char": sentence["start_char"] + first["start_char"],
                        "end_char": sentence["start_char"] + last["end_char"],
                        "sentence_start_char": sentence["start_char"],
                        "sentence_end_char": sentence["end_char"],
                        "token_positions": sorted(
                            {
                                position
                                for hit in hit_records
                                for position in hit["token_positions"]
                            }
                        ),
                        "category": group["categories"][0],
                        "categories": group["categories"],
                        "matched_terms": group["matched_terms"],
                        "severity": group["severity"] if is_sensitive else grading,
                        "grading": grading,
                        "status": status,
                        "is_sensitive": is_sensitive,
                        "passive_voice": passive,
                        "negation_detected": negated,
                        "negation_mixed": negation_mixed,
                        "quoted_mention": quoted,
                        "reason": reason,
                        "desensitization": advice,
                        "rule_id": group["rule"]["rule_id"] if group["rule"] else None,
                        "rule_name": group["rule"]["name"] if group["rule"] else group["group_id"],
                        "role_check": {
                            "required": group["required_roles"],
                            "complete": complete,
                            "missing": missing,
                        },
                        "evidence": {
                            "matched_terms": group["matched_terms"],
                            "subject": evidence["subject"],
                            "object": evidence["object"],
                            "person": evidence["person"],
                            "organization": evidence["organization"],
                            "reason": evidence["reason"],
                            "event": evidence["event"],
                            "penalty": evidence["penalty"],
                            "negation_tokens": evidence["negation_tokens"],
                            "passive_tokens": evidence["passive_tokens"],
                            "ambiguous_negation": ambiguous_negation,
                            "negative_hit_terms": evidence.get(
                                "negative_hit_terms", []
                            ),
                            "positive_hit_terms": evidence.get(
                                "positive_hit_terms", []
                            ),
                            "clause_ids": evidence["clause_ids"],
                            "scope_ids": evidence["scope_ids"],
                            "dependencies": dependency_evidence,
                        },
                        "manual": False,
                        "manual_decision": None,
                    }
                )
        # Remove exact duplicate items produced by redundant rules/categories.
        deduplicated: list[dict[str, Any]] = []
        seen: set[tuple[str, str, str]] = set()
        for item in items:
            key = (
                item["sentence_id"],
                "|".join(sorted(item["categories"])),
                item["status"],
            )
            if key in seen:
                continue
            seen.add(key)
            deduplicated.append(item)
        return sorted(
            deduplicated,
            key=lambda item: (
                item["paragraph_index"],
                item["sentence_index"],
                item["start_char"],
                item["category"],
            ),
        )

    def _attach_sensitive_to_chapters(
        self,
        chapters: list[dict[str, Any]],
        sensitive_items: list[dict[str, Any]],
        paragraph_metrics: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        for item in sensitive_items:
            chapter = self._chapter_for_paragraph(chapters, item["paragraph_index"])
            item["chapter_id"] = chapter["chapter_id"] if chapter else None
            item["chapter_no"] = chapter["chapter_no"] if chapter else None
        for chapter in chapters:
            chapter["sensitive_item_ids"] = [
                item["item_id"]
                for item in sensitive_items
                if chapter["start_paragraph_index"]
                <= item["paragraph_index"]
                <= chapter["end_paragraph_index"]
            ]
            chapter["sensitive_counts"] = {
                status: sum(
                    1
                    for item in sensitive_items
                    if item["item_id"] in chapter["sensitive_item_ids"]
                    and item["status"] == status
                )
                for status in ("confirmed", "needs_review", "negated", "quoted_mention", "dismissed")
            }
        del paragraph_metrics
        return chapters

    def _build_review_queue(
        self,
        boundaries: list[dict[str, Any]],
        paragraph_metrics: list[dict[str, Any]],
        sensitive_items: list[dict[str, Any]],
        thresholds: dict[str, float],
    ) -> list[dict[str, Any]]:
        queue: list[dict[str, Any]] = []
        for boundary in boundaries:
            if not (
                boundary["status"] == "needs_review"
                or (boundary["candidate"] and boundary["near_threshold"])
            ):
                continue
            if boundary["near_threshold"]:
                cause = "主题渐变"
            elif (
                paragraph_metrics[boundary["after_paragraph_index"]].get("mixed_paragraph")
                or paragraph_metrics[boundary["before_paragraph_index"]].get("mixed_paragraph")
            ):
                cause = "混段"
            else:
                cause = "主题渐变"
            queue.append(
                {
                    "review_item_id": deterministic_id(
                        "review", boundary["boundary_id"], cause
                    ),
                    "type": "boundary",
                    "target_type": "boundary",
                    "target_id": boundary["boundary_id"],
                    "status": "pending",
                    "reason": cause,
                    "provisional_status": boundary["status"],
                    "explanation": (
                        f"{boundary['after_paragraph_id']} 与 "
                        f"{boundary['before_paragraph_id']} 的主题差异为 "
                        f"{boundary['topic_diff']:.3f}，处于确认阈值附近；"
                        f"跨段依存连接 {boundary['dependency_link_strength']:.3f}。"
                    ),
                    "location": {
                        "paragraph_index": boundary["after_paragraph_index"],
                        "after_paragraph_id": boundary["after_paragraph_id"],
                        "before_paragraph_id": boundary["before_paragraph_id"],
                    },
                    "candidate_boundary": {
                        "after_paragraph_index": boundary["after_paragraph_index"],
                        "before_paragraph_index": boundary["before_paragraph_index"],
                    },
                    "candidate_categories": [],
                    "evidence": boundary["evidence"],
                }
            )
        for paragraph in paragraph_metrics:
            if not paragraph.get("mixed_paragraph"):
                continue
            queue.append(
                {
                    "review_item_id": deterministic_id(
                        "review", "mixed", paragraph["paragraph_id"]
                    ),
                    "type": "mixed_paragraph",
                    "target_type": "topic",
                    "target_id": paragraph["paragraph_id"],
                    "status": "pending",
                    "reason": "混段",
                    "explanation": (
                        f"段落 {paragraph['paragraph_id']} 前半主题"
                        f"“{paragraph['top_topics'][0]['topic'] if paragraph['top_topics'] else '未分类'}”"
                        f"与后半主题差异 {paragraph['internal_topic_shift']:.3f}，"
                        "存在一段多主题现象。"
                    ),
                    "location": {
                        "paragraph_id": paragraph["paragraph_id"],
                        "paragraph_index": paragraph["paragraph_index"],
                        "candidate_split_after_sentence_index": paragraph[
                            "candidate_split_after_sentence_index"
                        ],
                    },
                    "candidate_boundary": (
                        {
                            "paragraph_id": paragraph["paragraph_id"],
                            "after_sentence_index": paragraph[
                                "candidate_split_after_sentence_index"
                            ],
                        }
                        if paragraph["candidate_split_after_sentence_index"] is not None
                        else None
                    ),
                    "candidate_categories": [],
                    "evidence": {
                        "internal_topic_shift": paragraph["internal_topic_shift"],
                        "score_curve": paragraph["score_curve"],
                    },
                }
            )
        for item in sensitive_items:
            if item["status"] not in {"needs_review", "negated", "quoted_mention"}:
                continue
            if item["status"] == "negated":
                reason = "否定语境"
            elif item["status"] == "quoted_mention":
                reason = "论元歧义"
            else:
                reason = "论元歧义"
            queue.append(
                {
                    "review_item_id": deterministic_id("review", item["item_id"], reason),
                    "type": "sensitive",
                    "target_type": "sensitive",
                    "target_id": item["item_id"],
                    "status": "pending",
                    "reason": reason,
                    "explanation": item["reason"]
                    + "；候选类别："
                    + "、".join(item["categories"]),
                    "location": {
                        "paragraph_id": item["paragraph_id"],
                        "paragraph_index": item["paragraph_index"],
                        "sentence_id": item["sentence_id"],
                        "sentence_index": item["sentence_index"],
                        "start_char": item["start_char"],
                        "end_char": item["end_char"],
                    },
                    "candidate_boundary": None,
                    "candidate_categories": item["categories"],
                    "target_sensitive_item_id": item["item_id"],
                    "evidence": item["evidence"],
                }
            )
        return queue

    def _build_open_opinions(
        self,
        chapters: list[dict[str, Any]],
        sensitive_items: list[dict[str, Any]],
        review_queue: list[dict[str, Any]],
    ) -> list[dict[str, Any]]:
        opinions: list[dict[str, Any]] = []
        for chapter in chapters:
            chapter_items = [
                item
                for item in sensitive_items
                if item["item_id"] in chapter["sensitive_item_ids"]
            ]
            confirmed = [
                item for item in chapter_items if item["status"] == "confirmed"
            ]
            pending = [
                item
                for item in review_queue
                if item["status"] == "pending"
                and (
                    (
                        item.get("location", {}).get("paragraph_index") is not None
                        and chapter["start_paragraph_index"]
                        <= int(item["location"]["paragraph_index"])
                        <= chapter["end_paragraph_index"]
                    )
                    or (
                        item["target_type"] == "boundary"
                        and item.get("location", {}).get("after_paragraph_index")
                        == chapter["end_paragraph_index"]
                    )
                )
            ]
            high = [item for item in confirmed if item.get("severity") == "high"]
            if pending:
                opening = "需复核裁定后开放"
            elif high:
                opening = "脱敏后控制开放"
            elif confirmed:
                opening = "脱敏后开放"
            else:
                opening = "可直接开放"
            advisories = sorted(
                {
                    item["desensitization"]
                    for item in confirmed
                    if item.get("desensitization")
                }
            )
            if not advisories:
                advisories = ["无需脱敏；保留原文否定限定与上下文"]
            opinion = {
                "chapter_id": chapter["chapter_id"],
                "chapter_no": chapter["chapter_no"],
                "theme_label": chapter["theme_label"],
                "theme_labels": chapter["theme_labels"],
                "paragraph_range": {
                    "start_paragraph_index": chapter["start_paragraph_index"],
                    "end_paragraph_index": chapter["end_paragraph_index"],
                    "start_paragraph_id": chapter["start_paragraph_id"],
                    "end_paragraph_id": chapter["end_paragraph_id"],
                },
                "boundary_reason": chapter["boundary_reason"],
                "topic_difference_from_previous": chapter[
                    "topic_difference_from_previous"
                ],
                "theme_difference_evidence": chapter.get("boundary_metrics"),
                "confirmed_sensitive_count": len(confirmed),
                "pending_ruling_count": len(pending),
                "pending_positions": [
                    {
                        "review_item_id": item["review_item_id"],
                        "type": item["type"],
                        "reason": item["reason"],
                        "location": item["location"],
                    }
                    for item in pending
                ],
                "sensitive_items": [
                    {
                        "item_id": item["item_id"],
                        "sentence_id": item["sentence_id"],
                        "category": item["category"],
                        "status": item["status"],
                        "severity": item["severity"],
                        "start_char": item["start_char"],
                        "end_char": item["end_char"],
                    }
                    for item in chapter_items
                    if item["status"] in {"confirmed", "needs_review", "negated", "quoted_mention"}
                ],
                "desensitization_recommendations": advisories,
                "opening_opinion": opening,
            }
            chapter["opening_opinion"] = opening
            chapter["pending_review_item_ids"] = [
                item["review_item_id"] for item in pending
            ]
            opinions.append(opinion)
        return opinions

    def evaluate(
        self,
        annotation: dict[str, Any],
        boundaries: list[dict[str, Any]],
        sensitive_items: list[dict[str, Any]],
    ) -> dict[str, Any]:
        expected_boundaries = {
            int(item["after_paragraph_index"])
            for item in annotation.get("boundaries", [])
        }
        predicted_boundaries = {
            int(item["after_paragraph_index"])
            for item in boundaries
            if item["status"] == "confirmed"
        }
        boundary_hits = expected_boundaries & predicted_boundaries
        boundary_precision = (
            len(boundary_hits) / len(predicted_boundaries)
            if predicted_boundaries
            else 0.0
        )
        boundary_recall = (
            len(boundary_hits) / len(expected_boundaries)
            if expected_boundaries
            else 0.0
        )
        boundary_f1 = (
            2 * boundary_precision * boundary_recall
            / (boundary_precision + boundary_recall)
            if boundary_precision + boundary_recall
            else 0.0
        )
        expected_sensitive = {
            (str(item["sentence_id"]), str(item["category"]))
            for item in annotation.get("sensitive_entries", [])
        }
        predicted_sensitive = {
            (item["sentence_id"], category)
            for item in sensitive_items
            if item.get("is_sensitive") is True
            for category in set(item.get("categories", [item["category"]]))
        }
        sensitive_hits = expected_sensitive & predicted_sensitive
        sensitive_precision = (
            len(sensitive_hits) / len(predicted_sensitive)
            if predicted_sensitive
            else 0.0
        )
        sensitive_recall = (
            len(sensitive_hits) / len(expected_sensitive)
            if expected_sensitive
            else 0.0
        )
        sensitive_f1 = (
            2 * sensitive_precision * sensitive_recall
            / (sensitive_precision + sensitive_recall)
            if sensitive_precision + sensitive_recall
            else 0.0
        )
        return {
            "has_annotation": bool(expected_boundaries or expected_sensitive),
            "boundary_hits": sorted(boundary_hits),
            "expected_boundaries": sorted(expected_boundaries),
            "predicted_boundaries": sorted(predicted_boundaries),
            "boundary_missed": sorted(expected_boundaries - predicted_boundaries),
            "boundary_false_positives": sorted(
                predicted_boundaries - expected_boundaries
            ),
            "boundary_hit_rate": round(boundary_recall, 6),
            "boundary_precision": round(boundary_precision, 6),
            "boundary_recall": round(boundary_recall, 6),
            "boundary_f1": round(boundary_f1, 6),
            "sensitive_hits": [
                {"sentence_id": sentence_id, "category": category}
                for sentence_id, category in sorted(sensitive_hits)
            ],
            "expected_sensitive": [
                {"sentence_id": sentence_id, "category": category}
                for sentence_id, category in sorted(expected_sensitive)
            ],
            "predicted_sensitive": [
                {"sentence_id": sentence_id, "category": category}
                for sentence_id, category in sorted(predicted_sensitive)
            ],
            "sensitive_missed": [
                {"sentence_id": sentence_id, "category": category}
                for sentence_id, category in sorted(
                    expected_sensitive - predicted_sensitive
                )
            ],
            "sensitive_false_positives": [
                {"sentence_id": sentence_id, "category": category}
                for sentence_id, category in sorted(
                    predicted_sensitive - expected_sensitive
                )
            ],
            "sensitive_hit_rate": round(sensitive_recall, 6),
            "sensitive_precision": round(sensitive_precision, 6),
            "sensitive_recall": round(sensitive_recall, 6),
            "sensitive_f1": round(sensitive_f1, 6),
        }

    def result_fingerprint(self, result: dict[str, Any]) -> str:
        stable = {
            key: value
            for key, value in result.items()
            if key
            not in {
                "version_id",
                "version_no",
                "parent_version_no",
                "created_at",
                "result_fingerprint",
                "affected_chapter_ids",
                "ruling_history",
            }
        }
        encoded = json.dumps(
            stable, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def apply_rulings(
        self, original_state: dict[str, Any], rulings_payload: dict[str, Any]
    ) -> dict[str, Any]:
        state = json.loads(json.dumps(original_state, ensure_ascii=False))
        boundaries = state["boundaries"]
        sensitive_items = state["sensitive_items"]
        chapters_before = state["chapters"]
        affected_chapter_ids: set[str] = set()
        touched_boundary_indices: set[int] = set()
        resolved_targets: set[tuple[str, str]] = set()
        resolved_review_item_ids: set[str] = set()
        source_version_no = state.get("version_no")
        normalized_rulings = rulings_payload.get("rulings", [])
        applied: list[dict[str, Any]] = []

        for raw_ruling in normalized_rulings:
            target_type = str(
                _first(raw_ruling, ("target_type", "type"), "")
            ).lower()
            target_id = str(_first(raw_ruling, ("target_id", "id"), ""))
            decision = str(
                _first(raw_ruling, ("decision", "action"), "")
            ).strip()
            category = raw_ruling.get("category")
            severity = raw_ruling.get("severity")
            desensitization = raw_ruling.get("desensitization")
            reason = raw_ruling.get("reason", "")

            if target_type in {
                "boundary",
                "chapter_boundary",
                "review_boundary",
                "章节边界",
            }:
                target = next(
                    (
                        boundary
                        for boundary in boundaries
                        if boundary["boundary_id"] == target_id
                        or boundary["before_paragraph_id"] == target_id
                        or f"{boundary['after_paragraph_index']}" == target_id
                    ),
                    None,
                )
                if target is None:
                    applied.append(
                        {
                            "target_type": target_type,
                            "target_id": target_id,
                            "applied": False,
                            "error": "boundary not found",
                        }
                    )
                    continue
                before_chapter = self._chapter_for_paragraph(
                    chapters_before, target["after_paragraph_index"]
                )
                after_chapter = self._chapter_for_paragraph(
                    chapters_before, target["before_paragraph_index"]
                )
                for chapter in (before_chapter, after_chapter):
                    if chapter:
                        affected_chapter_ids.add(chapter["chapter_id"])
                touched_boundary_indices.add(target["after_paragraph_index"])
                normalized = decision.lower()
                if normalized in {"confirm", "confirmed", "confirm_boundary", "确认"}:
                    target["status"] = "confirmed"
                    target["confirm"] = True
                    target["candidate"] = True
                elif normalized in {
                    "reject",
                    "rejected",
                    "not_boundary",
                    "reject_boundary",
                    "否认",
                    "并入",
                }:
                    target["status"] = "rejected"
                    target["confirm"] = False
                elif normalized in {"review", "pending", "待定"}:
                    target["status"] = "needs_review"
                    target["confirm"] = False
                else:
                    applied.append(
                        {
                            "target_type": target_type,
                            "target_id": target_id,
                            "applied": False,
                            "error": f"unsupported boundary decision: {decision}",
                        }
                    )
                    continue
                target["manual"] = True
                target["manual_decision"] = decision
                target["manual_reason"] = reason
                target["reason"] = (
                    f"审核员裁定：{decision}"
                    + (f"；{reason}" if reason else "")
                )
                if target["status"] in {"confirmed", "rejected"}:
                    resolved_targets.add(("boundary", target["boundary_id"]))
                applied.append(
                    {
                        "target_type": "boundary",
                        "target_id": target["boundary_id"],
                        "decision": decision,
                        "applied": True,
                    }
                )
                continue

            if target_type in {
                "sensitive",
                "sensitive_item",
                "sensitive_entry",
                "敏感条目",
            }:
                target = next(
                    (
                        item
                        for item in sensitive_items
                        if item["item_id"] == target_id
                    ),
                    None,
                )
                if target is None:
                    applied.append(
                        {
                            "target_type": target_type,
                            "target_id": target_id,
                            "applied": False,
                            "error": "sensitive item not found",
                        }
                    )
                    continue
                if target.get("chapter_id"):
                    affected_chapter_ids.add(target["chapter_id"])
                normalized = decision.lower()
                if normalized in {
                    "sensitive",
                    "confirm",
                    "confirmed",
                    "mark_sensitive",
                    "确认敏感",
                }:
                    target["status"] = "confirmed"
                    target["is_sensitive"] = True
                    if category:
                        target["category"] = str(category)
                        target["categories"] = [str(category)]
                    if severity:
                        target["severity"] = str(severity)
                        target["grading"] = str(severity)
                    else:
                        target["grading"] = target.get("severity", "medium")
                elif normalized in {
                    "not_sensitive",
                    "dismiss",
                    "dismissed",
                    "mark_not_sensitive",
                    "否",
                    "不敏感",
                }:
                    target["status"] = "dismissed"
                    target["is_sensitive"] = False
                    target["grading"] = "none"
                    target["severity"] = "none"
                elif normalized in {"negated", "否定语境"}:
                    target["status"] = "negated"
                    target["is_sensitive"] = False
                    target["grading"] = "none"
                    target["severity"] = "none"
                elif normalized in {"needs_review", "review", "pending", "待定"}:
                    target["status"] = "needs_review"
                    target["is_sensitive"] = False
                    target["grading"] = "pending"
                else:
                    applied.append(
                        {
                            "target_type": target_type,
                            "target_id": target_id,
                            "applied": False,
                            "error": f"unsupported sensitive decision: {decision}",
                        }
                    )
                    continue
                target["manual"] = True
                target["manual_decision"] = decision
                target["manual_reason"] = reason
                if desensitization:
                    target["desensitization"] = str(desensitization)
                target["reason"] = (
                    f"审核员裁定：{decision}"
                    + (f"；{reason}" if reason else "")
                )
                if target["status"] != "needs_review":
                    resolved_targets.add(("sensitive", target["item_id"]))
                applied.append(
                    {
                        "target_type": "sensitive",
                        "target_id": target["item_id"],
                        "decision": decision,
                        "applied": True,
                    }
                )
                continue

            if target_type in {"review_item", "review", "review_entry", "复核项"}:
                queue_item = next(
                    (
                        item
                        for item in state["review_queue"]
                        if item["review_item_id"] == target_id
                    ),
                    None,
                )
                if queue_item is None:
                    applied.append(
                        {
                            "target_type": target_type,
                            "target_id": target_id,
                            "applied": False,
                            "error": "review item not found",
                        }
                    )
                    continue
                queue_item["status"] = "resolved"
                queue_item["decision"] = decision
                queue_item["reason"] = (
                    f"审核员裁定：{decision}"
                    + (f"；{reason}" if reason else "")
                )
                if str(decision).lower() in {
                    "dismiss",
                    "resolve",
                    "confirmed",
                    "confirm",
                    "完成",
                    "裁定",
                }:
                    resolved_review_item_ids.add(target_id)
                nested_target = queue_item.get("target_id")
                nested_type = queue_item.get("target_type")
                if nested_type == "boundary":
                    nested_payload = {
                        "target_type": "boundary",
                        "target_id": nested_target,
                        "decision": (
                            "confirm"
                            if decision.lower()
                            in {"confirm", "boundary", "confirm_boundary", "确认"}
                            else "reject"
                        ),
                        "reason": reason,
                    }
                    # Apply recursively to the boundary target.
                    nested_state = self.apply_rulings(
                        state, {"rulings": [nested_payload]}
                    )
                    boundaries = nested_state["boundaries"]
                    sensitive_items = nested_state["sensitive_items"]
                    affected_chapter_ids.update(
                        nested_state.get("affected_chapter_ids", [])
                    )
                    resolved_targets.add(("boundary", str(nested_target)))
                elif nested_type == "sensitive":
                    nested_payload = {
                        "target_type": "sensitive",
                        "target_id": nested_target,
                        "decision": (
                            "sensitive"
                            if decision.lower()
                            in {"sensitive", "confirm", "mark_sensitive", "确认敏感"}
                            else "not_sensitive"
                        ),
                        "category": category,
                        "severity": severity,
                        "desensitization": desensitization,
                        "reason": reason,
                    }
                    nested_state = self.apply_rulings(
                        state, {"rulings": [nested_payload]}
                    )
                    boundaries = nested_state["boundaries"]
                    sensitive_items = nested_state["sensitive_items"]
                    affected_chapter_ids.update(
                        nested_state.get("affected_chapter_ids", [])
                    )
                    resolved_targets.add(("sensitive", str(nested_target)))
                applied.append(
                    {
                        "target_type": "review_item",
                        "target_id": target_id,
                        "decision": decision,
                        "applied": True,
                    }
                )
                continue

            applied.append(
                {
                    "target_type": target_type,
                    "target_id": target_id,
                    "applied": False,
                    "error": "unsupported target type",
                }
            )

        # Recompute boundaries -> chapter segmentation, sensitive-to-chapter
        # mapping and opinions. Existing manual decisions remain in the state.
        chapters_after = self._build_chapters(
            state["paragraphs"], boundaries, state["catalog_entries"]
        )
        state["boundaries"] = boundaries
        state["chapters"] = self._attach_sensitive_to_chapters(
            chapters_after, sensitive_items, state["paragraphs"]
        )
        for index in touched_boundary_indices:
            for paragraph_index in (index, index + 1):
                chapter = self._chapter_for_paragraph(
                    state["chapters"], paragraph_index
                )
                if chapter:
                    affected_chapter_ids.add(chapter["chapter_id"])
        state["sensitive_items"] = sensitive_items
        state["review_queue"] = self._build_review_queue(
            boundaries,
            state["paragraphs"],
            sensitive_items,
            state["parameters"]["thresholds"],
        )
        for item in state["review_queue"]:
            if (
                item["review_item_id"] in resolved_review_item_ids
                or (item["target_type"], item["target_id"]) in resolved_targets
            ):
                item["status"] = "resolved"
        state["open_opinions"] = self._build_open_opinions(
            state["chapters"], sensitive_items, state["review_queue"]
        )
        state["metrics"] = self.evaluate(
            state["annotation"], boundaries, sensitive_items
        )
        state["chapter_boundary_list"] = [
            {
                "boundary_id": boundary["boundary_id"],
                "after_paragraph_index": boundary["after_paragraph_index"],
                "after_paragraph_id": boundary["after_paragraph_id"],
                "before_paragraph_index": boundary["before_paragraph_index"],
                "before_paragraph_id": boundary["before_paragraph_id"],
                "left_topic": boundary["left_topic"],
                "right_topic": boundary["right_topic"],
                "topic_diff": boundary["topic_diff"],
                "dependency_link_strength": boundary[
                    "dependency_link_strength"
                ],
                "reason": boundary["reason"],
            }
            for boundary in boundaries
            if boundary["status"] == "confirmed"
        ]
        state["paragraph_topic_differences"] = [
            {
                "between_paragraph_indices": [
                    boundary["after_paragraph_index"],
                    boundary["before_paragraph_index"],
                ],
                "topic_diff": boundary["topic_diff"],
                "edge_topic_diff": boundary["edge_topic_diff"],
                "aggregate_topic_diff": boundary["aggregate_topic_diff"],
                "left_topic": boundary["left_topic"],
                "right_topic": boundary["right_topic"],
                "lexical_overlap": boundary["lexical_overlap"],
                "dependency_link_strength": boundary[
                    "dependency_link_strength"
                ],
                "status": boundary["status"],
                "reason": boundary["reason"],
            }
            for boundary in boundaries
        ]
        state["affected_chapter_ids"] = sorted(affected_chapter_ids)
        state["status"] = "adjudicated"
        state["kind"] = "adjudicated"
        state["rulings_applied"] = applied
        history_entry = {
            "source_version_no": source_version_no,
            "reviewer": rulings_payload.get("reviewer", "审核员"),
            "note": rulings_payload.get("note", ""),
            "rulings": normalized_rulings,
            "applied": applied,
            "affected_chapter_ids": state["affected_chapter_ids"],
        }
        state.setdefault("ruling_history", []).append(history_entry)
        state["summary"] = self._summarize(state)
        state["result_fingerprint"] = self.result_fingerprint(state)
        return state

    def _summarize(self, state: dict[str, Any]) -> dict[str, Any]:
        paragraphs = state["paragraphs"]
        sentences = state["sentences"]
        boundaries = state["boundaries"]
        sensitive_items = state["sensitive_items"]
        review_queue = state["review_queue"]
        return {
            "sentence_count": len(sentences),
            "paragraph_count": len(paragraphs),
            "chapter_count": len(state["chapters"]),
            "boundary_count": len(boundaries),
            "confirmed_boundary_count": sum(
                1 for boundary in boundaries if boundary["status"] == "confirmed"
            ),
            "sensitive_item_count": len(
                [item for item in sensitive_items if item.get("is_sensitive") is True]
            ),
            "needs_review_count": len(
                [item for item in review_queue if item.get("status") == "pending"]
            ),
            "evaluation": state["metrics"],
        }

