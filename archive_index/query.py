"""检索查询模型与跳跃窗口解析（业务要求 4）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import QueryError
from .model import Catalog, normalize_levels

COMBINE_INTERSECT = "intersect"
COMBINE_UNION = "union"
COMBINE_MODES = (COMBINE_INTERSECT, COMBINE_UNION)

WINDOW_EXPLICIT = "explicit_doc_range"
WINDOW_YEAR_DERIVED = "year_derived_envelope"
WINDOW_NONE = "none"
WINDOW_YEAR_EMPTY = "year_window_no_records"


@dataclass(frozen=True)
class SearchQuery:
    """一次开放审核检索。

    - ``terms``：查询主题词（一个或多个）；
    - ``year_from/year_to``：开放年份闭区间；
    - ``levels``：允许混入结果的密级规范键集合（默认仅 public）；
    - ``combine``：多主题词命中文档集合的合并方式；
    - ``doc_from/doc_to``：可选的档案号数值区间，直接驱动跳跃表；
      缺省时由年份窗口经目录档案号包络推导跳跃窗口。
    """

    terms: tuple[str, ...]
    year_from: int | None = None
    year_to: int | None = None
    levels: tuple[str, ...] = ("public",)
    combine: str = COMBINE_INTERSECT
    doc_from: int | None = None
    doc_to: int | None = None
    query_id: str | None = None

    def __post_init__(self) -> None:
        terms = tuple(dict.fromkeys(str(term).strip() for term in self.terms if str(term).strip()))
        if not terms:
            raise QueryError("查询至少需要一个主题词")
        object.__setattr__(self, "terms", terms)
        if self.year_from is not None and self.year_to is not None and self.year_from > self.year_to:
            raise QueryError(f"年份窗口倒挂: {self.year_from} > {self.year_to}")
        if self.doc_from is not None and self.doc_to is not None and self.doc_from > self.doc_to:
            raise QueryError(f"档案号区间倒挂: {self.doc_from} > {self.doc_to}")
        if self.combine not in COMBINE_MODES:
            raise QueryError(f"未知集合合并方式: {self.combine}")
        levels = normalize_levels(self.levels)
        object.__setattr__(self, "levels", levels)

    @classmethod
    def create(
        cls,
        terms: str | list[str] | tuple[str, ...],
        *,
        year_from: int | None = None,
        year_to: int | None = None,
        levels: str | list[str] | tuple[str, ...] | None = None,
        combine: str = COMBINE_INTERSECT,
        doc_from: int | None = None,
        doc_to: int | None = None,
        query_id: str | None = None,
    ) -> "SearchQuery":
        if isinstance(terms, str):
            term_tuple = tuple(part.strip() for part in terms.replace("，", ",").split(",") if part.strip())
        else:
            term_tuple = tuple(terms)
        if isinstance(levels, str):
            level_tuple = tuple(part.strip() for part in levels.replace("，", ",").split(",") if part.strip())
        elif levels is None:
            level_tuple = ("public",)
        else:
            level_tuple = tuple(levels)
        return cls(
            terms=term_tuple,
            year_from=year_from,
            year_to=year_to,
            levels=level_tuple,
            combine=combine,
            doc_from=doc_from,
            doc_to=doc_to,
            query_id=query_id,
        )

    def to_ledger_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "terms": list(self.terms),
            "year_window": [self.year_from, self.year_to],
            "levels": list(self.levels),
            "combine": self.combine,
            "doc_window": [self.doc_from, self.doc_to],
        }


@dataclass(frozen=True)
class JumpWindow:
    lo: int | None
    hi: int | None
    source: str

    def as_list(self) -> list[int | None]:
        return [self.lo, self.hi]


def resolve_jump_window(query: SearchQuery, catalog: Catalog) -> JumpWindow:
    """决定跳跃表使用的档案号窗口。

    显式档案号区间优先；否则把开放年份窗口映射为目录中该年份范围内档案号
    的保守包络（只可能多取块，不会漏块）；两者都没有时全块候选。
    """
    if query.doc_from is not None or query.doc_to is not None:
        return JumpWindow(query.doc_from, query.doc_to, WINDOW_EXPLICIT)
    if query.year_from is not None or query.year_to is not None:
        envelope = catalog.year_doc_envelope(query.year_from, query.year_to)
        if envelope is None:
            return JumpWindow(None, None, WINDOW_YEAR_EMPTY)
        return JumpWindow(envelope[0], envelope[1], WINDOW_YEAR_DERIVED)
    return JumpWindow(None, None, WINDOW_NONE)


def block_overlaps_window(doc_min: int, doc_max: int, window: JumpWindow) -> bool:
    """块与跳跃窗口是否有交集（候选块判定）。"""
    if window.lo is not None and doc_max < window.lo:
        return False
    if window.hi is not None and doc_min > window.hi:
        return False
    return True


def skip_reason(doc_min: int, doc_max: int, window: JumpWindow) -> str | None:
    """块被跳过的方向原因；候选块返回 None。"""
    if window.lo is not None and doc_max < window.lo:
        return "before_window"
    if window.hi is not None and doc_min > window.hi:
        return "after_window"
    return None
