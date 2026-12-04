"""一致性校验报告与差异根因定位（业务要求 5、8）。

对照链：

    跳跃路径 SearchResult  ── vs ──  全量扫描 ReferenceResult（独立基准）

不一致时逐层定位：
1. 逐块解压全部压缩帧，与目录归集的权威倒排序列逐块比对 → decode_error；
2. 用权威块边界 + 同一跳跃窗口重算候选块集合，与实际跳块路径比对
   → jump_range_error（含 E_INDEX 跳跃表损坏线索）；
3. 索引路径均正确但结果仍与全量扫描不符 → catalog_sample_error
   （目录样本 / 过滤语义本身的问题）。

每个差异文档还会按密级与年份边界分类，供统计报告（要求 8）使用。
"""

from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from .catalog import Catalog
from .codec import decode_block_frame
from .errors import BlockDecodeError
from .index import IndexStore
from .query import SearchQuery, block_overlaps_window, resolve_jump_window
from .reference import ReferenceResult, full_scan
from .search import SearchResult, record_matches_query, run_jump_search

CATEGORY_CONSISTENT = "consistent"
CATEGORY_JUMP_RANGE = "jump_range_error"
CATEGORY_DECODE = "decode_error"
CATEGORY_INDEX_CORRUPT = "index_corruption"
CATEGORY_CATALOG = "catalog_sample_error"


def classify_year_boundary(year: int | None, query: SearchQuery) -> str:
    if year is None:
        return "unknown_year"
    if query.year_from is not None and year == query.year_from:
        return "lower_edge"
    if query.year_to is not None and year == query.year_to:
        return "upper_edge"
    inside = (query.year_from is None or year >= query.year_from) and (
        query.year_to is None or year <= query.year_to
    )
    return "inside_window" if inside else "outside_window"


def failure_categories_for_docs(catalog: Catalog, doc_ids: list[int], query: SearchQuery) -> dict[str, dict[str, int]]:
    by_security: Counter[str] = Counter()
    by_boundary: Counter[str] = Counter()
    for doc_id in doc_ids:
        record = catalog.records.get(doc_id)
        if record is None:
            by_security["missing_record"] += 1
            by_boundary["unknown"] += 1
            continue
        by_security[record.security] += 1
        by_boundary[classify_year_boundary(record.open_year, query)] += 1
    return {
        "by_security": dict(sorted(by_security.items())),
        "by_year_boundary": dict(sorted(by_boundary.items())),
    }


@dataclass
class TermDiagnosis:
    term: str
    category: str
    block_index: int | None = None
    block_id: str | None = None
    block_range: list[int] | None = None
    first_diff_doc: int | None = None
    diff_count: int = 0
    message: str = ""
    failure_categories: dict[str, dict[str, int]] = field(default_factory=dict)
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "term": self.term,
            "category": self.category,
            "block_index": self.block_index,
            "block_id": self.block_id,
            "block_range": self.block_range,
            "first_diff_doc": self.first_diff_doc,
            "diff_count": self.diff_count,
            "message": self.message,
            "failure_categories": self.failure_categories,
            "details": self.details,
        }


@dataclass
class ConsistencyReport:
    query_id: str
    matches: bool
    jump_count: int
    reference_count: int
    missing_in_jump: list[int]
    extra_in_jump: list[int]
    diff_docs: list[int]
    diff_count: int
    first_diff_doc: int | None
    category: str
    diagnoses: list[TermDiagnosis]
    failure_categories: dict[str, dict[str, int]]
    term_checks: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "status": "consistent" if self.matches else "mismatch",
            "matches": self.matches,
            "jump_count": self.jump_count,
            "reference_count": self.reference_count,
            "missing_in_jump": list(self.missing_in_jump),
            "extra_in_jump": list(self.extra_in_jump),
            "diff_docs": list(self.diff_docs),
            "diff_count": self.diff_count,
            "first_diff_doc": self.first_diff_doc,
            "category": self.category,
            "diagnoses": [item.to_dict() for item in self.diagnoses],
            "failure_categories": self.failure_categories,
            "term_checks": self.term_checks,
        }


def _locate_block(auth_docs: list[int], block_size: int, doc_id: int) -> tuple[int, list[int]]:
    position = bisect_left(auth_docs, doc_id)
    if position >= len(auth_docs):
        position = len(auth_docs) - 1
    block_index = position // block_size
    start = block_index * block_size
    chunk = auth_docs[start : start + block_size]
    return block_index, [chunk[0], chunk[-1]] if chunk else [doc_id, doc_id]


def _authoritative_filtered(catalog: Catalog, term: str, query: SearchQuery) -> list[int]:
    return [
        doc_id
        for doc_id in catalog.postings.get(term, [])
        if doc_id in catalog.records and record_matches_query(catalog.records[doc_id], query)
    ]


def diagnose_term(
    catalog: Catalog,
    store: IndexStore,
    query: SearchQuery,
    term: str,
    outcome: Any,
) -> TermDiagnosis:
    """对单个主题词做逐层根因诊断。"""
    auth_docs = list(catalog.postings.get(term, []))
    block_size = store.block_size
    window = resolve_jump_window(query, catalog)
    ti = store.terms.get(term)
    expected_chunks = [auth_docs[start : start + block_size] for start in range(0, len(auth_docs), block_size)]
    auth_filtered = _authoritative_filtered(catalog, term, query)
    term_diff = sorted(set(auth_filtered) ^ set(outcome.filtered_ids))
    term_categories = failure_categories_for_docs(catalog, term_diff, query)
    term_first_diff = term_diff[0] if term_diff else None

    # 第一层：压缩解码回归（逐块全解，与权威序列比对）。
    decoded_by_block: dict[int, list[int]] = {}
    decode_failure: tuple[Any, BlockDecodeError] | None = None
    if ti is not None:
        for frame in ti.frames:
            try:
                decoded = decode_block_frame(
                    store.read_frame(ti, frame),
                    expected_count=frame.doc_count,
                    expected_raw_crc=frame.raw_crc32,
                    expected_frame_crc=frame.frame_crc32,
                )
                decoded_by_block[frame.block_index] = list(decoded.docs)
            except BlockDecodeError as exc:
                decode_failure = (frame, exc)
                break

    if decode_failure is not None:
        frame, exc = decode_failure
        chunk = expected_chunks[frame.block_index] if frame.block_index < len(expected_chunks) else []
        block_range = [chunk[0], chunk[-1]] if chunk else [frame.doc_min, frame.doc_max]
        return TermDiagnosis(
            term=term,
            category=CATEGORY_DECODE,
            block_index=frame.block_index,
            block_id=frame.block_id,
            block_range=block_range,
            first_diff_doc=term_first_diff or frame.doc_min,
            diff_count=len(term_diff) or len(chunk),
            message=f"压缩块解码失败：{exc.message}",
            failure_categories=term_categories if term_diff else failure_categories_for_docs(
                catalog, [chunk[0] if chunk else frame.doc_min], query
            ),
            details={"error": exc.message, "error_code": "E_DECODE", **exc.details},
        )

    for block_index, chunk in enumerate(expected_chunks):
        got = decoded_by_block.get(block_index)
        if got is None:
            continue
        if got != chunk:
            first_pos = next((pos for pos in range(min(len(got), len(chunk))) if got[pos] != chunk[pos]), min(len(got), len(chunk)))
            first_doc = chunk[first_pos] if first_pos < len(chunk) else (got[first_pos] if first_pos < len(got) else chunk[0])
            return TermDiagnosis(
                term=term,
                category=CATEGORY_DECODE,
                block_index=block_index,
                block_id=f"{ti.term_id}:b{block_index:05d}" if ti else None,
                block_range=[chunk[0], chunk[-1]],
                message=(
                    f"块 {block_index} 解压还原序列与目录归集序列不一致，"
                    f"首个差异位置 {first_pos}（期望 {chunk[first_pos] if first_pos < len(chunk) else None}，"
                    f"实际 {got[first_pos] if first_pos < len(got) else None}）"
                ),
                first_diff_doc=term_first_diff or first_doc,
                diff_count=len(term_diff) or len(set(chunk) ^ set(got)),
                failure_categories=term_categories if term_diff else failure_categories_for_docs(
                    catalog, [first_doc], query
                ),
                details={"expected": chunk, "decoded": got},
            )

    # 第二层：跳跃候选块集合 vs 权威块边界重算。
    expected_candidates = {
        block_index
        for block_index, chunk in enumerate(expected_chunks)
        if chunk and block_overlaps_window(chunk[0], chunk[-1], window)
    }
    actual_candidates = {block.block_index for block in outcome.candidate_blocks}
    if actual_candidates != expected_candidates:
        diff_docs = term_diff
        first_doc = term_first_diff
        block_index, block_range = (
            _locate_block(auth_docs, block_size, first_doc) if first_doc is not None else (None, None)
        )
        wrong_skipped = sorted(expected_candidates - actual_candidates)
        wrong_read = sorted(actual_candidates - expected_candidates)
        corrupted_jump = any(item.get("error") for item in outcome.layer_warnings) or bool(outcome.layer_warnings)
        category = CATEGORY_INDEX_CORRUPT if corrupted_jump else CATEGORY_JUMP_RANGE
        message = (
            f"跳块范围错误：期望候选块 {sorted(expected_candidates)}，实际解压块 "
            f"{sorted(actual_candidates)}；被误跳过块 {wrong_skipped}，多解压块 {wrong_read}"
        )
        return TermDiagnosis(
            term=term,
            category=category,
            block_index=block_index,
            block_id=(f"{ti.term_id}:b{block_index:05d}" if ti and block_index is not None else None),
            block_range=block_range,
            first_diff_doc=term_first_diff,
            diff_count=len(diff_docs),
            message=message + ("；跳跃表层与压缩层边界告警，疑似 E_INDEX 索引损坏" if corrupted_jump else ""),
            failure_categories=failure_categories_for_docs(catalog, diff_docs, query),
            details={
                "window": window.as_list(),
                "window_source": window.source,
                "expected_candidate_blocks": sorted(expected_candidates),
                "actual_candidate_blocks": sorted(actual_candidates),
                "wrongly_skipped_blocks": wrong_skipped,
                "wrongly_read_blocks": wrong_read,
                "layer_warnings": outcome.layer_warnings,
            },
        )

    # 第三层：块路径正确时，记录级过滤结果是否一致。
    if set(outcome.filtered_ids) != set(auth_filtered):
        diff_docs = term_diff
        first_doc = term_first_diff
        block_index, block_range = (
            _locate_block(auth_docs, block_size, first_doc) if first_doc is not None else (None, None)
        )
        return TermDiagnosis(
            term=term,
            category=CATEGORY_CATALOG,
            block_index=block_index,
            block_range=block_range,
            first_diff_doc=first_doc,
            diff_count=len(diff_docs),
            message="块解压与跳块均正确，但过滤后集合与目录权威序列不符，需核查目录样本/过滤规则",
            failure_categories=failure_categories_for_docs(catalog, diff_docs, query),
            details={"auth_filtered": auth_filtered, "jump_filtered": list(outcome.filtered_ids)},
        )

    return TermDiagnosis(
        term=term,
        category=CATEGORY_CONSISTENT,
        diff_count=0,
        message="跳块范围、压缩解码与过滤结果均与权威序列一致",
        details={
            "candidate_blocks": sorted(actual_candidates),
            "total_blocks": len(expected_chunks),
        },
    )


def build_consistency_report(
    jump_result: SearchResult,
    reference_result: ReferenceResult,
    catalog: Catalog,
    store: IndexStore,
) -> ConsistencyReport:
    """比对跳跃结果与全量扫描，并在不一致时给出逐主题词诊断。"""
    query = jump_result.query
    jump_set = set(jump_result.hits)
    ref_set = set(reference_result.hits)
    missing = sorted(ref_set - jump_set)
    extra = sorted(jump_set - ref_set)
    diff_docs = sorted(set(missing) | set(extra))
    matches = not diff_docs
    failure_categories = failure_categories_for_docs(catalog, diff_docs, query)

    term_checks: list[dict[str, Any]] = []
    diagnoses: list[TermDiagnosis] = []
    for term in query.terms:
        outcome = jump_result.per_term.get(term)
        ref_count = reference_result.term_filtered_counts.get(term, 0)
        jump_term_count = len(outcome.filtered_ids) if outcome else 0
        term_checks.append(
            {
                "term": term,
                "jump_filtered_count": jump_term_count,
                "reference_filtered_count": ref_count,
                "match": jump_term_count == ref_count,
            }
        )
        if matches:
            diagnoses.append(
                TermDiagnosis(
                    term=term,
                    category=CATEGORY_CONSISTENT,
                    diff_count=0,
                    message="一致",
                )
            )
        else:
            if outcome is None:
                diagnoses.append(
                    TermDiagnosis(
                        term=term,
                        category=CATEGORY_CATALOG,
                        message="跳跃结果中缺少该主题词的检索产物",
                    )
                )
            else:
                diagnoses.append(diagnose_term(catalog, store, query, term, outcome))

    if matches:
        category = CATEGORY_CONSISTENT
    else:
        categories = {diagnosis.category for diagnosis in diagnoses}
        if CATEGORY_DECODE in categories:
            category = CATEGORY_DECODE
        elif CATEGORY_INDEX_CORRUPT in categories or CATEGORY_JUMP_RANGE in categories:
            category = CATEGORY_JUMP_RANGE
        elif CATEGORY_CATALOG in categories:
            category = CATEGORY_CATALOG
        else:
            category = "mismatch_unclassified"

    return ConsistencyReport(
        query_id=jump_result.query_id,
        matches=matches,
        jump_count=len(jump_result.hits),
        reference_count=len(reference_result.hits),
        missing_in_jump=missing,
        extra_in_jump=extra,
        diff_docs=diff_docs,
        diff_count=len(diff_docs),
        first_diff_doc=diff_docs[0] if diff_docs else None,
        category=category,
        diagnoses=diagnoses,
        failure_categories=failure_categories,
        term_checks=term_checks,
    )


def evaluate_query(catalog: Catalog, store: IndexStore, query: SearchQuery) -> tuple[SearchResult, ReferenceResult, ConsistencyReport]:
    """执行跳跃检索 + 独立全量扫描 + 一致性报告（不写账目）。"""
    jump_result = run_jump_search(catalog, store, query)
    reference_result = full_scan(catalog, query)
    report = build_consistency_report(jump_result, reference_result, catalog, store)
    return jump_result, reference_result, report
