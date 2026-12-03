from __future__ import annotations

import hashlib
import re
from collections import Counter, OrderedDict
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from .knowledge import Knowledge, domain_key, search_variants
from .loaders import load_annotations, load_catalog, load_dictionary, load_text_records
from .models import (
    AnalysisBundle,
    Annotation,
    CandidateMatch,
    CatalogEntry,
    CueHit,
    DictionaryEntry,
    ExpansionScore,
    Sentence,
    Sense,
    TextRecord,
)
from .storage import ArchiveStore
from .textutil import (
    char_window,
    normalize_compare,
    normalize_surface,
    split_sentences,
)
from .tokenizer import ChineseTokenizer


DOMAIN_CUES: Dict[str, List[str]] = {
    "glaze": [
        "釉料",
        "釉",
        "釉浆",
        "釉色",
        "配方",
        "助熔",
        "熔剂",
        "调制",
        "熔融",
        "熔融温度",
        "着色",
    ],
    "glass_body": [
        "玻璃基体",
        "基体",
        "玻璃成分",
        "化学成分",
        "硅酸盐",
        "氧化钠",
        "氧化钙",
        "析晶",
    ],
    "soldering": [
        "焊边",
        "焊料",
        "焊接",
        "焊缝",
        "锡焊",
        "粘接",
        "接缝",
        "填缝",
        "压平",
    ],
    "drawing": [
        "图样",
        "图注",
        "图样说明",
        "图纸",
        "嵌条",
        "条带",
        "金属条",
        "色片",
        "边缘",
        "布置",
    ],
}

_SOURCE_ALIASES = {
    "repair": "repair",
    "repair_record": "repair",
    "repair_records": "repair",
    "修复记录": "repair",
    "修复": "repair",
    "drawing": "drawing",
    "drawing_note": "drawing",
    "drawing_notes": "drawing",
    "图样说明": "drawing",
    "图样": "drawing",
}

_OOV_ASCII_RE = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_/][A-Za-z0-9]+)*")
_OOV_NOTATION_RE = re.compile(
    r"(?:以下简称|简称|缩写|代号|略作|记作)\s*(?:为|是|作)?\s*[:：]?\s*"
    r"([A-Za-z0-9\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff._/-]{1,11})"
)


def _source_key(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    key = normalize_surface(str(value))
    return _SOURCE_ALIASES.get(key, key)


def _dedupe_scores(scores: List[ExpansionScore]) -> List[ExpansionScore]:
    result: List[ExpansionScore] = []
    seen: set[Tuple[str, str]] = set()
    for score in scores:
        key = (normalize_surface(score.text), domain_key(score.domain))
        if key in seen:
            continue
        seen.add(key)
        result.append(score)
    return result


def _score_sort_key(score: ExpansionScore) -> Tuple[float, float, str]:
    return (score.total_score, score.adjacency_score, score.text)


class Workbench:
    def __init__(
        self,
        dictionary_path: str,
        catalog_path: str,
        records_path: str,
        drawings_path: str,
        db_path: str,
        annotations_path: Optional[str] = None,
        record_ids: Optional[Sequence[str]] = None,
        min_margin: float = 0.8,
        context_window: int = 12,
        auto_confirm: bool = True,
    ) -> None:
        self.dictionary_entries = load_dictionary(dictionary_path)
        self.catalog_entries = load_catalog(catalog_path)
        self.raw_records = load_text_records(records_path, "repair")
        self.raw_records.extend(load_text_records(drawings_path, "drawing"))
        self.annotations = load_annotations(annotations_path)
        self.knowledge = Knowledge(self.dictionary_entries, self.catalog_entries)
        self.tokenizer = ChineseTokenizer(self.knowledge)
        self.store = ArchiveStore(db_path)
        self.record_ids = [str(value).strip() for value in (record_ids or []) if str(value).strip()]
        self.min_margin = float(min_margin)
        self.context_window = max(2, int(context_window))
        self.auto_confirm = bool(auto_confirm)
        self._domain_terms = self._build_domain_terms()

    def close(self) -> None:
        self.store.close()

    def _build_domain_terms(self) -> Dict[str, set[str]]:
        result = {key: set(values) for key, values in DOMAIN_CUES.items()}
        for entry in self.dictionary_entries:
            for sense in entry.senses:
                key = domain_key(sense.domain)
                if not key:
                    continue
                result.setdefault(key, set())
                result[key].update(sense.context_terms)
                result[key].update(sense.section_terms)
        return result

    def _coalesced_records(self) -> List[TextRecord]:
        selected = set(self.record_ids)
        groups: "OrderedDict[str, OrderedDict[str, List[str]]]" = OrderedDict()
        for record in self.raw_records:
            if selected and record.record_id not in selected:
                continue
            source_key = _source_key(record.source) or record.source
            source_group = groups.setdefault(record.record_id, OrderedDict())
            source_group.setdefault(source_key, []).append(record.text)

        coalesced: List[TextRecord] = []
        for record_id, sources in groups.items():
            for source, chunks in sources.items():
                text = "\n".join(chunk for chunk in chunks if chunk)
                if text:
                    coalesced.append(TextRecord(record_id, source, text))
        return coalesced

    def analyze(self) -> AnalysisBundle:
        coalesced = self._coalesced_records()
        grouped: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()
        ordered_results: List[Dict[str, Any]] = []
        low_confidence: List[Dict[str, Any]] = []
        unregistered: List[Dict[str, Any]] = []
        replacements_total = 0
        confirmed_reused = 0

        for record in coalesced:
            source_result = self._analyze_source(record)
            grouped.setdefault(record.record_id, []).append(source_result)
            low_confidence.extend(source_result["_internal_low_confidence"])
            unregistered.extend(source_result["_internal_unregistered"])
            replacements_total += len(source_result["replacements"])
            confirmed_reused += sum(
                1
                for candidate in source_result["candidates"]
                if candidate.get("confirmed_reused")
            )
            confirmed_reused += sum(
                1
                for candidate in source_result["unregistered_candidates"]
                if candidate.get("confirmed_reused")
            )
            ordered_results.append(source_result)

        record_results: List[Dict[str, Any]] = []
        for record_id, sources in grouped.items():
            public_sources = []
            for source in sources:
                public = dict(source)
                public.pop("_internal_candidates", None)
                public.pop("_internal_low_confidence", None)
                public.pop("_internal_unregistered", None)
                public_sources.append(public)
            record_results.append(
                {
                    "record_id": record_id,
                    "sources": public_sources,
                }
            )

        candidate_count = sum(
            len(source["_internal_candidates"]) for source in ordered_results
        )
        summary = {
            "record_count": len(record_results),
            "source_count": len(ordered_results),
            "candidate_count": candidate_count,
            "high_confidence_count": sum(
                1
                for source in ordered_results
                for candidate in source["candidates"]
                if candidate["confidence"] == "high"
            ),
            "low_confidence_count": len(low_confidence),
            "unregistered_candidate_count": len(unregistered),
            "replacement_count": replacements_total,
            "confirmed_reused_count": confirmed_reused,
            "pending_queue_count": len(self.store.list_low_confidence()),
        }

        annotation_check = None
        if self.annotations:
            selected_ids = {record.record_id for record in coalesced}
            selected_annotations = [
                annotation
                for annotation in self.annotations
                if annotation.record_id in selected_ids
            ]
            annotation_check = self._check_annotations(
                selected_annotations, ordered_results
            )

        return AnalysisBundle(
            records=record_results,
            ordered_results=ordered_results,
            low_confidence=low_confidence,
            unregistered=unregistered,
            summary=summary,
            annotation_check=annotation_check,
        )

    def _analyze_source(self, record: TextRecord) -> Dict[str, Any]:
        text = record.text
        sentences = [
            self.tokenizer.sentence(sentence_text, start, index)
            for index, (sentence_text, start, _end) in enumerate(split_sentences(text))
        ]
        candidate_matches = self._candidate_matches(record, sentences)
        term_matches = self._term_matches(record, sentences, candidate_matches)
        candidate_outputs: List[Dict[str, Any]] = []
        internal_candidates: List[Dict[str, Any]] = []
        low_items: List[Dict[str, Any]] = []
        replacement_items: List[Dict[str, Any]] = []

        for candidate in candidate_matches:
            result = self._analyze_candidate(record, sentences, candidate, text)
            candidate_outputs.append(result["public"])
            internal_candidates.append(result["internal"])
            if result["low_confidence_item"] is not None:
                low_items.append(result["low_confidence_item"])
            if result["replacement"] is not None:
                replacement_items.append(result["replacement"])

        unregistered_items = self._unregistered_candidates(
            record,
            sentences,
            candidate_matches,
            term_matches,
        )
        for item in unregistered_items:
            if item.get("replacement") is not None:
                replacement_items.append(item["replacement"])

        normalized_text = self._normalize_text(text, replacement_items)
        replacement_items.sort(key=lambda item: int(item["start"]))
        for index, item in enumerate(replacement_items):
            item["replacement_index"] = index

        sentence_outputs = [sentence.to_dict() for sentence in sentences]
        return {
            "source": record.source,
            "record_id": record.record_id,
            "text": text,
            "text_length": len(text),
            "sentence_count": len(sentences),
            "sentences": sentence_outputs,
            "candidates": candidate_outputs,
            "craft_term_candidates": term_matches,
            "unregistered_candidates": unregistered_items,
            "normalized_text": normalized_text,
            "replacements": replacement_items,
            "_internal_candidates": internal_candidates,
            "_internal_low_confidence": low_items,
            "_internal_unregistered": unregistered_items,
        }

    def _candidate_matches(
        self, record: TextRecord, sentences: Sequence[Sentence]
    ) -> List[CandidateMatch]:
        text = record.text
        raw = self.knowledge.find_surface_matches(text)
        grouped: "OrderedDict[Tuple[int, int], Dict[str, Any]]" = OrderedDict()
        for match in raw:
            span = (int(match["start"]), int(match["end"]))
            bucket = grouped.setdefault(
                span,
                {
                    "start": span[0],
                    "end": span[1],
                    "surface": str(match["surface"]),
                    "dictionary_entries": [],
                    "catalog_entries": [],
                    "normalized": str(match["normalized"]),
                },
            )
            entry = match.get("dictionary_entry")
            if entry is not None and entry not in bucket["dictionary_entries"]:
                bucket["dictionary_entries"].append(entry)
                bucket["normalized"] = normalize_surface(entry.abbreviation)
            catalog_entry = match.get("catalog_entry")
            if catalog_entry is not None and catalog_entry not in bucket["catalog_entries"]:
                bucket["catalog_entries"].append(catalog_entry)

        occurrence_counts: Counter[str] = Counter()
        candidates: List[CandidateMatch] = []
        for span, bucket in grouped.items():
            start = int(bucket["start"])
            end = int(bucket["end"])
            sentence = self._sentence_for_span(sentences, start, end)
            if sentence is None:
                continue
            dictionary_entries: List[DictionaryEntry] = bucket["dictionary_entries"]
            catalog_entries: List[CatalogEntry] = bucket["catalog_entries"]
            surface = str(bucket["surface"])
            normalized = str(bucket["normalized"])

            senses: List[Sense] = []
            for entry in dictionary_entries:
                senses.extend(entry.senses)
            catalog_expansion = ""
            for entry in catalog_entries:
                if surface != entry.canonical_name:
                    catalog_expansion = entry.canonical_name
                    break

            normalizable = bool(dictionary_entries) or bool(catalog_expansion)
            if not normalizable:
                continue
            occurrence_index = occurrence_counts[normalized]
            occurrence_counts[normalized] += 1
            kind = "abbreviation" if dictionary_entries else "catalog_code"
            candidates.append(
                CandidateMatch(
                    record_id=record.record_id,
                    source=record.source,
                    kind=kind,
                    surface=surface,
                    normalized=normalized,
                    start=start,
                    end=end,
                    sentence_index=sentence.index,
                    sentence_start=sentence.start,
                    occurrence_index=occurrence_index,
                    dictionary_entry_ids=[entry.entry_id for entry in dictionary_entries],
                    catalog_entry_ids=[entry.entry_id for entry in catalog_entries],
                    senses=senses,
                    catalog_expansion=catalog_expansion,
                    normalizable=True,
                    metadata={"dictionary_entries": dictionary_entries, "catalog_entries": catalog_entries},
                )
            )
        return candidates

    @staticmethod
    def _sentence_for_span(
        sentences: Sequence[Sentence], start: int, end: int
    ) -> Optional[Sentence]:
        for sentence in sentences:
            if start < sentence.end and end > sentence.start:
                return sentence
        return None

    def _term_matches(
        self,
        record: TextRecord,
        sentences: Sequence[Sentence],
        candidates: Sequence[CandidateMatch],
    ) -> List[Dict[str, Any]]:
        exclude = [(candidate.start, candidate.end) for candidate in candidates]
        raw_terms = self.knowledge.find_term_matches(record.text, exclude)
        accepted: List[Dict[str, Any]] = []
        for term in raw_terms:
            start = int(term["start"])
            end = int(term["end"])
            if any(
                start < int(existing["end"]) and end > int(existing["start"])
                for existing in accepted
            ):
                continue
            sentence = self._sentence_for_span(sentences, start, end)
            if sentence is None:
                continue
            snippet, window_start, window_end = char_window(record.text, start, end, 24)
            accepted.append(
                {
                    "record_id": record.record_id,
                    "source": record.source,
                    "kind": "craft_term",
                    "term": term["term"],
                    "configured_term": term["configured_term"],
                    "start": start,
                    "end": end,
                    "end_exclusive": end,
                    "char_start": start,
                    "char_end": end,
                    "absolute_start": start,
                    "absolute_end": end,
                    "sentence_char_start": start - sentence.start,
                    "sentence_char_end": end - sentence.start,
                    "sentence_index": sentence.index,
                    "sentence_start": sentence.start,
                    "sentence_end": sentence.end,
                    "dictionary_entry_ids": term["dictionary_entry_ids"],
                    "catalog_entry_ids": term["catalog_entry_ids"],
                    "context_snippet": snippet,
                    "context_window_start": window_start,
                    "context_window_end": window_end,
                }
            )
        return accepted

    def _expansions_for(self, candidate: CandidateMatch, context_entries: Sequence[CatalogEntry]) -> List[ExpansionScore]:
        scores: List[ExpansionScore] = []
        for index, sense in enumerate(candidate.senses):
            scores.append(
                ExpansionScore(
                    expansion_id=f"{candidate.normalized}:dict:{index}",
                    text=sense.expansion,
                    domain=sense.domain,
                    origin="dictionary",
                    entry_id=sense.entry_id,
                    prior_score=sense.prior,
                    reference=sense.reference,
                    metadata={"sense": sense.to_dict()},
                )
            )
        if candidate.catalog_expansion:
            existing = {
                normalize_surface(score.text) for score in scores
            }
            if normalize_surface(candidate.catalog_expansion) not in existing:
                catalog_entry = next(
                    (
                        entry
                        for entry in candidate.metadata.get("catalog_entries", [])
                        if entry.canonical_name == candidate.catalog_expansion
                    ),
                    None,
                )
                scores.append(
                    ExpansionScore(
                        expansion_id=f"{candidate.normalized}:catalog:0",
                        text=candidate.catalog_expansion,
                        domain="色片目录",
                        origin="catalog",
                        entry_id=catalog_entry.entry_id if catalog_entry else "",
                        prior_score=0.8,
                        reference="釉色与色片编号目录",
                    )
                )
        return _dedupe_scores(scores)

    def _analyze_candidate(
        self,
        record: TextRecord,
        sentences: Sequence[Sentence],
        candidate: CandidateMatch,
        text: str,
    ) -> Dict[str, Any]:
        sentence = sentences[candidate.sentence_index]
        context_entries = self.knowledge.context_entries(
            record.record_id,
            text,
            max(0, candidate.start - self.context_window * 6),
            min(len(text), candidate.end + self.context_window * 6),
        )
        expansions = self._expansions_for(candidate, context_entries)
        context_snippet, snippet_start, snippet_end = char_window(
            text, candidate.start, candidate.end, 34
        )
        context_signature = self._context_signature(sentence, candidate)
        domain_counts, domain_evidence = self._domain_counts(
            sentence, candidate, context_entries
        )

        if expansions:
            for expansion in expansions:
                self._score_expansion(
                    expansion,
                    candidate,
                    sentence,
                    text,
                    context_entries,
                    domain_counts,
                )
            expansions.sort(key=_score_sort_key, reverse=True)

        top = expansions[0] if expansions else None
        second = expansions[1] if len(expansions) > 1 else None
        margin = self._margin(top, second)
        low_reasons: List[str] = []
        evidence_conflict = False

        if top is not None:
            evidence_conflict = self._detect_conflict(
                top, second, domain_counts, domain_evidence, candidate
            )
            if margin < self.min_margin:
                low_reasons.append("score_margin_below_threshold")
            if not top.cue_hits and top.domain_score <= 0:
                low_reasons.append("insufficient_context_evidence")
            if evidence_conflict:
                low_reasons.append("context_dictionary_conflict")
        else:
            low_reasons.append("no_registered_expansion")

        selected = top
        confirmed = self.store.get_confirmation(
            record.record_id,
            record.source,
            candidate.normalized,
            candidate.occurrence_index,
            context_signature,
        )
        reused = confirmed is not None
        if confirmed is not None:
            expansion_text = str(confirmed["expansion"])
            selected = next(
                (
                    expansion
                    for expansion in expansions
                    if normalize_compare(expansion.text)
                    == normalize_compare(expansion_text)
                ),
                None,
            )
            if selected is None:
                selected = ExpansionScore(
                    expansion_id=f"{candidate.normalized}:confirmed",
                    text=expansion_text,
                    domain=str(confirmed.get("domain") or ""),
                    origin="confirmed_database",
                    entry_id="",
                    prior_score=0,
                    reference="SQLite 已确认展开式",
                )
                expansions.append(selected)
                selected.total_score = float(confirmed.get("score") or 0.0)
            expansions.sort(key=_score_sort_key, reverse=True)
            margin = float(confirmed.get("margin", margin) or margin)
            low_reasons = []
            evidence_conflict = False

        evidence = self._build_evidence(
            record,
            candidate,
            sentence,
            context_snippet,
            snippet_start,
            snippet_end,
            selected,
            context_entries,
            domain_counts,
            domain_evidence,
            reused,
            confirmed,
        )
        if selected is None:
            evidence["support_status"] = "insufficient"
        elif not selected.cue_hits and not context_entries and not reused:
            evidence["support_status"] = "insufficient"

        confidence = "high" if selected is not None and not low_reasons else "low"
        if selected is None:
            confidence = "unknown"
        final_expansion = selected.text if confidence == "high" and selected is not None else None

        replacement: Optional[Dict[str, Any]] = None
        if final_expansion is not None and candidate.normalizable:
            replacement = {
                "record_id": record.record_id,
                "source": record.source,
                "candidate_id": self._candidate_id(candidate),
                "start": candidate.start,
                "end": candidate.end,
                "end_exclusive": candidate.end,
                "char_start": candidate.start,
                "char_end": candidate.end,
                "absolute_start": candidate.start,
                "absolute_end": candidate.end,
                "sentence_char_start": candidate.start - sentence.start,
                "sentence_char_end": candidate.end - sentence.start,
                "sentence_index": candidate.sentence_index,
                "original_surface": candidate.surface,
                "original_abbreviation": candidate.surface,
                "normalized_abbreviation": candidate.normalized,
                "replacement": final_expansion,
            }
            if not reused and self.auto_confirm and selected is not None and confidence == "high":
                self.store.save_confirmation(
                    record.record_id,
                    record.source,
                    candidate.normalized,
                    candidate.surface,
                    candidate.occurrence_index,
                    context_signature,
                    selected.text,
                    normalize_compare(selected.text),
                    selected.domain,
                    selected.total_score,
                    margin,
                    evidence,
                    origin="automatic_high_confidence",
                    overwrite=False,
                )
            self.store.delete_low_confidence(
                record.record_id,
                record.source,
                candidate.normalized,
                candidate.occurrence_index,
            )

        low_item = None
        if confidence == "low":
            self.store.upsert_low_confidence(
                record.record_id,
                record.source,
                candidate.normalized,
                candidate.surface,
                candidate.occurrence_index,
                context_signature,
                context_snippet,
                selected.text if selected is not None else "",
                selected.total_score if selected is not None else 0.0,
                margin,
                low_reasons,
                [expansion.to_dict() for expansion in expansions],
                evidence,
            )
            low_item = {
                "record_id": record.record_id,
                "source": record.source,
                "candidate_id": self._candidate_id(candidate),
                "abbreviation": candidate.normalized,
                "surface_form": candidate.surface,
                "occurrence_index": candidate.occurrence_index,
                "context_snippet": context_snippet,
                "selected_expansion": selected.text if selected is not None else None,
                "selected_score": round(selected.total_score, 6) if selected is not None else 0.0,
                "score_gap": round(margin, 6),
                "margin": round(margin, 6),
                "reasons": low_reasons,
                "alternatives": [
                    {
                        "text": expansion.text,
                        "score": round(expansion.total_score, 6),
                        "domain": expansion.domain,
                    }
                    for expansion in expansions
                ],
                "context_dictionary_conflict": evidence_conflict,
                "evidence": evidence,
            }
        elif confidence == "high":
            self.store.delete_low_confidence(
                record.record_id,
                record.source,
                candidate.normalized,
                candidate.occurrence_index,
            )

        public = {
            "candidate_id": self._candidate_id(candidate),
            "record_id": record.record_id,
            "source": record.source,
            "kind": candidate.kind,
            "surface_form": candidate.surface,
            "normalized_abbreviation": candidate.normalized,
            "start": candidate.start,
            "end": candidate.end,
            "end_exclusive": candidate.end,
            "char_start": candidate.start,
            "char_end": candidate.end,
            "absolute_start": candidate.start,
            "absolute_end": candidate.end,
            "sentence_char_start": candidate.start - sentence.start,
            "sentence_char_end": candidate.end - sentence.start,
            "sentence_index": candidate.sentence_index,
            "sentence_start": candidate.sentence_start,
            "sentence_end": sentence.end,
            "occurrence_index": candidate.occurrence_index,
            "dictionary_entry_ids": list(candidate.dictionary_entry_ids),
            "catalog_entry_ids": list(candidate.catalog_entry_ids),
            "expansion_candidates": [expansion.to_dict() for expansion in expansions],
            "selected_expansion": selected.text if selected is not None else None,
            "selected_expansion_id": selected.expansion_id if selected is not None else None,
            "selected_score": round(selected.total_score, 6) if selected is not None else 0.0,
            "score_gap": round(margin, 6),
            "final_expansion": final_expansion,
            "confidence": confidence,
            "low_confidence_reasons": low_reasons,
            "confirmed_reused": reused,
            "confirmation_origin": confirmed.get("confirmation_origin") if confirmed else (
                "automatic_high_confidence"
                if final_expansion and not reused and self.auto_confirm
                else None
            ),
            "evidence": evidence,
            "replacement": replacement,
        }
        internal = {
            "public": public,
            "candidate": candidate,
            "expansions": expansions,
            "sentence": sentence,
            "selected": selected,
            "margin": margin,
            "low": confidence == "low",
        }
        return {
            "public": public,
            "internal": internal,
            "low_confidence_item": low_item,
            "replacement": replacement,
        }

    @staticmethod
    def _candidate_id(candidate: CandidateMatch) -> str:
        return (
            f"{candidate.record_id}:{candidate.source}:"
            f"{candidate.normalized}:{candidate.occurrence_index}"
        )

    @staticmethod
    def _context_signature(sentence: Sentence, candidate: CandidateMatch) -> str:
        relative_start = max(0, candidate.start - sentence.start)
        relative_end = max(relative_start, candidate.end - sentence.start)
        masked = sentence.text[:relative_start] + "⟦ABBR⟧" + sentence.text[relative_end:]
        return hashlib.sha256(normalize_compare(masked).encode("utf-8")).hexdigest()

    @staticmethod
    def _margin(top: Optional[ExpansionScore], second: Optional[ExpansionScore]) -> float:
        if top is None:
            return 0.0
        if second is None:
            return top.total_score
        return top.total_score - second.total_score

    def _score_expansion(
        self,
        expansion: ExpansionScore,
        candidate: CandidateMatch,
        sentence: Sentence,
        text: str,
        context_entries: Sequence[CatalogEntry],
        domain_counts: Dict[str, int],
    ) -> None:
        sense: Optional[Sense] = None
        sense_data = expansion.metadata.get("sense")
        if isinstance(sense_data, dict):
            sense = next(
                (
                    item
                    for item in candidate.senses
                    if item.expansion == expansion.text and item.entry_id == expansion.entry_id
                ),
                None,
            )
        cue_terms = list(sense.context_terms if sense else [])
        cue_terms.extend(sense.section_terms if sense else [])
        if not cue_terms and expansion.origin == "catalog":
            cue_terms = ["釉色", "色片", "目录", "编号"]

        window_start_token, window_end_token = self._candidate_token_window(
            sentence, candidate, self.context_window
        )
        window_start = (
            sentence.tokens[window_start_token].abs_start
            if sentence.tokens
            else sentence.start
        )
        window_end = (
            sentence.tokens[window_end_token].abs_end
            if sentence.tokens
            else sentence.end
        )
        window_text = text[window_start:window_end]
        candidate_token_indices = self._candidate_token_indices(sentence, candidate)

        unique_terms: List[str] = []
        for term in cue_terms:
            if not term or normalize_surface(term) == candidate.normalized:
                continue
            if term not in unique_terms:
                unique_terms.append(term)
        for term in unique_terms:
            hits = search_variants(window_text, term)
            if not hits:
                continue
            best_hit = min(
                hits,
                key=lambda hit: (
                    self._char_gap_to_candidate(
                        window_start + hit[0],
                        window_start + hit[1],
                        candidate.start,
                        candidate.end,
                    ),
                    hit[0],
                ),
            )
            abs_start = window_start + best_hit[0]
            abs_end = window_start + best_hit[1]
            token_distance = self._token_distance(
                sentence,
                abs_start,
                abs_end,
                candidate_token_indices,
            )
            relation = self._adjacency_relation(
                text,
                abs_start,
                abs_end,
                candidate.start,
                candidate.end,
                token_distance,
            )
            cue = CueHit(
                term=term,
                start=abs_start,
                end=abs_end,
                test="context_window_cooccurrence",
                relation=relation,
                distance_tokens=token_distance,
            )
            expansion.cue_hits.append(cue)
            expansion.context_score += 1.15
            if relation in ("direct_adjacency", "preceding_modifier", "following_government"):
                expansion.adjacency_score += 1.0
            elif relation == "same_clause_nearby":
                expansion.adjacency_score += 0.45
            else:
                expansion.adjacency_score += 0.15

        expansion_terms = [
            term
            for term in self.knowledge.terms
            if term in expansion.text and term and term != candidate.surface
        ]
        for term in expansion_terms:
            if search_variants(window_text, term):
                expansion.matched_expansion_terms.append(term)
        if normalize_compare(expansion.text) in normalize_compare(window_text):
            expansion.context_score += 0.25

        key = domain_key(expansion.domain)
        domain_count = domain_counts.get(key, 0) if key else 0
        expansion.domain_score += min(domain_count, 4) * 0.7
        dominant_key, dominant_count = max(
            ((domain, count) for domain, count in domain_counts.items() if count),
            default=("", 0),
            key=lambda item: item[1],
        )
        own_count = domain_counts.get(key, 0) if key else 0
        if (
            key != "catalog"
            and dominant_key
            and key
            and key != dominant_key
            and dominant_count - own_count >= 2
        ):
            expansion.conflict_penalty -= min(1.2, (dominant_count - own_count) * 0.35)

        catalog_support = 0.0
        for catalog_entry in context_entries:
            if catalog_entry.entry_id in expansion.metadata.get("catalog_ids", []):
                catalog_support += 0.35
        if sense and sense.catalog_ids:
            for catalog_id in sense.catalog_ids:
                if catalog_id in self.knowledge.catalog_by_id:
                    catalog_support += 0.45
        for catalog_entry in candidate.metadata.get("catalog_entries", []):
            if normalize_compare(catalog_entry.canonical_name) == normalize_compare(expansion.text):
                catalog_support += 0.6
        expansion.catalog_score = catalog_support
        expansion.total_score = (
            expansion.prior_score
            + expansion.context_score
            + expansion.adjacency_score
            + expansion.domain_score
            + expansion.catalog_score
            + expansion.conflict_penalty
        )

    @staticmethod
    def _candidate_token_indices(
        sentence: Sentence, candidate: CandidateMatch
    ) -> List[int]:
        return [
            token.index
            for token in sentence.tokens
            if token.abs_start < candidate.end and token.abs_end > candidate.start
        ]

    @staticmethod
    def _candidate_token_window(
        sentence: Sentence, candidate: CandidateMatch, context_window: int = 12
    ) -> Tuple[int, int]:
        indices = Workbench._candidate_token_indices(sentence, candidate)
        if not indices:
            return 0, len(sentence.tokens) - 1
        left = max(0, min(indices) - context_window)
        right = min(len(sentence.tokens) - 1, max(indices) + context_window)
        return left, max(left, right)

    @staticmethod
    def _token_distance(
        sentence: Sentence,
        cue_start: int,
        cue_end: int,
        candidate_indices: Sequence[int],
    ) -> int:
        if not candidate_indices:
            return 999
        cue_indices = [
            token.index
            for token in sentence.tokens
            if token.abs_start < cue_end and token.abs_end > cue_start
        ]
        if not cue_indices:
            return 999
        cue_left = min(cue_indices)
        cue_right = max(cue_indices)
        candidate_left = min(candidate_indices)
        candidate_right = max(candidate_indices)
        if cue_right < candidate_left:
            return candidate_left - cue_right - 1
        if cue_left > candidate_right:
            return cue_left - candidate_right - 1
        return 0

    @staticmethod
    def _char_gap_to_candidate(
        cue_start: int, cue_end: int, cand_start: int, cand_end: int
    ) -> int:
        if cue_end <= cand_start:
            return cand_start - cue_end
        if cue_start >= cand_end:
            return cue_start - cand_end
        return 0

    @staticmethod
    def _adjacency_relation(
        text: str,
        cue_start: int,
        cue_end: int,
        cand_start: int,
        cand_end: int,
        token_distance: int,
    ) -> str:
        if cue_end <= cand_start:
            gap_text = text[cue_end:cand_start]
            if not gap_text or gap_text in ("的", "为", "是"):
                return "preceding_modifier"
        if cue_start >= cand_end:
            gap_text = text[cand_end:cue_start]
            if not gap_text:
                return "direct_adjacency"
            if gap_text in ("的", "为", "是"):
                return "following_government"
        if token_distance <= 3:
            return "same_clause_nearby"
        return "window_cooccurrence"

    def _domain_counts(
        self,
        sentence: Sentence,
        candidate: CandidateMatch,
        catalog_entries: Sequence[CatalogEntry],
    ) -> Tuple[Dict[str, int], List[Dict[str, Any]]]:
        relative_start = max(0, candidate.start - sentence.start)
        relative_end = max(relative_start, candidate.end - sentence.start)
        left = max(0, relative_start - self.context_window * 3)
        right = min(len(sentence.text), relative_end + self.context_window * 3)
        snippet = sentence.text[left:right]
        counts: Dict[str, int] = {}
        evidence: List[Dict[str, Any]] = []
        for domain, terms in self._domain_terms.items():
            matched: List[str] = []
            for term in terms:
                if not term or normalize_surface(term) == candidate.normalized:
                    continue
                if search_variants(snippet, term):
                    matched.append(term)
            if matched:
                counts[domain] = len(set(matched))
                evidence.append({"domain": domain, "matched_terms": sorted(set(matched), key=len, reverse=True)})
        for catalog_entry in catalog_entries:
            for term in (catalog_entry.canonical_name, *catalog_entry.terms):
                if term and search_variants(snippet, term):
                    counts["glaze"] = counts.get("glaze", 0) + 1
                    evidence.append(
                        {
                            "domain": "glaze",
                            "matched_terms": [term],
                            "catalog_entry_id": catalog_entry.entry_id,
                        }
                    )
                    break
        return counts, evidence

    @staticmethod
    def _detect_conflict(
        top: ExpansionScore,
        second: Optional[ExpansionScore],
        domain_counts: Dict[str, int],
        domain_evidence: Sequence[Dict[str, Any]],
        candidate: CandidateMatch,
    ) -> bool:
        top_key = domain_key(top.domain)
        if top_key == "catalog":
            return False
        dominant_key, dominant_count = max(
            ((domain, count) for domain, count in domain_counts.items() if count),
            default=("", 0),
            key=lambda item: item[1],
        )
        own_count = domain_counts.get(top_key, 0) if top_key else 0
        if dominant_key and top_key and dominant_key != top_key and dominant_count >= 2 and own_count <= 1:
            return True
        if second is not None and len(second.cue_hits) >= 2 and len(top.cue_hits) <= 1:
            return True
        return False

    def _build_evidence(
        self,
        record: TextRecord,
        candidate: CandidateMatch,
        sentence: Sentence,
        snippet: str,
        snippet_start: int,
        snippet_end: int,
        selected: Optional[ExpansionScore],
        context_entries: Sequence[CatalogEntry],
        domain_counts: Dict[str, int],
        domain_evidence: Sequence[Dict[str, Any]],
        reused: bool,
        confirmed: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        dictionary_entries = list(candidate.metadata.get("dictionary_entries", []))
        dictionary_payload = [
            {
                "entry_id": entry.entry_id,
                "abbreviation": entry.abbreviation,
                "aliases": list(entry.aliases),
                "note": entry.note,
                "senses": [sense.to_dict() for sense in entry.senses],
                "reference": entry.metadata.get("reference", "缩略语词典"),
            }
            for entry in dictionary_entries
        ]
        catalog_payload = [entry.to_dict() for entry in context_entries]
        for entry in candidate.metadata.get("catalog_entries", []):
            if entry.to_dict() not in catalog_payload:
                catalog_payload.append(entry.to_dict())
        support_status = "supported" if (
            (selected is not None and selected.cue_hits)
            or catalog_payload
            or reused
        ) else "insufficient"
        return {
            "context_snippet": {
                "text": snippet,
                "start": snippet_start,
                "end": snippet_end,
                "end_exclusive": snippet_end,
                "sentence_index": sentence.index,
                "sentence_text": sentence.text,
            },
            "dictionary_entries": dictionary_payload,
            "catalog_entries": catalog_payload,
            "selected_dictionary_sense": selected.metadata.get("sense") if selected else None,
            "cue_hits": [
                {
                    "term": hit.term,
                    "start": hit.start,
                    "end": hit.end,
                    "relation": hit.relation,
                    "distance_tokens": hit.distance_tokens,
                }
                for hit in (selected.cue_hits if selected else [])
            ],
            "detected_domains": [
                {"domain": domain, "count": count}
                for domain, count in sorted(
                    domain_counts.items(), key=lambda item: item[1], reverse=True
                )
            ],
            "domain_evidence": list(domain_evidence),
            "support_status": support_status,
            "confirmation_reused_from": (
                {
                    "origin": confirmed.get("confirmation_origin"),
                    "expansion": confirmed.get("expansion"),
                    "updated_at": confirmed.get("updated_at"),
                }
                if confirmed
                else None
            ),
        }

    def _unregistered_candidates(
        self,
        record: TextRecord,
        sentences: Sequence[Sentence],
        candidates: Sequence[CandidateMatch],
        terms: Sequence[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        text = record.text
        occupied = [(candidate.start, candidate.end) for candidate in candidates]
        occupied.extend((int(term["start"]), int(term["end"])) for term in terms)
        known_span_ranges = occupied
        candidates_found: List[Tuple[int, int, str]] = []
        for match in _OOV_ASCII_RE.finditer(text):
            surface = match.group(0)
            looks_like = (
                any(char.isupper() for char in surface)
                or any(char.isdigit() for char in surface)
                or any(char in "-_/" for char in surface)
            )
            if not looks_like or len(surface) < 2:
                continue
            if any(match.start() < end and match.end() > start for start, end in known_span_ranges):
                continue
            candidates_found.append((match.start(), match.end(), surface))
        for match in _OOV_NOTATION_RE.finditer(text):
            start = match.start(1)
            end = match.end(1)
            surface = match.group(1)
            if any(start < known_end and end > known_start for known_start, known_end in known_span_ranges):
                continue
            if any(start < existing_end and end > existing_start for existing_start, existing_end, _ in candidates_found):
                continue
            candidates_found.append((start, end, surface))

        candidates_found.sort()
        occurrence_counts: Counter[str] = Counter()
        result: List[Dict[str, Any]] = []
        for start, end, surface in candidates_found:
            sentence = self._sentence_for_span(sentences, start, end)
            if sentence is None:
                continue
            normalized = normalize_surface(surface)
            occurrence_index = occurrence_counts[normalized]
            occurrence_counts[normalized] += 1
            snippet, snippet_start, snippet_end = char_window(text, start, end, 34)
            signature = hashlib.sha256(
                normalize_compare(
                    sentence.text[: start - sentence.start]
                    + "⟦ABBR⟧"
                    + sentence.text[end - sentence.start :]
                ).encode("utf-8")
            ).hexdigest()
            item = {
                "candidate_id": (
                    f"{record.record_id}:{record.source}:{normalized}:{occurrence_index}"
                ),
                "record_id": record.record_id,
                "source": record.source,
                "kind": "unregistered_abbreviation",
                "surface_form": surface,
                "normalized_abbreviation": normalized,
                "start": start,
                "end": end,
                "end_exclusive": end,
                "char_start": start,
                "char_end": end,
                "absolute_start": start,
                "absolute_end": end,
                "sentence_char_start": start - sentence.start,
                "sentence_char_end": end - sentence.start,
                "sentence_index": sentence.index,
                "sentence_start": sentence.start,
                "sentence_end": sentence.end,
                "occurrence_index": occurrence_index,
                "context_snippet": snippet,
                "context_snippet_start": snippet_start,
                "context_snippet_end": snippet_end,
                "reason": "not_found_in_dictionary_or_catalog",
                "registered_dictionary_entry_ids": [],
                "registered_catalog_entry_ids": [],
            }
            confirmed = self.store.get_confirmation(
                record.record_id,
                record.source,
                normalized,
                occurrence_index,
                signature,
            )
            if confirmed is not None:
                item["confidence"] = "high"
                item["confirmed_reused"] = True
                item["confirmed_expansion"] = confirmed["expansion"]
                item["confirmation_origin"] = confirmed.get("confirmation_origin")
                item["final_expansion"] = confirmed["expansion"]
                item["replacement"] = {
                    "record_id": record.record_id,
                    "source": record.source,
                    "candidate_id": item["candidate_id"],
                    "start": start,
                    "end": end,
                    "end_exclusive": end,
                    "char_start": start,
                    "char_end": end,
                    "absolute_start": start,
                    "absolute_end": end,
                    "sentence_char_start": start - sentence.start,
                    "sentence_char_end": end - sentence.start,
                    "sentence_index": sentence.index,
                    "original_surface": surface,
                    "original_abbreviation": surface,
                    "normalized_abbreviation": normalized,
                    "replacement": confirmed["expansion"],
                }
                self.store.delete_low_confidence(
                    record.record_id,
                    record.source,
                    normalized,
                    occurrence_index,
                )
            else:
                item["confidence"] = "low"
                item["confirmed_reused"] = False
                item["final_expansion"] = None
                item["replacement"] = None
                self.store.upsert_low_confidence(
                    record.record_id,
                    record.source,
                    normalized,
                    surface,
                    occurrence_index,
                    signature,
                    snippet,
                    "",
                    0.0,
                    0.0,
                    ["unregistered_candidate"],
                    [],
                    {
                        "context_snippet": item["context_snippet"],
                        "dictionary_entries": [],
                        "catalog_entries": [],
                        "support_status": "insufficient",
                    },
                )
            result.append(item)
        return result

    @staticmethod
    def _normalize_text(text: str, replacements: Sequence[Dict[str, Any]]) -> str:
        pieces: List[str] = []
        cursor = 0
        for replacement in sorted(replacements, key=lambda item: int(item["start"])):
            start = int(replacement["start"])
            end = int(replacement["end"])
            if start < cursor or end < start or end > len(text):
                continue
            pieces.append(text[cursor:start])
            pieces.append(str(replacement["replacement"]))
            cursor = end
        pieces.append(text[cursor:])
        return "".join(pieces)

    def _check_annotations(
        self,
        annotations: Sequence[Annotation],
        source_results: Sequence[Dict[str, Any]],
    ) -> Dict[str, Any]:
        items: List[Dict[str, Any]] = []
        mismatches: List[Dict[str, Any]] = []
        consistent = 0
        compared = 0
        missing = 0

        for annotation in annotations:
            matched = self._match_annotation(annotation, source_results)
            if matched is None:
                missing += 1
                item = {
                    "annotation_id": annotation.annotation_id,
                    "record_id": annotation.record_id,
                    "abbreviation": annotation.abbreviation,
                    "correct_expansion": annotation.correct_expansion,
                    "selected_expansion": None,
                    "is_match": False,
                    "status": "occurrence_not_found",
                    "context": annotation.context,
                    "score": None,
                    "score_gap": None,
                    "evidence": None,
                }
                items.append(item)
                mismatches.append(item)
                continue

            compared += 1
            candidate = matched["candidate"]
            sentence = matched["sentence"]
            selected = candidate.get("selected_expansion")
            is_match = selected is not None and normalize_compare(selected) == normalize_compare(
                annotation.correct_expansion
            )
            if is_match:
                consistent += 1
            item = {
                "annotation_id": annotation.annotation_id,
                "record_id": annotation.record_id,
                "source": matched["source_result"]["source"],
                "abbreviation": annotation.abbreviation,
                "surface_form": candidate.get("surface_form"),
                "occurrence_index": candidate.get("occurrence_index"),
                "correct_expansion": annotation.correct_expansion,
                "selected_expansion": selected,
                "final_expansion": candidate.get("final_expansion"),
                "is_match": is_match,
                "status": "consistent" if is_match else "inconsistent",
                "context": candidate["evidence"]["context_snippet"]["text"],
                "sentence": sentence.text,
                "score": candidate.get("selected_score"),
                "score_gap": candidate.get("score_gap"),
                "confidence": candidate.get("confidence"),
                "expansion_candidates": candidate.get("expansion_candidates", []),
                "evidence": candidate.get("evidence"),
            }
            items.append(item)
            if not is_match:
                mismatches.append(item)

        return {
            "total_annotations": len(annotations),
            "compared_count": compared,
            "consistent_count": consistent,
            "inconsistent_count": len(mismatches) - missing,
            "missing_count": missing,
            "consistent": compared == consistent and missing == 0,
            "items": items,
            "mismatches": mismatches,
        }

    def _match_annotation(
        self,
        annotation: Annotation,
        source_results: Sequence[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        expected_source = _source_key(annotation.source)
        abbreviation_norm = normalize_surface(annotation.abbreviation)
        choices: List[Dict[str, Any]] = []
        for source_result in source_results:
            if source_result["record_id"] != annotation.record_id:
                continue
            if expected_source is not None and source_result["source"] != expected_source:
                continue
            for candidate in source_result["_internal_candidates"]:
                public = candidate["public"]
                candidate_norm = public["normalized_abbreviation"]
                surface_norm = normalize_surface(public["surface_form"])
                if candidate_norm != abbreviation_norm and surface_norm != abbreviation_norm:
                    continue
                choices.append(
                    {
                        "candidate": public,
                        "internal": candidate,
                        "source_result": source_result,
                        "sentence": candidate["sentence"],
                    }
                )
        if not choices:
            return None

        if annotation.start is not None:
            exact = [
                choice
                for choice in choices
                if int(choice["candidate"]["start"]) <= annotation.start < int(choice["candidate"]["end"])
            ]
            if exact:
                choices = exact
        if annotation.occurrence_index is not None:
            exact_occ = [
                choice
                for choice in choices
                if int(choice["candidate"]["occurrence_index"]) == annotation.occurrence_index
            ]
            if exact_occ:
                choices = exact_occ
        if annotation.context:
            annotation_context = normalize_compare(annotation.context)
            def context_similarity(choice: Dict[str, Any]) -> float:
                snippet = normalize_compare(
                    choice["candidate"]["evidence"]["context_snippet"]["text"]
                    .replace("…", "")
                )
                sentence = normalize_compare(choice["sentence"].text)
                if annotation_context and (
                    annotation_context in snippet
                    or annotation_context in sentence
                    or snippet in annotation_context
                ):
                    return 2.0
                return SequenceMatcher(None, annotation_context, snippet).ratio()
            choices.sort(key=context_similarity, reverse=True)
        return choices[0]


def make_report(bundle: AnalysisBundle, options: Dict[str, Any], db_path: str) -> Dict[str, Any]:
    return {
        "schema_version": "1.0",
        "tool": "stained-glass-abbreviation-workbench",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "options": options,
        "database": db_path,
        "summary": bundle.summary,
        "records": bundle.records,
        "low_confidence": bundle.low_confidence,
        "unregistered_candidates": bundle.unregistered,
        "annotation_check": bundle.annotation_check,
    }
