"""主题覆盖统计与未覆盖主题缺口归因。

覆盖情况基于重排结果逐项统计；缺口归因在全量目录上复核，区分：

* ``resource_shortage`` 资源不足：目录内不存在满足硬约束且匹配该主题的资源；
* ``ranking_squeeze``  排序挤压：目录内存在匹配资源，但无一进入推荐列表。

每个未覆盖主题均输出匹配资源计数、最高基础分等可复核证据与补足方向。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .data_gen import Resource
from .demand_parser import ParsedDemand
from .recall import (
    Candidate,
    ROUTE_EXACT,
    ROUTE_SYNONYM,
    apply_hard_constraints,
    supported_demand_themes,
)
from .rerank import RankedItem

RESOURCE_SHORTAGE = "resource_shortage"
RANKING_SQUEEZE = "ranking_squeeze"

CAUSE_LABELS = {
    RESOURCE_SHORTAGE: "资源不足",
    RANKING_SQUEEZE: "排序挤压",
}


@dataclass
class ThemeCoverage:
    theme: str
    covered: bool
    resource_ids: tuple[str, ...]
    ranks: tuple[int, ...]


@dataclass
class GapReason:
    theme: str
    cause: str
    eligible_match_count: int
    out_of_constraint_count: int
    max_base_score: float | None
    top_resource_id: str | None
    routes_seen: tuple[str, ...]
    suggestion: str


@dataclass
class CoverageReport:
    site_id: str
    demand_themes: tuple[str, ...]
    coverage: list[ThemeCoverage]
    gaps: list[GapReason]
    covered_theme_count: int = field(init=False)
    uncovered_theme_count: int = field(init=False)

    def __post_init__(self) -> None:
        self.covered_theme_count = sum(1 for item in self.coverage if item.covered)
        self.uncovered_theme_count = len(self.coverage) - self.covered_theme_count

    def coverage_rows(self) -> list[dict]:
        rows = []
        for item in self.coverage:
            rows.append(
                {
                    "theme": item.theme,
                    "covered": int(item.covered),
                    "resource_ids": "|".join(item.resource_ids),
                    "ranks": "|".join(str(rank) for rank in item.ranks),
                }
            )
        return rows

    def gap_rows(self) -> list[dict]:
        rows = []
        for gap in self.gaps:
            rows.append(
                {
                    "theme": gap.theme,
                    "cause": gap.cause,
                    "cause_label": CAUSE_LABELS[gap.cause],
                    "eligible_match_count": gap.eligible_match_count,
                    "out_of_constraint_count": gap.out_of_constraint_count,
                    "max_base_score": (
                        None if gap.max_base_score is None else round(gap.max_base_score, 4)
                    ),
                    "top_resource_id": gap.top_resource_id,
                    "routes_seen": "|".join(gap.routes_seen),
                    "suggestion": gap.suggestion,
                }
            )
        return rows


def build_coverage(
    demand: ParsedDemand,
    ranked: list[RankedItem],
) -> list[ThemeCoverage]:
    """按需求主题统计已推荐资源标识与位次，零覆盖主题显式标出。"""
    result: list[ThemeCoverage] = []
    for theme in demand.themes:
        resource_ids: list[str] = []
        ranks: list[int] = []
        for item in ranked:
            if theme in item.newly_covered_themes:
                resource_ids.append(item.resource_id)
                ranks.append(item.rank)
        result.append(
            ThemeCoverage(
                theme=theme,
                covered=bool(resource_ids),
                resource_ids=tuple(resource_ids),
                ranks=tuple(ranks),
            )
        )
    return result


def _catalog_matches(
    theme: str,
    demand: ParsedDemand,
    resources: list[Resource],
) -> tuple[list[Resource], list[Resource], set[str]]:
    """在全量目录复核某主题的匹配资源，区分是否满足硬约束。"""
    eligible: list[Resource] = []
    blocked: list[Resource] = []
    routes: set[str] = set()

    for resource in resources:
        tag_set = set(resource.themes)
        matched = False
        if theme in tag_set:
            matched = True
            routes.add(ROUTE_EXACT)
        else:
            from .config import SYNONYM_GROUPS

            for members in SYNONYM_GROUPS.values():
                if theme in members and any(other in tag_set for other in members if other != theme):
                    matched = True
                    routes.add(ROUTE_SYNONYM)
                    break
        if not matched:
            continue

        passed, _ = apply_hard_constraints(resource, demand.hard_constraints)
        if passed:
            eligible.append(resource)
        else:
            blocked.append(resource)
    return eligible, blocked, routes


def _suggest(theme: str, cause: str, blocked_count: int) -> str:
    if cause == RESOURCE_SHORTAGE and blocked_count > 0:
        return (
            f"主题 {theme} 无满足地区/服务对象硬约束的资源，但目录中有 {blocked_count} 个"
            "匹配资源被硬约束拦截，建议放宽行政层级或补充适配服务对象后重新召回。"
        )
    if cause == RESOURCE_SHORTAGE:
        return (
            f"目录内缺少主题 {theme} 的任何资源，建议新增该主题资源入库，"
            "或在同义主题组中登记可承接的近义资源。"
        )
    return (
        f"主题 {theme} 在目录中存在匹配资源但未进入推荐列表，建议调高覆盖约束权重或"
        "增大 top_k，必要时对该主题设置保底名额。"
    )


def attribute_gaps(
    demand: ParsedDemand,
    coverage: list[ThemeCoverage],
    resources: list[Resource],
) -> list[GapReason]:
    """对每个零覆盖主题给出资源不足 / 排序挤压判定与证据。"""
    gaps: list[GapReason] = []
    for item in coverage:
        if item.covered:
            continue
        eligible, blocked, routes = _catalog_matches(item.theme, demand, resources)

        if eligible:
            top = max(eligible, key=lambda resource: resource.base_score)
            cause = RANKING_SQUEEZE
            max_score: float | None = top.base_score
            top_id: str | None = top.resource_id
        else:
            cause = RESOURCE_SHORTAGE
            max_score = None
            top_id = None

        gaps.append(
            GapReason(
                theme=item.theme,
                cause=cause,
                eligible_match_count=len(eligible),
                out_of_constraint_count=len(blocked),
                max_base_score=max_score,
                top_resource_id=top_id,
                routes_seen=tuple(sorted(routes)),
                suggestion=_suggest(item.theme, cause, len(blocked)),
            )
        )
    return gaps


def build_report(
    demand: ParsedDemand,
    ranked: list[RankedItem],
    resources: list[Resource],
) -> CoverageReport:
    """组装覆盖清单与缺口归因报告。"""
    coverage = build_coverage(demand, ranked)
    gaps = attribute_gaps(demand, coverage, resources)
    return CoverageReport(
        site_id=demand.site_id,
        demand_themes=demand.themes,
        coverage=coverage,
        gaps=gaps,
    )


def candidate_theme_coverage_matrix(
    candidates: list[Candidate], demand: ParsedDemand
) -> list[list[int]]:
    """便于人工复核的候选-主题 0/1 矩阵（与 rerank 中的 NumPy 矩阵同源）。"""
    rows = []
    for candidate in candidates:
        supported = supported_demand_themes(candidate)
        rows.append([1 if theme in supported else 0 for theme in demand.themes])
    return rows
