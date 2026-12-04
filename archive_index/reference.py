"""全量解压顺序扫描参考实现（业务要求 5 的独立基准）。

本模块不导入索引 / 压缩 / 跳跃表任何代码，直接遍历解析后的全部合法
档案记录，按与查询相同的业务语义（主题词交/并、开放年份闭区间、
密级允许集合、可选档案号区间）逐条判定，作为跳跃路径的独立对照。

注意：它是“全量顺序扫描目录记录”的参考；索引层的“全量解压”诊断在
``consistency.diagnose_term`` 中另外逐块解码压缩帧并与目录归集序列比对。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .catalog import Catalog
from .model import Record
from .query import COMBINE_INTERSECT, SearchQuery


@dataclass
class ReferenceResult:
    query_id: str
    hits: list[int]
    scanned_records: int
    matched_records: int
    term_filtered_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "hits": list(self.hits),
            "hit_count": len(self.hits),
            "scanned_records": self.scanned_records,
            "matched_records": self.matched_records,
            "term_filtered_counts": dict(self.term_filtered_counts),
        }


def _passes_filters(record: Record, query: SearchQuery) -> bool:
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


def full_scan(catalog: Catalog, query: SearchQuery) -> ReferenceResult:
    """对整份目录做一次独立顺序扫描。"""
    hits: list[int] = []
    term_counts = {term: 0 for term in query.terms}
    for record in catalog.valid_records:
        term_set = record.term_set()
        membership = {term: term in term_set for term in query.terms}
        filters_ok = _passes_filters(record, query)
        if filters_ok:
            for term, present in membership.items():
                if present:
                    term_counts[term] += 1
        if query.combine == COMBINE_INTERSECT:
            term_ok = all(membership.values())
        else:
            term_ok = any(membership.values())
        if term_ok and filters_ok:
            hits.append(record.archive_id)
    return ReferenceResult(
        query_id=query.query_id or "",
        hits=sorted(hits),
        scanned_records=len(catalog.valid_records),
        matched_records=len(hits),
        term_filtered_counts=term_counts,
    )
