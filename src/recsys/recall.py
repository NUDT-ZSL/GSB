"""多路召回：主题精确匹配路 + 同义主题扩展路。

两路结果按资源标识合并，命中依据逐路留痕，供后续重排与复核使用。
召回前先应用需求侧硬约束（行政层级距离、服务对象兼容）。
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .config import RESOURCE_GENERAL_CATEGORY, SYNONYM_GROUPS
from .data_gen import Resource
from .demand_parser import HardConstraints
from .region import (
    UNCOMPARABLE_DISTANCE,
    passes_region_constraint,
    region_distance,
)

ROUTE_EXACT = "exact"
ROUTE_SYNONYM = "synonym"


@dataclass
class RouteEvidence:
    """单路召回命中依据。"""

    route: str
    demand_theme: str
    matched_theme: str


@dataclass
class Candidate:
    """合并后的召回候选，保留每路命中依据。"""

    resource: Resource
    routes: list[RouteEvidence] = field(default_factory=list)
    region_distance: int = UNCOMPARABLE_DISTANCE
    hard_constraint_passed: bool = False

    @property
    def resource_id(self) -> str:
        return self.resource.resource_id

    @property
    def route_names(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(evidence.route for evidence in self.routes))

    def evidence_rows(self) -> list[dict]:
        return [
            {
                "route": evidence.route,
                "demand_theme": evidence.demand_theme,
                "matched_theme": evidence.matched_theme,
            }
            for evidence in self.routes
        ]


def _theme_synonyms(theme: str) -> tuple[str, ...]:
    """返回该规范主题所在同义组中的其他规范主题。"""
    for members in SYNONYM_GROUPS.values():
        if theme in members:
            return tuple(other for other in members if other != theme)
    return ()


def beneficiary_compatible(
    resource_beneficiaries: tuple[str, ...], demand_categories: tuple[str, ...]
) -> bool:
    """资源服务通用，或与需求中任一服务对象类别兼容即通过。"""
    if RESOURCE_GENERAL_CATEGORY in resource_beneficiaries:
        return True
    return any(category in resource_beneficiaries for category in demand_categories)


def apply_hard_constraints(
    resource: Resource, constraints: HardConstraints
) -> tuple[bool, int]:
    """返回（是否通过硬约束, 行政层级距离）。"""
    distance = region_distance(constraints.region, resource.region)
    region_ok = passes_region_constraint(distance, constraints.max_region_distance)
    beneficiary_ok = beneficiary_compatible(
        resource.beneficiaries, constraints.beneficiary_categories
    )
    return region_ok and beneficiary_ok, distance


def recall(demand, resources: list[Resource]) -> list[Candidate]:
    """对单个需求执行多路召回并合并。

    精确路：资源标签与需求主题直接相交；
    扩展路：资源标签命中需求主题所在同义组中的近义规范主题。
    同一资源可被多路、多主题命中，证据全部保留且去重。
    """
    constraints = demand.hard_constraints
    merged: dict[str, Candidate] = {}

    for resource in resources:
        passed, distance = apply_hard_constraints(resource, constraints)
        if not passed:
            continue

        resource_theme_set = set(resource.themes)
        evidences: list[RouteEvidence] = []
        seen: set[tuple[str, str, str]] = set()

        for demand_theme in demand.themes:
            # 精确匹配路
            if demand_theme in resource_theme_set:
                key = (ROUTE_EXACT, demand_theme, demand_theme)
                if key not in seen:
                    seen.add(key)
                    evidences.append(RouteEvidence(*key))

            # 同义主题扩展路（扩展命中的是资源上的近义规范标签）
            for synonym in _theme_synonyms(demand_theme):
                if synonym in resource_theme_set:
                    key = (ROUTE_SYNONYM, demand_theme, synonym)
                    if key not in seen:
                        seen.add(key)
                        evidences.append(RouteEvidence(*key))

        if evidences:
            merged[resource.resource_id] = Candidate(
                resource=resource,
                routes=evidences,
                region_distance=distance,
                hard_constraint_passed=True,
            )

    # 稳定顺序：按资源标识排序，保证固定种子下确定性
    return [merged[key] for key in sorted(merged)]


def exact_demand_themes(candidate: Candidate) -> set[str]:
    """候选通过精确路命中的需求主题集合。"""
    return {
        evidence.demand_theme
        for evidence in candidate.routes
        if evidence.route == ROUTE_EXACT
    }


def supported_demand_themes(candidate: Candidate) -> set[str]:
    """候选能够支撑的全部需求主题（精确 + 扩展）。"""
    return {evidence.demand_theme for evidence in candidate.routes}
