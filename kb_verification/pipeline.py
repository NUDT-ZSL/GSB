"""End-to-end query rewriting, recall, and citation verification pipeline."""

from __future__ import annotations

import json
from pathlib import Path

from .entailment import aggregate_support, evaluate_entailment
from .errors import BusinessError, error_result
from .intent_rewrite import build_rewrites, classify_intent
from .retrieval import RetrievalIndex
from .segmentation import split_atomic_statements
from .text_utils import (
    build_lexicon,
    jaccard,
    normalize_text,
    tokenize,
)


LIMITED_SUPPORT_NOTE = "（仅部分证据支持，需人工复核）"

GAP_REASON_TEXT = {
    "missing_citation": "该陈述没有引用标记",
    "negation_polarity_mismatch": "陈述与证据的否定极性相反",
    "evidence_has_no_number": "陈述包含数字，但证据片段没有对应数字",
    "numeric_value_or_unit_mismatch": "数字或单位与证据不一致",
    "evidence_does_not_contain_statement_number": "证据未包含陈述中的数字",
    "low_weighted_term_coverage": "关键术语覆盖度不足",
}


def _load_json(path: str) -> object:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle)
    except FileNotFoundError as exc:
        raise BusinessError("E_INPUT", f"输入文件不存在：{path}") from exc
    except OSError as exc:
        raise BusinessError("E_INPUT", f"无法读取输入文件：{path}") from exc
    except json.JSONDecodeError as exc:
        raise BusinessError(
            "E_INVALID_JSON",
            f"输入文件不是合法 JSON：{path}（第 {exc.lineno} 行）",
        ) from exc


def _collection(payload: object, keys: tuple[str, ...], error_code: str) -> list:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in keys:
            value = payload.get(key)
            if isinstance(value, list):
                return value
    raise BusinessError(error_code, "输入 JSON 缺少预期的记录数组")


def _as_string_list(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, (list, tuple, set)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _normalize_fragments(payload: object) -> tuple[list[dict], dict, dict]:
    raw_fragments = _collection(
        payload, ("fragments", "paragraphs", "items"), "E_INVALID_INDEX"
    )
    fragments: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_fragments):
        if not isinstance(raw, dict):
            raise BusinessError(
                "E_INVALID_INDEX", f"第 {index + 1} 个片段不是对象"
            )
        fragment_id = str(
            raw.get("fragment_id", raw.get("id", raw.get("paragraph_id", "")))
        ).strip()
        text = normalize_text(raw.get("text", raw.get("content", "")))
        if not fragment_id or not text:
            raise BusinessError(
                "E_INVALID_INDEX",
                f"第 {index + 1} 个片段缺少 fragment_id 或 text",
            )
        if fragment_id in seen:
            raise BusinessError(
                "E_INVALID_INDEX", f"片段标识重复：{fragment_id}"
            )
        seen.add(fragment_id)
        paragraph_index = raw.get("paragraph_index", index + 1)
        paragraph_id = str(
            raw.get("paragraph_id", f"P{paragraph_index}")
        ).strip()
        vector = raw.get("vector", raw.get("embedding", []))
        fragment = {
            "fragment_id": fragment_id,
            "doc_id": str(raw.get("doc_id", raw.get("document_id", ""))).strip(),
            "document_title": str(
                raw.get("document_title", raw.get("doc_title", ""))
            ).strip(),
            "paragraph_id": paragraph_id,
            "paragraph_index": paragraph_index,
            "title": str(raw.get("title", "")).strip(),
            "text": text,
            "keywords": _as_string_list(raw.get("keywords", [])),
            "vector": vector,
        }
        fragments.append(fragment)

    inverted_index: dict = {}
    vector_space: dict = {}
    if isinstance(payload, dict):
        if isinstance(payload.get("inverted_index"), dict):
            inverted_index = {
                str(term): _as_string_list(fragment_ids)
                for term, fragment_ids in payload["inverted_index"].items()
            }
        raw_vector_space = payload.get("vector_space", {})
        if isinstance(raw_vector_space, dict):
            vector_space = {
                str(dimension): _as_string_list(aliases)
                for dimension, aliases in raw_vector_space.items()
            }
        elif isinstance(raw_vector_space, list):
            vector_space = {
                str(dimension): [str(dimension)]
                for dimension in raw_vector_space
                if str(dimension).strip()
            }
    return fragments, inverted_index, vector_space


def _normalize_queries(payload: object) -> list[dict]:
    raw_queries = _collection(
        payload, ("queries", "questions", "items"), "E_INVALID_QUERY"
    )
    queries: list[dict] = []
    seen: set[str] = set()
    for index, raw in enumerate(raw_queries, start=1):
        if not isinstance(raw, dict):
            raise BusinessError(
                "E_INVALID_QUERY", f"第 {index} 条查询不是对象"
            )
        query_id = str(
            raw.get("query_id", raw.get("id", f"Q{index}"))
        ).strip()
        if query_id in seen:
            raise BusinessError(
                "E_INVALID_QUERY", f"查询标识重复：{query_id}"
            )
        seen.add(query_id)
        query_text = str(
            raw.get("query", raw.get("question", raw.get("text", "")))
        )
        gold = _as_string_list(
            raw.get(
                "relevant_fragment_ids",
                raw.get("gold_fragments", raw.get("expected_fragments", [])),
            )
        )
        queries.append(
            {
                "query_id": query_id,
                "query": query_text,
                "relevant_fragment_ids": gold,
                "expected_intent": raw.get("expected_intent"),
                "raw": raw,
            }
        )
    return queries


def _normalize_drafts(payload: object) -> dict[str, dict]:
    raw_drafts = _collection(
        payload, ("drafts", "answers", "items"), "E_INVALID_DRAFT"
    )
    drafts: dict[str, dict] = {}
    for index, raw in enumerate(raw_drafts, start=1):
        if not isinstance(raw, dict):
            raise BusinessError(
                "E_INVALID_DRAFT", f"第 {index} 份草稿不是对象"
            )
        query_id = str(raw.get("query_id", raw.get("id", ""))).strip()
        if not query_id:
            raise BusinessError(
                "E_INVALID_DRAFT", f"第 {index} 份草稿缺少 query_id"
            )
        answer_value = raw.get("answer", raw.get("draft", raw.get("text", "")))
        if isinstance(answer_value, dict):
            answer_value = answer_value.get("text", answer_value.get("answer", ""))
        if query_id not in drafts:
            drafts[query_id] = {
                "query_id": query_id,
                "answer": "" if answer_value is None else str(answer_value),
            }
    return drafts


def load_inputs(
    fragments_path: str,
    queries_path: str,
    drafts_path: str,
) -> tuple[list[dict], dict, dict, list[dict], dict[str, dict]]:
    fragment_payload = _load_json(fragments_path)
    query_payload = _load_json(queries_path)
    draft_payload = _load_json(drafts_path)
    fragments, inverted_index, vector_space = _normalize_fragments(
        fragment_payload
    )
    queries = _normalize_queries(query_payload)
    drafts = _normalize_drafts(draft_payload)
    if not queries:
        raise BusinessError("E_NO_QUERIES")
    return fragments, inverted_index, vector_space, queries, drafts


class VerificationPipeline:
    """Stateful verifier over one knowledge-base snapshot and draft set."""

    def __init__(
        self,
        fragments: list[dict],
        inverted_index: dict,
        vector_space: dict,
        queries: list[dict],
        drafts: dict[str, dict],
    ) -> None:
        self.fragments = fragments
        self.inverted_index = inverted_index
        self.vector_space = vector_space
        self.queries = queries
        self.drafts = drafts
        self.lexicon, _ = build_lexicon(inverted_index, fragments)
        self.retrieval = RetrievalIndex(
            fragments,
            inverted_index,
            vector_space,
            self.lexicon,
        )

    def _rank_rewrites(
        self,
        candidates: list[dict],
        candidate_hits: dict[str, dict[str, dict]],
        answer: str,
        gold_fragment_ids: list[str],
    ) -> list[dict]:
        answer_terms = set(tokenize(answer, self.lexicon))
        gold = set(gold_fragment_ids)
        ranked: list[dict] = []
        for candidate in candidates:
            candidate_id = candidate["candidate_id"]
            hits = candidate_hits.get(candidate_id, {})
            coverage = self.retrieval.candidate_coverage(candidate, hits)
            candidate_terms = set(
                tokenize(candidate["text"], self.lexicon)
            )
            draft_overlap = jaccard(candidate_terms, answer_terms)
            retrieved_ids = set(hits)
            gold_covered = sorted(retrieved_ids & gold) if gold else []
            gold_recall = (
                len(gold_covered) / len(gold) if gold else None
            )
            intent_match = float(candidate["intent_affinity"])
            evidence_coverage = float(coverage["evidence_coverage"])
            total_score = (
                0.45 * intent_match
                + 0.35 * evidence_coverage
                + 0.20 * draft_overlap
            )
            ranked.append(
                {
                    "candidate_id": candidate_id,
                    "text": candidate["text"],
                    "rewrite_type": candidate["rewrite_type"],
                    "source_intent": candidate["source_intent"],
                    "expanded_terms": candidate.get("expanded_terms", []),
                    "scores": {
                        "intent_match": round(intent_match, 4),
                        "evidence_coverage": round(evidence_coverage, 4),
                        "draft_term_overlap": round(draft_overlap, 4),
                        "total": round(total_score, 4),
                    },
                    "retrieved_fragment_ids": sorted(retrieved_ids),
                    "matched_query_terms": coverage["matched_query_terms"],
                    "missing_query_terms": coverage["missing_query_terms"],
                    "gold_recall": (
                        round(gold_recall, 4)
                        if gold_recall is not None
                        else None
                    ),
                    "gold_covered_fragment_ids": gold_covered,
                }
            )

        ranked.sort(
            key=lambda item: (
                -item["scores"]["total"],
                item["candidate_id"],
            )
        )
        for rank, item in enumerate(ranked, start=1):
            item["rank"] = rank
        return ranked

    def _retrieval_evaluation(
        self,
        candidate_hits: dict[str, dict[str, dict]],
        gold_fragment_ids: list[str],
    ) -> dict | None:
        if not gold_fragment_ids:
            return None
        gold = set(gold_fragment_ids)
        union: set[str] = set()
        by_rewrite: dict[str, dict] = {}
        for candidate_id, hits in candidate_hits.items():
            retrieved = set(hits)
            union |= retrieved
            covered = sorted(retrieved & gold)
            by_rewrite[candidate_id] = {
                "recall": round(len(covered) / len(gold), 4),
                "covered_fragment_ids": covered,
                "missing_fragment_ids": sorted(gold - retrieved),
            }
        covered_union = sorted(union & gold)
        best_recall = max(
            (item["recall"] for item in by_rewrite.values()), default=0.0
        )
        return {
            "gold_fragment_ids": sorted(gold),
            "union_retrieved_fragment_ids": sorted(union),
            "union_recall": round(len(covered_union) / len(gold), 4),
            "best_rewrite_recall": round(best_recall, 4),
            "fully_recalled": union >= gold,
            "missing_from_union": sorted(gold - union),
            "by_rewrite": by_rewrite,
        }

    def _citation_results(
        self, statement: dict
    ) -> list[dict]:
        results: list[dict] = []
        for citation_id in statement.get("citation_ids", []):
            fragment = self.retrieval.fragment_by_id.get(citation_id)
            if not fragment:
                continue
            evaluation = evaluate_entailment(
                statement["text"],
                fragment["text"],
                self.retrieval.statistics,
                self.lexicon,
            )
            results.append(
                {
                    "citation_id": citation_id,
                    "citation_marker": f"[{citation_id}]",
                    "fragment_id": citation_id,
                    "doc_id": fragment.get("doc_id", ""),
                    "paragraph_id": fragment.get("paragraph_id", ""),
                    "evidence_text": fragment.get("text", ""),
                    **evaluation,
                }
            )
        return results

    def _closest_evidence(self, statement_text: str) -> dict | None:
        best: dict | None = None
        for evidence in self.evidence_pool:
            evaluation = evaluate_entailment(
                statement_text,
                evidence["text"],
                self.retrieval.statistics,
                self.lexicon,
            )
            if best is None or evaluation["score"] > best["score"]:
                best = {
                    "fragment_id": evidence["fragment_id"],
                    "doc_id": evidence["doc_id"],
                    "paragraph_id": evidence["paragraph_id"],
                    "text": evidence["text"],
                    "recall_paths": evidence["recall_paths"],
                    "matched_rewrites": evidence["matched_rewrites"],
                    "score": evaluation["score"],
                    "support_level": evaluation["support_level"],
                    "components": evaluation["components"],
                    "gap_reasons": evaluation["gap_reasons"],
                }
        return best

    def _citation_mismatches(
        self, statement_records: list[dict]
    ) -> list[dict]:
        usage: dict[str, list[dict]] = {}
        for statement in statement_records:
            for citation in statement["citation_results"]:
                usage.setdefault(citation["citation_id"], []).append(
                    {
                        "statement_id": statement["statement_id"],
                        "support_level": citation["support_level"],
                        "score": citation["score"],
                    }
                )

        mismatches: list[dict] = []
        for citation_id in sorted(usage):
            uses = usage[citation_id]
            strong = [
                item["statement_id"]
                for item in uses
                if item["support_level"] == "强支持"
            ]
            limited = [
                item["statement_id"]
                for item in uses
                if item["support_level"] == "部分支持"
            ]
            bad = [
                item["statement_id"]
                for item in uses
                if item["support_level"] in {"不支持", "存在矛盾"}
            ]
            if len(uses) >= 2 and (limited or bad):
                mismatches.append(
                    {
                        "mismatch_type": "shared_citation_partial_support",
                        "citation_id": citation_id,
                        "citation_marker": f"[{citation_id}]",
                        "statement_ids": [item["statement_id"] for item in uses],
                        "strong_support_statement_ids": strong,
                        "limited_support_statement_ids": limited,
                        "unsupported_statement_ids": bad,
                        "unobtained_statement_ids": limited + bad,
                        "reason": "该引用被多条陈述共用，但并非对每条陈述都形成强支持",
                    }
                )
            elif len(uses) == 1 and bad:
                mismatches.append(
                    {
                        "mismatch_type": "citation_statement_mismatch",
                        "citation_id": citation_id,
                        "citation_marker": f"[{citation_id}]",
                        "statement_ids": [uses[0]["statement_id"]],
                        "strong_support_statement_ids": [],
                        "limited_support_statement_ids": [],
                        "unsupported_statement_ids": bad,
                        "unobtained_statement_ids": bad,
                        "reason": "引用片段与陈述内容不匹配",
                    }
                )
        return mismatches

    def _weak_statement_record(self, statement: dict) -> dict:
        gap_reasons: list[str] = []
        if not statement["has_citation"]:
            gap_reasons.append("missing_citation")
        for citation in statement["citation_results"]:
            gap_reasons.extend(citation["gap_reasons"])
        closest = self._closest_evidence(statement["text"])
        if closest:
            gap_reasons.extend(closest.get("gap_reasons", []))
        gap_reasons = list(dict.fromkeys(gap_reasons))
        gap_reason_text = [
            GAP_REASON_TEXT.get(
                reason,
                (
                    "证据缺少关键术语：" + reason.split(":", 1)[1]
                    if reason.startswith("term_missing:")
                    else reason
                ),
            )
            for reason in gap_reasons
        ]
        return {
            "statement_id": statement["statement_id"],
            "text": statement["text"],
            "citation_ids": statement["citation_ids"],
            "citation_markers": statement["citation_markers"],
            "support_level": statement["support_level"],
            "support_score": statement["support_score"],
            "gap_reasons": gap_reasons,
            "gap_reason_text": gap_reason_text,
            "closest_evidence": closest,
        }

    def _trusted_answer(self, statement_records: list[dict]) -> dict:
        sections: list[str] = []
        kept_strong: list[str] = []
        kept_limited: list[str] = []
        removed: list[str] = []
        for statement in statement_records:
            level = statement["support_level"]
            if level == "强支持":
                sections.append(statement["raw_text"])
                kept_strong.append(statement["statement_id"])
                continue
            if level == "部分支持":
                text = statement["text"].rstrip()
                citation_suffix = "".join(statement["citation_markers"])
                sections.append(
                    text + LIMITED_SUPPORT_NOTE + citation_suffix
                )
                kept_limited.append(statement["statement_id"])
                continue
            removed.append(statement["statement_id"])

        return {
            "trusted_answer": (
                "\n".join(sections)
                if sections
                else "（没有可保留的可信陈述）"
            ),
            "kept_strong_statement_ids": kept_strong,
            "kept_limited_statement_ids": kept_limited,
            "removed_statement_ids": removed,
            "limited_support_note": LIMITED_SUPPORT_NOTE,
        }

    def verify_query(self, query_record: dict) -> dict:
        query_id = query_record["query_id"]
        query_text = normalize_text(query_record["query"])
        if not query_text:
            raise BusinessError("E_NO_QUERY", query_id=query_id)

        draft = self.drafts.get(query_id)
        if draft is None:
            raise BusinessError("E_MISSING_DRAFT", query_id=query_id)
        answer = normalize_text(draft["answer"])
        if not answer:
            raise BusinessError("E_EMPTY_ANSWER", query_id=query_id)

        atoms = split_atomic_statements(answer)
        if not atoms:
            raise BusinessError("E_EMPTY_ANSWER", query_id=query_id)
        citation_ids = sorted(
            {
                citation_id
                for atom in atoms
                for citation_id in atom["citation_ids"]
            }
        )
        if not citation_ids:
            raise BusinessError("E_MISSING_CITATION", query_id=query_id)
        unknown = [
            citation_id
            for citation_id in citation_ids
            if citation_id not in self.retrieval.fragment_by_id
        ]
        if unknown:
            raise BusinessError(
                "E_UNKNOWN_FRAGMENT",
                query_id=query_id,
                details={"unknown_fragment_ids": unknown},
            )

        intent = classify_intent(query_text)
        candidates = build_rewrites(query_text, intent, self.lexicon)
        evidence_pool, candidate_hits = self.retrieval.recall_all(
            candidates, top_k=5
        )
        # _closest_evidence is called from statement-level helpers, so expose
        # this query's evidence pool without relying on mutable global state.
        self.evidence_pool = evidence_pool
        rewrites = self._rank_rewrites(
            candidates,
            candidate_hits,
            answer,
            query_record.get("relevant_fragment_ids", []),
        )
        retrieval_evaluation = self._retrieval_evaluation(
            candidate_hits, query_record.get("relevant_fragment_ids", [])
        )
        statement_records: list[dict] = []
        for atom in atoms:
            citation_results = self._citation_results(atom)
            aggregate = aggregate_support(citation_results)
            statement_records.append(
                {
                    **atom,
                    "citation_results": citation_results,
                    "support_level": aggregate["support_level"],
                    "support_score": aggregate["score"],
                    "aggregation_rule": aggregate["aggregation_rule"],
                    "citation_levels": aggregate["citation_levels"],
                    "has_conflict": aggregate["has_conflict"],
                }
            )

        citation_mismatches = self._citation_mismatches(statement_records)
        weak_records = [
            self._weak_statement_record(statement)
            for statement in statement_records
            if statement["support_level"] != "强支持"
        ]
        trusted = self._trusted_answer(statement_records)

        level_counts = {
            level: sum(
                1
                for statement in statement_records
                if statement["support_level"] == level
            )
            for level in ("强支持", "部分支持", "不支持", "存在矛盾")
        }
        expected_intent = query_record.get("expected_intent")
        intent_evaluation = None
        if expected_intent:
            intent_evaluation = {
                "expected_intent": expected_intent,
                "predicted_intent": intent["label"],
                "correct": expected_intent == intent["label"],
            }

        return {
            "query_id": query_id,
            "query": query_text,
            "status": "ok",
            "intent": intent,
            "intent_evaluation": intent_evaluation,
            "rewrites": rewrites,
            "retrieval_evaluation": retrieval_evaluation,
            "evidence_pool": evidence_pool,
            "statement_support_table": statement_records,
            "citation_mismatches": citation_mismatches,
            "unsupported_or_weak_statements": weak_records,
            "support_summary": level_counts,
            **trusted,
            "errors": [],
        }

    def run(
        self,
        *,
        batch: bool,
        query_id: str | None = None,
    ) -> tuple[dict, list[BusinessError]]:
        selected = self.queries
        if query_id is not None:
            selected = [
                query
                for query in self.queries
                if query["query_id"] == query_id
            ]
            if not selected:
                raise BusinessError(
                    "E_NO_QUERY",
                    f"未找到查询标识：{query_id}",
                    details={"query_id": query_id},
                )
        elif not batch:
            selected = self.queries[:1]

        results: list[dict] = []
        errors: list[BusinessError] = []
        for query_record in selected:
            try:
                results.append(self.verify_query(query_record))
            except BusinessError as exc:
                if exc.query_id is None:
                    exc.query_id = query_record["query_id"]
                errors.append(exc)
                results.append(
                    error_result(
                        exc.code,
                        query_record["query_id"],
                        query_record["query"],
                        exc.message,
                        **exc.details,
                    )
                )

        successful = [result for result in results if result["status"] == "ok"]
        statement_count = sum(
            len(result["statement_support_table"]) for result in successful
        )
        support_counts = {
            "strong": sum(
                result["support_summary"]["强支持"] for result in successful
            ),
            "partial": sum(
                result["support_summary"]["部分支持"] for result in successful
            ),
            "unsupported": sum(
                result["support_summary"]["不支持"] for result in successful
            ),
            "contradicted": sum(
                result["support_summary"]["存在矛盾"] for result in successful
            ),
        }
        report = {
            "schema_version": "1.0",
            "mode": "batch" if batch else "single",
            "summary": {
                "queries_total": len(selected),
                "queries_succeeded": len(successful),
                "queries_failed": len(errors),
                "statements_total": statement_count,
                "support_level_counts": support_counts,
                "weak_or_unsupported_statements": (
                    support_counts["partial"]
                    + support_counts["unsupported"]
                    + support_counts["contradicted"]
                ),
                "citation_mismatches": sum(
                    len(result["citation_mismatches"]) for result in successful
                ),
            },
            "results": results,
        }
        return report, errors


def _fatal_report(error: BusinessError, *, batch: bool) -> dict:
    return {
        "schema_version": "1.0",
        "mode": "batch" if batch else "single",
        "summary": {
            "queries_total": 0,
            "queries_succeeded": 0,
            "queries_failed": 1,
            "statements_total": 0,
            "support_level_counts": {
                "strong": 0,
                "partial": 0,
                "unsupported": 0,
                "contradicted": 0,
            },
            "weak_or_unsupported_statements": 0,
            "citation_mismatches": 0,
        },
        "results": [
            {
                "query_id": error.query_id,
                "query": "",
                "status": "error",
                "error": error.to_dict(),
                "errors": [error.to_dict()],
            }
        ],
    }


def write_report(report: dict, output_path: str) -> None:
    path = Path(output_path)
    try:
        if path.parent and str(path.parent) not in {"", "."}:
            path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
    except OSError as exc:
        raise BusinessError(
            "E_OUTPUT", f"无法写入报告文件：{output_path}"
        ) from exc


def run_pipeline(
    fragments_path: str,
    queries_path: str,
    drafts_path: str,
    output_path: str,
    *,
    batch: bool = False,
    query_id: str | None = None,
) -> tuple[dict, list[BusinessError]]:
    try:
        fragments, inverted_index, vector_space, queries, drafts = load_inputs(
            fragments_path, queries_path, drafts_path
        )
        pipeline = VerificationPipeline(
            fragments,
            inverted_index,
            vector_space,
            queries,
            drafts,
        )
        report, errors = pipeline.run(batch=batch, query_id=query_id)
    except BusinessError as exc:
        report = _fatal_report(exc, batch=batch)
        errors = [exc]
    write_report(report, output_path)
    return report, errors

