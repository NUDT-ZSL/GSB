"""Hybrid keyword, phrase, and vector recall over paragraph fragments."""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Iterable

from .text_utils import (
    TermStatistics,
    cosine_dense,
    cosine_sparse,
    compact_text,
    content_terms,
    phrase_ngrams,
    tokenize,
    vectorize_hashed,
)


class RetrievalIndex:
    """In-memory hybrid index built from the input fragment JSON."""

    def __init__(
        self,
        fragments: list[dict],
        inverted_index: dict[str, list[str]],
        vector_space: dict[str, list[str]] | None,
        lexicon: set[str],
    ) -> None:
        self.fragments = fragments
        self.fragment_by_id = {
            fragment["fragment_id"]: fragment for fragment in fragments
        }
        self.lexicon = lexicon
        self.vector_space = vector_space or {}
        self.vector_dimensions = list(self.vector_space.keys())
        self.inverted_index = self._prepare_inverted_index(inverted_index)
        token_lists = [
            tokenize(
                " ".join(
                    [
                        fragment.get("title", ""),
                        fragment.get("text", ""),
                        " ".join(fragment.get("keywords", []) or []),
                    ]
                ),
                self.lexicon,
            )
            for fragment in fragments
        ]
        self.statistics = TermStatistics(token_lists)
        self.fragment_tokens = {
            fragment["fragment_id"]: set(tokens)
            for fragment, tokens in zip(fragments, token_lists)
        }

    def _prepare_inverted_index(
        self, inverted_index: dict[str, list[str]]
    ) -> dict[str, list[str]]:
        prepared: dict[str, list[str]] = {}
        if inverted_index:
            for term, fragment_ids in inverted_index.items():
                normalized_term = str(term).strip()
                if not normalized_term:
                    continue
                if isinstance(fragment_ids, str):
                    fragment_ids = [fragment_ids]
                prepared[normalized_term] = [
                    str(fragment_id)
                    for fragment_id in fragment_ids
                    if str(fragment_id) in self.fragment_by_id
                ]
        if any(prepared.values()):
            return prepared

        generated: dict[str, set[str]] = defaultdict(set)
        for fragment in self.fragments:
            for token in self.fragment_tokens.get(fragment["fragment_id"], set()):
                generated[token].add(fragment["fragment_id"])
        return {
            term: sorted(fragment_ids)
            for term, fragment_ids in sorted(generated.items())
        }

    def _query_terms(self, text: str) -> list[str]:
        return list(dict.fromkeys(tokenize(text, self.lexicon)))

    def _dense_query_vector(self, text: str) -> list[float]:
        if self.vector_dimensions:
            compact = compact_text(text)
            vector: list[float] = []
            for dimension in self.vector_dimensions:
                aliases = self.vector_space.get(dimension, [])
                if isinstance(aliases, str):
                    aliases = [aliases]
                aliases = [str(alias) for alias in aliases if str(alias).strip()]
                if not aliases:
                    aliases = [dimension]
                count = sum(compact.count(alias) for alias in aliases)
                vector.append(1.0 + math.log(count) if count else 0.0)
            norm = math.sqrt(sum(value * value for value in vector))
            return [value / norm for value in vector] if norm else vector
        dimensions = len(self.fragments[0].get("vector", [])) if self.fragments else 0
        if dimensions:
            return vectorize_hashed(self._query_terms(text), dimensions)
        return []

    def _sparse_query_vector(self, text: str) -> dict[str, float]:
        counts = Counter(self._query_terms(text))
        return {
            term: float(count)
            for term, count in sorted(counts.items())
        }

    def _vector_score(self, text: str, fragment: dict) -> float:
        vector = fragment.get("vector", fragment.get("embedding", []))
        if isinstance(vector, dict):
            return cosine_sparse(self._sparse_query_vector(text), vector)
        if isinstance(vector, list) and vector:
            dense_query = self._dense_query_vector(text)
            if not dense_query:
                return 0.0
            try:
                return cosine_dense(
                    dense_query, [float(value) for value in vector]
                )
            except (TypeError, ValueError):
                return 0.0
        return 0.0

    def recall_candidate(self, candidate: dict, top_k: int = 5) -> dict[str, dict]:
        """Recall fragments for one rewrite through all three paths."""

        text = candidate["text"]
        terms = self._query_terms(text)
        eligible_terms = [term for term in terms if term in self.inverted_index]
        hits: dict[str, dict] = {}

        def ensure_hit(fragment_id: str) -> dict:
            if fragment_id not in hits:
                hits[fragment_id] = {
                    "paths": set(),
                    "scores": {},
                    "matched_terms": [],
                    "phrase_hits": [],
                }
            return hits[fragment_id]

        # Boolean keyword recall: the rewritten query must cover a meaningful
        # proportion of its indexed terms for a fragment to enter the pool.
        if eligible_terms:
            matched_counts: Counter = Counter()
            matched_terms_by_fragment: dict[str, list[str]] = defaultdict(list)
            for term in eligible_terms:
                for fragment_id in self.inverted_index.get(term, []):
                    matched_counts[fragment_id] += 1
                    matched_terms_by_fragment[fragment_id].append(term)
            required = max(1, math.ceil(len(eligible_terms) * 0.45))
            for fragment_id, count in sorted(matched_counts.items()):
                if count < required:
                    continue
                hit = ensure_hit(fragment_id)
                hit["paths"].add("keyword_boolean")
                hit["scores"]["keyword_boolean"] = round(
                    count / len(eligible_terms), 4
                )
                hit["matched_terms"] = sorted(
                    set(matched_terms_by_fragment[fragment_id])
                )

        # Phrase recall: matching a character n-gram is evidence of an exact
        # local phrase rather than merely independent keyword overlap.
        grams = phrase_ngrams(text)
        if grams:
            normalized_fragments = {
                fragment_id: compact_text(fragment.get("text", ""))
                for fragment_id, fragment in self.fragment_by_id.items()
            }
            for fragment_id, fragment_text in normalized_fragments.items():
                found = [gram for gram in grams if gram in fragment_text]
                if not found:
                    continue
                hit = ensure_hit(fragment_id)
                hit["paths"].add("keyword_phrase")
                hit["scores"]["keyword_phrase"] = round(
                    min(1.0, len(found) / max(3, math.ceil(len(grams) * 0.2))),
                    4,
                )
                hit["phrase_hits"] = sorted(found, key=lambda item: (-len(item), item))[
                    :8
                ]

        # Vector nearest-neighbour recall is isolated from keyword scoring so
        # semantically close fragments can still enter an otherwise sparse pool.
        vector_scores: list[tuple[float, str]] = []
        for fragment in self.fragments:
            score = self._vector_score(text, fragment)
            if score > 0.0:
                vector_scores.append((round(score, 6), fragment["fragment_id"]))
        vector_scores.sort(key=lambda item: (-item[0], item[1]))
        for score, fragment_id in vector_scores[:top_k]:
            hit = ensure_hit(fragment_id)
            hit["paths"].add("vector_nn")
            hit["scores"]["vector_nn"] = round(score, 4)

        for hit in hits.values():
            hit["paths"] = sorted(hit["paths"])
        return hits

    def recall_all(
        self, candidates: Iterable[dict], top_k: int = 5
    ) -> tuple[list[dict], dict[str, dict[str, dict]]]:
        """Recall every rewrite and merge results at paragraph granularity."""

        candidates = list(candidates)
        candidate_hits: dict[str, dict[str, dict]] = {}
        merged: dict[str, dict] = {}
        for candidate in candidates:
            candidate_id = candidate["candidate_id"]
            hits = self.recall_candidate(candidate, top_k=top_k)
            candidate_hits[candidate_id] = hits
            for fragment_id, hit in hits.items():
                fragment = self.fragment_by_id.get(fragment_id)
                if not fragment:
                    continue
                item = merged.setdefault(
                    fragment_id,
                    {
                        "fragment_id": fragment_id,
                        "doc_id": fragment.get("doc_id", ""),
                        "document_title": fragment.get("document_title", ""),
                        "paragraph_id": fragment.get("paragraph_id", ""),
                        "paragraph_index": fragment.get("paragraph_index"),
                        "title": fragment.get("title", ""),
                        "text": fragment.get("text", ""),
                        "keywords": fragment.get("keywords", []),
                        "hits": [],
                        "matched_rewrites": [],
                        "recall_paths": [],
                    },
                )
                item["hits"].append(
                    {
                        "rewrite_id": candidate_id,
                        "paths": hit["paths"],
                        "scores": hit["scores"],
                        "matched_terms": hit["matched_terms"],
                        "phrase_hits": hit["phrase_hits"],
                    }
                )
                item["matched_rewrites"] = sorted(
                    set(item["matched_rewrites"]) | {candidate_id}
                )
                item["recall_paths"] = sorted(
                    set(item["recall_paths"]) | set(hit["paths"])
                )

        order = {candidate["candidate_id"]: index for index, candidate in enumerate(candidates)}
        for item in merged.values():
            item["hits"].sort(key=lambda hit: order.get(hit["rewrite_id"], 999))
            path_scores = [
                score
                for hit in item["hits"]
                for score in hit["scores"].values()
            ]
            item["retrieval_score"] = round(
                len(item["matched_rewrites"]) * 2.0
                + len(item["recall_paths"])
                + (sum(path_scores) / len(path_scores) if path_scores else 0.0),
                4,
            )

        evidence = sorted(
            merged.values(),
            key=lambda item: (
                -item["retrieval_score"],
                item["doc_id"],
                str(item.get("paragraph_index", "")),
                item["fragment_id"],
            ),
        )
        for rank, item in enumerate(evidence, start=1):
            item["rank"] = rank
        return evidence, candidate_hits

    def candidate_coverage(
        self, candidate: dict, hits: dict[str, dict]
    ) -> dict:
        """Compute evidence-side and optional gold-side coverage diagnostics."""

        query_terms = set(self._query_terms(candidate["text"]))
        fragment_ids = sorted(hits)
        if not fragment_ids:
            return {
                "evidence_coverage": 0.0,
                "matched_query_terms": [],
                "missing_query_terms": sorted(query_terms),
                "retrieved_fragment_ids": [],
                "top_fragment_scores": [],
            }

        scored: list[tuple[float, str]] = []
        for fragment_id in fragment_ids:
            fragment_terms = self.fragment_tokens.get(fragment_id, set())
            coverage, _matched, _missing = self.statistics.weighted_overlap(
                query_terms, fragment_terms
            )
            scored.append((coverage, fragment_id))
        scored.sort(key=lambda item: (-item[0], item[1]))
        top = scored[:3]
        average = sum(score for score, _ in top) / len(top)
        union_terms = set()
        for fragment_id in fragment_ids:
            union_terms |= self.fragment_tokens.get(fragment_id, set())
        matched = sorted(query_terms & union_terms)
        missing = sorted(query_terms - union_terms)
        return {
            "evidence_coverage": round(average, 4),
            "matched_query_terms": matched,
            "missing_query_terms": missing,
            "retrieved_fragment_ids": fragment_ids,
            "top_fragment_scores": [
                {"fragment_id": fragment_id, "term_coverage": round(score, 4)}
                for score, fragment_id in top
            ],
        }


def phrase_recall(
    query: str, fragments: list[dict], minimum_size: int = 4
) -> list[str]:
    """Standalone phrase recall helper used by recall-quality tests."""

    grams = phrase_ngrams(query, minimum_size)
    if not grams:
        return []
    return [
        fragment["fragment_id"]
        for fragment in fragments
        if any(gram in compact_text(fragment.get("text", "")) for gram in grams)
    ]


def keyword_recall(
    query: str, inverted_index: dict[str, list[str]], lexicon: set[str]
) -> list[str]:
    """Standalone boolean keyword recall helper."""

    terms = [term for term in tokenize(query, lexicon) if term in inverted_index]
    if not terms:
        return []
    counts: Counter = Counter()
    for term in terms:
        counts.update(set(inverted_index.get(term, [])))
    required = max(1, math.ceil(len(terms) * 0.45))
    return sorted(fragment_id for fragment_id, count in counts.items() if count >= required)


def merge_recall_paths(paths: Iterable[Iterable[str]]) -> list[str]:
    return sorted({path for group in paths for path in group})

