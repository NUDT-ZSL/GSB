"""检索编排：跳跃检索 + 全量对照 + 回退决策 + 访问账目落账。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .catalog import Catalog
from .consistency import ConsistencyReport, build_consistency_report
from .index import IndexStore
from .ledger import AccessLedger
from .query import SearchQuery
from .reference import ReferenceResult, full_scan
from .search import SearchResult, run_jump_search


@dataclass
class PipelineOutcome:
    query: SearchQuery
    jump: SearchResult
    reference: ReferenceResult
    report: ConsistencyReport
    ledger_entry: dict[str, Any]
    final_hits: list[int]
    fallback: bool
    fallback_reason: str | None = None


def build_ledger_entry(
    query: SearchQuery,
    jump: SearchResult,
    reference: ReferenceResult,
    report: ConsistencyReport,
    *,
    fallback: bool,
    fallback_reason: str | None,
    index_dir: str | None,
    catalog_sha256: str | None,
) -> dict[str, Any]:
    counts = jump.block_counts()
    totals = jump.byte_totals()
    return {
        "query_id": query.query_id,
        "query": query.to_ledger_dict(),
        "terms": list(query.terms),
        "year_window": [query.year_from, query.year_to],
        "levels": list(query.levels),
        "combine": query.combine,
        "doc_window": [query.doc_from, query.doc_to],
        "jump_window": jump.jump_window.as_list(),
        "jump_window_source": jump.jump_window.source,
        "jump_hit_count": len(jump.hits),
        "jump_hit_doc_ids": list(jump.hits),
        "reference_hit_count": len(reference.hits),
        "reference_hit_doc_ids": list(reference.hits),
        "delivered_hit_count": len(jump.hits) if not fallback else len(reference.hits),
        "delivered_hit_doc_ids": list(jump.hits) if not fallback else list(reference.hits),
        "hit_count": len(jump.hits) if not fallback else len(reference.hits),
        "blocks_read": [block.to_dict() for block in jump.all_blocks_read()],
        "block_counts": counts,
        "compressed_bytes_read": totals["compressed_bytes_read"],
        "decompressed_raw_bytes": totals["decompressed_raw_bytes"],
        "skipped_blocks": [block.to_dict() for block in jump.all_skipped()],
        "skipped_block_count": counts["skipped_blocks"],
        "term_outcomes": {term: outcome.to_ledger_dict() for term, outcome in jump.per_term.items()},
        "fallback": fallback,
        "fallback_reason": fallback_reason,
        "consistency": report.to_dict(),
        "index_dir": index_dir,
        "catalog_sha256": catalog_sha256,
    }


def execute_and_record(
    catalog: Catalog,
    store: IndexStore,
    query: SearchQuery,
    ledger: AccessLedger | None = None,
    *,
    allow_fallback: bool = True,
    index_dir: str | Path | None = None,
) -> PipelineOutcome:
    """执行一次完整检索并（可选）持久化访问账目。

    一致性不一致且允许回退时，交付结果改用全量扫描答案，并在账目中标记
    ``fallback=True`` 与根因类别；跳跃路径的全部账目与诊断仍原样保留。
    """
    jump = run_jump_search(catalog, store, query)
    reference = full_scan(catalog, query)
    report = build_consistency_report(jump, reference, catalog, store)

    fallback = False
    fallback_reason: str | None = None
    final_hits = list(jump.hits)
    if not report.matches and allow_fallback:
        fallback = True
        fallback_reason = report.category
        final_hits = list(reference.hits)

    entry = build_ledger_entry(
        query,
        jump,
        reference,
        report,
        fallback=fallback,
        fallback_reason=fallback_reason,
        index_dir=str(index_dir) if index_dir is not None else (str(store.index_dir) if store.index_dir else None),
        catalog_sha256=catalog.sha256,
    )
    if ledger is not None:
        entry = ledger.append(entry)

    return PipelineOutcome(
        query=query,
        jump=jump,
        reference=reference,
        report=report,
        ledger_entry=entry,
        final_hits=final_hits,
        fallback=fallback,
        fallback_reason=fallback_reason,
    )
