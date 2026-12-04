"""跳跃访问检索引擎（业务要求 4）。

流程：解析跳跃窗口 -> 跳跃表按块 min/max 排除整块 -> 仅读取候选块帧 ->
差值解码还原文档号 -> 从目录记录取年份/密级做精确过滤 -> 多词集合交/并。

本模块只实现“跳跃路径”，不做全量扫描；与 ``reference.full_scan`` 的
独立对照由 ``consistency`` 模块完成。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from . import accounting as acct
from .catalog import Catalog
from .codec import decode_block_frame
from .errors import BlockDecodeError
from .index import BlockFrame, IndexStore, JumpEntry, TermIndex
from .model import Record
from .query import (
    SearchQuery,
    JumpWindow,
    resolve_jump_window,
    skip_reason,
)


@dataclass
class BlockRead:
    """实际解压的一个候选块账目。"""

    term: str
    term_id: str
    block_index: int
    block_id: str
    offset: int
    comp_bytes: int
    raw_bytes: int
    doc_min: int
    doc_max: int
    doc_count: int
    crc_ok: bool
    decoded_count: int
    error: str | None = None
    decoded_docs: tuple[int, ...] = field(default_factory=tuple, repr=False)

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.__dict__)
        data.pop("decoded_docs", None)
        return data


@dataclass
class SkippedBlock:
    """被跳跃表整块跳过的块及其判定依据（供审核员手算核对）。"""

    term: str
    term_id: str
    block_index: int
    block_id: str
    doc_min: int
    doc_max: int
    offset: int
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return dict(self.__dict__)


@dataclass
class TermSearchOutcome:
    term: str
    total_blocks: int
    window: list[int | None]
    candidate_blocks: list[BlockRead] = field(default_factory=list)
    skipped_blocks: list[SkippedBlock] = field(default_factory=list)
    filtered_ids: list[int] = field(default_factory=list)
    comp_bytes_read: int = 0
    raw_bytes_decompressed: int = 0
    decode_errors: list[dict[str, Any]] = field(default_factory=list)
    layer_warnings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def decompressed_block_count(self) -> int:
        return len(self.candidate_blocks)

    def to_ledger_dict(self) -> dict[str, Any]:
        return {
            "term": self.term,
            "total_blocks": self.total_blocks,
            "decompressed_blocks": self.decompressed_block_count,
            "skipped_blocks": len(self.skipped_blocks),
            "comp_bytes_read": self.comp_bytes_read,
            "decompressed_raw_bytes": self.raw_bytes_decompressed,
            "filtered_hit_count": len(self.filtered_ids),
            "decode_error_count": len(self.decode_errors),
            "layer_warning_count": len(self.layer_warnings),
            "candidate_block_ids": [block.block_id for block in self.candidate_blocks],
            "skipped_block_ranges": [
                {
                    "block_id": block.block_id,
                    "block_index": block.block_index,
                    "doc_min": block.doc_min,
                    "doc_max": block.doc_max,
                    "reason": block.reason,
                }
                for block in self.skipped_blocks
            ],
        }


@dataclass
class SearchResult:
    query: SearchQuery
    query_id: str
    jump_window: JumpWindow
    hits: list[int]
    per_term: dict[str, TermSearchOutcome]
    fatal_errors: list[dict[str, Any]] = field(default_factory=list)

    @property
    def terms(self) -> list[str]:
        return list(self.query.terms)

    def all_blocks_read(self) -> list[BlockRead]:
        rows: list[BlockRead] = []
        for outcome in self.per_term.values():
            rows.extend(outcome.candidate_blocks)
        return rows

    def all_skipped(self) -> list[SkippedBlock]:
        rows: list[SkippedBlock] = []
        for outcome in self.per_term.values():
            rows.extend(outcome.skipped_blocks)
        return rows

    def byte_totals(self) -> dict[str, int]:
        return acct.aggregate_bytes([block.to_dict() for block in self.all_blocks_read()])

    def block_counts(self) -> dict[str, int]:
        total = sum(outcome.total_blocks for outcome in self.per_term.values())
        decompressed = sum(outcome.decompressed_block_count for outcome in self.per_term.values())
        skipped = len(self.all_skipped())
        return {
            "total_blocks": total,
            "decompressed_blocks": decompressed,
            "skipped_blocks": skipped,
            "ratio": acct.decompressed_block_ratio(decompressed, total),
        }

    def to_ledger_dict(self) -> dict[str, Any]:
        totals = self.byte_totals()
        counts = self.block_counts()
        return {
            "query": self.query.to_ledger_dict(),
            "query_id": self.query_id,
            "jump_window": self.jump_window.as_list(),
            "jump_window_source": self.jump_window.source,
            "hit_count": len(self.hits),
            "hit_doc_ids": list(self.hits),
            "block_counts": counts,
            "compressed_bytes_read": totals["compressed_bytes_read"],
            "decompressed_raw_bytes": totals["decompressed_raw_bytes"],
            "blocks_read": [block.to_dict() for block in self.all_blocks_read()],
            "skipped_blocks": [block.to_dict() for block in self.all_skipped()],
            "term_outcomes": {term: outcome.to_ledger_dict() for term, outcome in self.per_term.items()},
            "fatal_errors": list(self.fatal_errors),
        }


def record_matches_query(record: Record, query: SearchQuery) -> bool:
    """开放年份闭区间 + 密级允许集合 + 可选档案号区间的记录级过滤。"""
    if query.year_from is not None and record.open_year < query.year_from:
        return False
    if query.year_to is not None and record.open_year > query.year_to:
        return False
    if record.security not in query.levels:
        return False
    if query.doc_from is not None and record.archive_id < query.doc_from:
        return False
    if query.doc_to is not None and record.archive_id > query.doc_to:
        return False
    return True


class JumpSearchEngine:
    """基于 IndexStore 的跳跃检索引擎（可复用，blob 句柄缓存）。"""

    def __init__(self, catalog: Catalog, store: IndexStore) -> None:
        self.catalog = catalog
        self.store = store

    def close(self) -> None:
        self.store.close()

    def __enter__(self) -> "JumpSearchEngine":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def jump_search(self, query: SearchQuery) -> SearchResult:
        window = resolve_jump_window(query, self.catalog)
        query_id = query.query_id or f"Q-{id(query):x}"
        per_term: dict[str, TermSearchOutcome] = {}
        fatal: list[dict[str, Any]] = []

        for term in query.terms:
            term_index = self.store.terms.get(term)
            if term_index is None:
                per_term[term] = TermSearchOutcome(
                    term=term,
                    total_blocks=0,
                    window=window.as_list(),
                )
                continue
            per_term[term] = self._search_term(term, term_index, query, window)
            fatal.extend(
                {"term": term, **error} for error in per_term[term].decode_errors
            )

        hits = self._combine(query, per_term)
        return SearchResult(
            query=query,
            query_id=query_id,
            jump_window=window,
            hits=hits,
            per_term=per_term,
            fatal_errors=fatal,
        )

    def _search_term(
        self,
        term: str,
        term_index: TermIndex,
        query: SearchQuery,
        window: JumpWindow,
    ) -> TermSearchOutcome:
        outcome = TermSearchOutcome(
            term=term,
            total_blocks=len(term_index.jumps),
            window=window.as_list(),
        )
        decoded_ids: list[int] = []

        for jump in term_index.jumps:
            reason = skip_reason(jump.doc_min, jump.doc_max, window)
            if reason is not None:
                outcome.skipped_blocks.append(
                    SkippedBlock(
                        term=term,
                        term_id=term_index.term_id,
                        block_index=jump.block_index,
                        block_id=jump.block_id,
                        doc_min=jump.doc_min,
                        doc_max=jump.doc_max,
                        offset=jump.offset,
                        reason=reason,
                    )
                )
                continue

            frame = term_index.frames_by_index.get(jump.block_index)
            if frame is None:
                outcome.decode_errors.append(
                    {
                        "block_index": jump.block_index,
                        "block_id": jump.block_id,
                        "error": "跳跃表条目缺少对应压缩帧目录",
                    }
                )
                continue

            self._check_layer_alignment(jump, frame, outcome)
            block_read = self._read_and_decode(term_index, frame, jump, outcome)
            outcome.candidate_blocks.append(block_read)
            outcome.comp_bytes_read += block_read.comp_bytes
            outcome.raw_bytes_decompressed += block_read.raw_bytes
            if block_read.crc_ok:
                decoded_ids.extend(self._filter_decoded(block_read, query))

        outcome.filtered_ids = sorted(set(decoded_ids))
        return outcome

    @staticmethod
    def _check_layer_alignment(jump: JumpEntry, frame: BlockFrame, outcome: TermSearchOutcome) -> None:
        if jump.offset != frame.offset or jump.comp_bytes != frame.comp_bytes:
            outcome.layer_warnings.append(
                {
                    "block_index": jump.block_index,
                    "block_id": jump.block_id,
                    "error": "跳跃表偏移/长度与压缩帧目录不一致",
                    "jump_offset": jump.offset,
                    "frame_offset": frame.offset,
                    "jump_comp_bytes": jump.comp_bytes,
                    "frame_comp_bytes": frame.comp_bytes,
                }
            )

    def _read_and_decode(
        self,
        term_index: TermIndex,
        frame: BlockFrame,
        jump: JumpEntry,
        outcome: TermSearchOutcome,
    ) -> BlockRead:
        block_read = BlockRead(
            term=term_index.term,
            term_id=term_index.term_id,
            block_index=frame.block_index,
            block_id=frame.block_id,
            offset=frame.offset,
            comp_bytes=frame.comp_bytes,
            raw_bytes=frame.raw_bytes,
            doc_min=frame.doc_min,
            doc_max=frame.doc_max,
            doc_count=frame.doc_count,
            crc_ok=False,
            decoded_count=0,
        )
        try:
            frame_bytes = self.store.read_frame(term_index, frame)
            decoded = decode_block_frame(
                frame_bytes,
                expected_count=frame.doc_count,
                expected_raw_crc=frame.raw_crc32,
                expected_frame_crc=frame.frame_crc32,
            )
        except BlockDecodeError as exc:
            block_read.error = exc.message
            outcome.decode_errors.append(
                {
                    "block_index": frame.block_index,
                    "block_id": frame.block_id,
                    "error": exc.message,
                    "details": exc.details,
                }
            )
            return block_read

        block_read.crc_ok = True
        block_read.decoded_count = len(decoded.docs)
        if decoded.docs[0] != jump.doc_min or decoded.docs[-1] != jump.doc_max:
            outcome.layer_warnings.append(
                {
                    "block_index": frame.block_index,
                    "block_id": frame.block_id,
                    "error": "解压边界与跳跃表最大/最小文档号不符（跳跃表可能被篡改）",
                    "jump_bounds": [jump.doc_min, jump.doc_max],
                    "decoded_bounds": [decoded.docs[0], decoded.docs[-1]],
                }
            )
        block_read.decoded_docs = tuple(decoded.docs)
        return block_read

    def _filter_decoded(self, block_read: BlockRead, query: SearchQuery) -> list[int]:
        docs = block_read.decoded_docs
        matched: list[int] = []
        for doc_id in docs:
            record = self.catalog.records.get(doc_id)
            if record is None:
                continue
            if record_matches_query(record, query):
                matched.append(doc_id)
        return matched

    @staticmethod
    def _combine(query: SearchQuery, per_term: dict[str, TermSearchOutcome]) -> list[int]:
        sets = [set(outcome.filtered_ids) for outcome in per_term.values()]
        if query.combine == "union":
            merged: set[int] = set()
            for term_set in sets:
                merged |= term_set
        else:
            if not sets:
                return []
            merged = set(sets[0])
            for term_set in sets[1:]:
                merged &= term_set
        return sorted(merged)


def run_jump_search(catalog: Catalog, store: IndexStore, query: SearchQuery) -> SearchResult:
    """便捷函数：一次性跳跃检索（自动关闭句柄缓存）。"""
    engine = JumpSearchEngine(catalog, store)
    try:
        return engine.jump_search(query)
    finally:
        engine.close()
