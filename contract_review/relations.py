from __future__ import annotations

import hashlib
import json
import re
from collections import defaultdict
from typing import Any

from .config import ReviewConfig
from .models import Clause, Document, RelationCandidate
from .normalization import clause_number, normalize_text, split_sentences_with_offsets


_CLAUSE_REF_RE = re.compile(
    r"(?P<prefix>[^，,。；;、\n]{0,24}?)"
    r"第\s*(?P<number>[零〇○一二三四五六七八九十百两0-9]+)\s*条"
)


def _relation_id(source: str | None, relation: str | None, target: str | None, status: str, evidence: str) -> str:
    payload = json.dumps(
        [source, relation, target, status, evidence], ensure_ascii=False, separators=(",", ":")
    )
    return "rel-" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


class RelationExtractor:
    def __init__(
        self,
        documents: list[Document],
        clauses: list[Clause],
        config: ReviewConfig,
    ) -> None:
        self.documents = {document.doc_id: document for document in documents}
        self.clauses = clauses
        self.config = config
        self.by_document: dict[str, dict[int, Clause]] = defaultdict(dict)
        self.main_documents: list[Document] = []
        for document in documents:
            if document.doc_type == "main":
                self.main_documents.append(document)
        for clause in clauses:
            self.by_document[clause.doc_id].setdefault(clause.ordinal, clause)
        self.main_documents.sort(
            key=lambda doc: (
                doc.signing_date or "0000-00-00",
                doc.version_key,
                doc.relative_path,
            )
        )

    def _current_document(self, clause: Clause) -> Document:
        return self.documents[clause.doc_id]

    def _resolve_document(self, prefix: str, current_doc: Document) -> Document | None:
        cleaned = re.sub(r"^(?:关于|对|依据|根据|按照)", "", prefix.strip())
        cleaned = cleaned.strip("的 ")
        if not cleaned or cleaned.startswith("本") or cleaned in {"该", "上述"}:
            return current_doc
        if cleaned in {"主合同", "原合同", "主协议", "本合同"}:
            if current_doc.parent_contract_no:
                for document in self.main_documents:
                    if document.contract_no == current_doc.parent_contract_no:
                        return document
            return self.main_documents[0] if self.main_documents else None
        if "主合同" in cleaned or "原合同" in cleaned:
            return self.main_documents[0] if self.main_documents else None
        best_document: Document | None = None
        best_score: tuple[int, int] | None = None
        for document in self.documents.values():
            for alias in document.aliases:
                if alias and alias in cleaned:
                    score = (len(alias), 1 if document.doc_id == current_doc.doc_id else 0)
                    if best_score is None or score > best_score:
                        best_score = score
                        best_document = document
        return best_document

    def _resolve_reference(
        self,
        text: str | None,
        current_clause: Clause,
        *,
        allow_document_self: bool,
    ) -> tuple[Clause | None, str | None]:
        if not text:
            if allow_document_self:
                return current_clause, None
            return None, "模板未提供该端条款引用"
        text = normalize_text(text).strip()
        current_doc = self._current_document(current_clause)
        if text in {"本条", "该条", "上述条款"}:
            return current_clause, None
        if text in {"本协议", "本补充协议"} or re.fullmatch(
            r"本(?:补充)?协议(?:的)?(?:约定|条款)?", text
        ):
            return current_clause, None

        match = _CLAUSE_REF_RE.search(text)
        if not match:
            return None, f"无法从“{text}”中定位第X条条款引用"
        number = clause_number(match.group("number"))
        if number is None:
            return None, f"无法规范化条款序号: {match.group('number')}"
        prefix = match.group("prefix").strip()
        document = self._resolve_document(prefix, current_doc)
        if document is None:
            return None, f"无法根据限定词“{prefix}”确定所属文档"
        clause = self.by_document.get(document.doc_id, {}).get(number)
        if clause is None:
            return (
                None,
                f"文档 {document.relative_path} 中未识别到第{number}条条款实体",
            )
        if clause.clause_id == current_clause.clause_id and not prefix:
            return clause, None
        return clause, None

    def _normalize_relation_type(self, value: str | None, template_type: str) -> str | None:
        if template_type and template_type != "auto":
            return self.config.relation_aliases.get(template_type, template_type)
        if not value:
            return None
        val = value.strip()
        if val in {"modify", "replace", "supplement"}:
            return val
        if val in self.config.relation_aliases:
            return self.config.relation_aliases[val]
        for alias, normalized in self.config.relation_aliases.items():
            if alias in val:
                return normalized
        return None

    def _sentence_for_span(self, body: str, start: int, end: int) -> tuple[str, int]:
        best: tuple[str, int] | None = None
        for sentence, offset in split_sentences_with_offsets(body):
            sentence_end = offset + len(sentence)
            if offset <= start < sentence_end or offset < end <= sentence_end:
                return sentence, offset
            if best is None or abs(offset - start) < abs(best[1] - start):
                best = (sentence, offset)
        return best or (body[start:end].strip(), start)

    def extract(self) -> tuple[list[RelationCandidate], list[RelationCandidate]]:
        confirmed: dict[tuple[str, str, str], RelationCandidate] = {}
        review: dict[tuple[str, str, str, str], RelationCandidate] = {}
        confirmed_sentences: set[tuple[str, str]] = set()

        for clause in self.clauses:
            body = clause.body
            if not body:
                continue
            for template in self.config.relation_templates:
                try:
                    matches = list(re.finditer(template.pattern, body, re.MULTILINE))
                except re.error:
                    continue
                for match in matches:
                    groups = match.groupdict()
                    source_text = groups.get("source")
                    target_text = groups.get("target")
                    relation_raw = groups.get("relation")
                    evidence, offset = self._sentence_for_span(body, match.start(), match.end())
                    source_clause, source_error = self._resolve_reference(
                        source_text,
                        clause,
                        allow_document_self=template.source_default == "self",
                    )
                    target_clause, target_error = self._resolve_reference(
                        target_text,
                        clause,
                        allow_document_self=False,
                    )
                    relation_type = self._normalize_relation_type(
                        relation_raw, template.relation_type
                    )
                    missing: list[str] = []
                    if source_error:
                        missing.append(source_error)
                    if target_error:
                        missing.append(target_error)
                    if relation_type is None:
                        missing.append("模板命中的关系词无法归一化为修改、替代或补充")
                    if source_clause and target_clause and source_clause.clause_id == target_clause.clause_id:
                        missing.append("关系两端指向同一条款，不能形成确定的条款间关系")
                    source_id = source_clause.clause_id if source_clause else None
                    target_id = target_clause.clause_id if target_clause else None
                    source_location = {
                        "document_id": clause.doc_id,
                        "clause_no": clause.clause_no,
                        "line": clause.line_start,
                        "char_offset_in_clause": offset,
                    }
                    if missing:
                        relation_id = _relation_id(
                            source_id, relation_type, target_id, "needs_review", evidence
                        )
                        review.setdefault(
                            (relation_id, evidence, str(source_id), str(target_id)),
                            RelationCandidate(
                                relation_id=relation_id,
                                source_clause_id=source_id,
                                target_clause_id=target_id,
                                relation_type=relation_type,
                                status="needs_review",
                                template_id=template.template_id,
                                evidence=evidence,
                                source_location=source_location,
                                missing_reasons=missing,
                            ),
                        )
                    else:
                        assert source_id is not None and target_id is not None and relation_type
                        relation_id = _relation_id(
                            source_id, relation_type, target_id, "confirmed", evidence
                        )
                        confirmed.setdefault(
                            (source_id, relation_type, target_id),
                            RelationCandidate(
                                relation_id=relation_id,
                                source_clause_id=source_id,
                                target_clause_id=target_id,
                                relation_type=relation_type,
                                status="confirmed",
                                template_id=template.template_id,
                                evidence=evidence,
                                source_location=source_location,
                            ),
                        )
                        confirmed_sentences.add((clause.clause_id, evidence))

            strong_cues = {"修改", "变更", "替代", "取代", "替换", "补充"}
            for sentence, offset in split_sentences_with_offsets(body):
                cue_text = re.sub(
                    r"本?(?:补充)?协议(?:[一二三四五六七八九十0-9]+)?", "", sentence
                )
                matched_cues = [
                    cue for cue in self.config.review_cues if cue in cue_text
                ]
                if not matched_cues:
                    continue
                has_strong_cue = any(cue in strong_cues for cue in matched_cues)
                has_clause_context = bool(
                    re.search(r"第[零〇○一二三四五六七八九十百两0-9]+条|条款", sentence)
                )
                if not has_strong_cue and not (
                    "调整" in matched_cues and has_clause_context
                ):
                    continue
                if (clause.clause_id, sentence) in confirmed_sentences:
                    continue
                refs = list(_CLAUSE_REF_RE.finditer(sentence))
                candidate_target: Clause | None = None
                target_missing: str | None = None
                for ref in refs:
                    resolved, error = self._resolve_reference(
                        ref.group(0), clause, allow_document_self=False
                    )
                    if resolved and resolved.clause_id != clause.clause_id:
                        candidate_target = resolved
                        target_missing = None
                        break
                    if error:
                        target_missing = error
                if candidate_target is None and not refs:
                    target_missing = "句中出现关系词但未提供可落实的目标第X条引用"
                relation_words = matched_cues
                relation_raw = relation_words[0] if relation_words else None
                relation_type = self._normalize_relation_type(relation_raw, "auto")
                source_location = {
                    "document_id": clause.doc_id,
                    "clause_no": clause.clause_no,
                    "line": clause.line_start,
                    "char_offset_in_clause": offset,
                }
                target_id = candidate_target.clause_id if candidate_target else None
                relation_id = _relation_id(
                    clause.clause_id, relation_type, target_id, "needs_review", sentence
                )
                missing_reasons = ["模板匹配不完整，关系暂不作为确定边"]
                if target_missing:
                    missing_reasons.append(target_missing)
                if relation_type is None:
                    missing_reasons.append("句中的关系词无法归一化")
                review.setdefault(
                    (relation_id, sentence, clause.clause_id, str(target_id)),
                    RelationCandidate(
                        relation_id=relation_id,
                        source_clause_id=clause.clause_id,
                        target_clause_id=target_id,
                        relation_type=relation_type,
                        status="needs_review",
                        template_id="review-cue-fallback",
                        evidence=sentence,
                        source_location=source_location,
                        missing_reasons=missing_reasons,
                    ),
                )

        confirmed_list = sorted(
            confirmed.values(),
            key=lambda item: (
                item.source_clause_id or "",
                item.relation_type or "",
                item.target_clause_id or "",
            ),
        )
        confirmed_sentence_keys = {
            (
                relation.source_location.get("document_id"),
                relation.source_location.get("line"),
                relation.evidence,
            )
            for relation in confirmed_list
        }
        filtered_reviews = [
            relation
            for relation in review.values()
            if (
                relation.source_location.get("document_id"),
                relation.source_location.get("line"),
                relation.evidence,
            )
            not in confirmed_sentence_keys
        ]
        review_list = sorted(
            filtered_reviews,
            key=lambda item: (
                item.source_clause_id or "",
                item.source_location.get("line", 0),
                item.relation_id,
            ),
        )
        return confirmed_list, review_list
