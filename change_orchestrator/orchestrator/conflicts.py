"""同窗口冲突图与三类冲突归因（业务要求 2）。"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from .dependency import ServiceDependencyGraph
from .models import (
    ConflictPair,
    ConflictType,
    PrecedenceEdge,
    PRIMARY_PRIORITY,
    WindowSpec,
    Change,
)
from .resources import ResourceRegistry


@dataclass
class ConflictAnalysis:
    window_id: str
    pairs: list[ConflictPair]
    pair_map: dict[str, ConflictPair]
    adjacency: dict[str, set[str]]
    degrees: dict[str, int]
    components: list[list[str]]
    precedence_edges: list[PrecedenceEdge]
    preds: dict[str, set[str]]
    succs: dict[str, set[str]]
    orientation_conflicts: list[dict[str, Any]] = field(default_factory=list)

    def pair_between(self, a: str, b: str) -> ConflictPair | None:
        return self.pair_map.get(ConflictPair.key(a, b))

    def neighbors(self, change_id: str) -> set[str]:
        return self.adjacency.get(change_id, set())

    def to_dict(self) -> dict[str, Any]:
        return {
            "window_id": self.window_id,
            "conflict_pair_count": len(self.pairs),
            "conflict_pairs": [p.to_dict() for p in self.pairs],
            "conflict_degrees": dict(sorted(self.degrees.items())),
            "connected_components": self.components,
            "precedence_edges": [e.to_dict() for e in self.precedence_edges],
            "orientation_conflicts": self.orientation_conflicts,
        }


def _time_overlap(c1: Change, c2: Change) -> tuple[bool, int]:
    if c1.planned_start_minute is None or c2.planned_start_minute is None:
        return False, 0
    end1 = c1.planned_end_minute or (c1.planned_start_minute + (c1.duration_minutes or 0))
    end2 = c2.planned_end_minute or (c2.planned_start_minute + (c2.duration_minutes or 0))
    overlap = max(0, min(end1, end2) - max(c1.planned_start_minute, c2.planned_start_minute))
    return overlap > 0, overlap


def evaluate_change_pair(
    c1: Change,
    c2: Change,
    window: WindowSpec,
    service_graph: ServiceDependencyGraph,
    resource_registry: ResourceRegistry,
) -> tuple[ConflictPair | None, list[PrecedenceEdge]]:
    """评估同一窗口内的一对变更，返回冲突对（无冲突为 None）与派生偏序边。"""
    if c1.change_id == c2.change_id:
        return None, []
    if c1.window_id != window.window_id or c2.window_id != window.window_id:
        return None, []

    types: list[str] = []
    basis: dict[str, Any] = {}
    precedence: list[PrecedenceEdge] = []
    orientation_votes: dict[tuple[str, str], list[dict[str, Any]]] = {}

    # 类型一：上下游同时变更（依赖关系经传递闭包，含间接链路）
    ud_evidence: list[dict[str, Any]] = []
    for sa in c1.affected_services:
        for sb in c2.affected_services:
            rel = service_graph.relation(sa, sb)
            if rel is None:
                continue
            ud_evidence.append({
                "change_a_service": sa,
                "change_b_service": sb,
                **rel,
            })
            if rel["direction"] == "b_upstream_of_a":
                before, after = c2.change_id, c1.change_id
                up_svc, down_svc = sb, sa
            else:
                before, after = c1.change_id, c2.change_id
                up_svc, down_svc = sa, sb
            vote = (before, after)
            orientation_votes.setdefault(vote, []).append({
                "upstream_service": up_svc,
                "downstream_service": down_svc,
                "dependency_path": rel["path"],
                "indirect": rel["indirect"],
            })
    if ud_evidence:
        types.append(ConflictType.UPSTREAM_DOWNSTREAM.value)
        basis["upstream_downstream"] = ud_evidence

    # 类型二：共享资源同时变更
    res_evidence = resource_registry.overlap_keys(c1.shared_resources, c2.shared_resources)
    if res_evidence:
        types.append(ConflictType.SHARED_RESOURCE.value)
        basis["shared_resource"] = res_evidence
        basis["shared_resource_declarations"] = {
            c1.change_id: {
                "declared": list(c1.shared_resources),
                "field_source": c1.sources.get("shared_resources", "changes.json"),
            },
            c2.change_id: {
                "declared": list(c2.shared_resources),
                "field_source": c2.sources.get("shared_resources", "changes.json"),
            },
        }

    # 类型三：同服务多变更（窗口规则 same_service_mutex）
    if window.rule("same_service_mutex", True):
        common_services = sorted(set(c1.affected_services) & set(c2.affected_services))
        if common_services:
            types.append(ConflictType.SAME_SERVICE.value)
            basis["same_service"] = [{
                "service_id": svc,
                "change_a_service_field": c1.sources.get("affected_services", "changes.json"),
                "change_b_service_field": c2.sources.get("affected_services", "changes.json"),
                "rule": "window.rules.same_service_mutex",
            } for svc in common_services]

    # 显式 order_after 偏序（不依赖冲突类型，可能落在同批内由批内排序满足）
    for target in c1.order_after:
        if target == c2.change_id:
            precedence.append(PrecedenceEdge(
                before=c2.change_id, after=c1.change_id, kind="explicit_order",
                basis={"declared_on": c1.change_id,
                       "field_source": c1.sources.get("order_after", "changes.json"),
                       "declared_value": c1.order_after}))
    for target in c2.order_after:
        if target == c1.change_id:
            precedence.append(PrecedenceEdge(
                before=c1.change_id, after=c2.change_id, kind="explicit_order",
                basis={"declared_on": c2.change_id,
                       "field_source": c2.sources.get("order_after", "changes.json"),
                       "declared_value": c2.order_after}))

    # 依赖偏序：同一对变更若存在方向一致的上下游证据，则生成前驱边
    ud_votes = {k: v for k, v in orientation_votes.items()}
    if len(ud_votes) == 1:
        (before, after), votes = next(iter(ud_votes.items()))
        precedence.append(PrecedenceEdge(
            before=before, after=after, kind="service_dependency",
            basis={"votes": votes,
                   "rule": "upstream_service_change_before_downstream"}))
    elif len(ud_votes) > 1:
        # 方向矛盾：保留冲突边，矛盾写入 basis 与 orientation_conflicts，
        # 交由后续环检测/不可行原因处理。
        basis["orientation_conflict"] = [
            {"before": k[0], "after": k[1], "evidence": v}
            for k, v in ud_votes.items()
        ]

    if not types:
        return None, precedence

    overlap, overlap_minutes = _time_overlap(c1, c2)
    ordered_types = sorted(types, key=lambda t: PRIMARY_PRIORITY[t])
    primary = ordered_types[0]
    pair = ConflictPair(
        pair_key=ConflictPair.key(c1.change_id, c2.change_id),
        change_a=min(c1.change_id, c2.change_id),
        change_b=max(c1.change_id, c2.change_id),
        conflict_types=ordered_types,
        primary_type=primary,
        basis=basis,
        same_window=True,
        time_overlap=overlap,
        overlap_minutes=overlap_minutes,
    )
    return pair, precedence


def build_conflict_analysis(
    changes: list[Change],
    window: WindowSpec,
    service_graph: ServiceDependencyGraph,
    resource_registry: ResourceRegistry,
) -> ConflictAnalysis:
    pairs: list[ConflictPair] = []
    pair_map: dict[str, ConflictPair] = {}
    adjacency: dict[str, set[str]] = {c.change_id: set() for c in changes}
    precedence_edges: list[PrecedenceEdge] = []
    orientation_conflicts: list[dict[str, Any]] = []

    ordered = sorted(changes, key=lambda c: c.change_id)
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            pair, prec = evaluate_change_pair(
                ordered[i], ordered[j], window, service_graph, resource_registry)
            if pair is not None:
                pairs.append(pair)
                pair_map[pair.pair_key] = pair
                adjacency[pair.change_a].add(pair.change_b)
                adjacency[pair.change_b].add(pair.change_a)
                if "orientation_conflict" in pair.basis:
                    orientation_conflicts.append({
                        "pair_key": pair.pair_key,
                        "change_a": pair.change_a,
                        "change_b": pair.change_b,
                        "detail": pair.basis["orientation_conflict"],
                    })
            precedence_edges.extend(prec)

    degrees = {cid: len(neighbors) for cid, neighbors in adjacency.items()}
    components = _connected_components(adjacency)

    preds: dict[str, set[str]] = {c.change_id: set() for c in changes}
    succs: dict[str, set[str]] = {c.change_id: set() for c in changes}
    seen_prec: set[tuple[str, str, str]] = set()
    deduped_prec: list[PrecedenceEdge] = []
    for edge in precedence_edges:
        sig = (edge.before, edge.after, edge.kind)
        if sig in seen_prec:
            continue
        seen_prec.add(sig)
        deduped_prec.append(edge)
        preds.setdefault(edge.after, set()).add(edge.before)
        succs.setdefault(edge.before, set()).add(edge.after)

    return ConflictAnalysis(
        window_id=window.window_id,
        pairs=sorted(pairs, key=lambda p: p.pair_key),
        pair_map=pair_map,
        adjacency=adjacency,
        degrees=degrees,
        components=components,
        precedence_edges=sorted(deduped_prec, key=lambda e: (e.before, e.after, e.kind)),
        preds=preds,
        succs=succs,
        orientation_conflicts=orientation_conflicts,
    )


def _connected_components(adjacency: dict[str, set[str]]) -> list[list[str]]:
    seen: set[str] = set()
    components: list[list[str]] = []
    for start in sorted(adjacency):
        if start in seen:
            continue
        queue = deque([start])
        seen.add(start)
        comp: list[str] = []
        while queue:
            node = queue.popleft()
            comp.append(node)
            for nxt in sorted(adjacency.get(node, ())):
                if nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        components.append(sorted(comp))
    return sorted(components, key=lambda comp: (-len(comp), comp[0]))


def detect_precedence_cycles(
    change_ids: list[str],
    preds: dict[str, set[str]],
    succs: dict[str, set[str]],
) -> list[list[str]]:
    """Kahn 法返回偏序图中所有环上节点（按环分组输出）。"""
    nodes = set(change_ids)
    indegree = {n: len(preds.get(n, set()) & nodes) for n in nodes}
    queue = deque(sorted(n for n, deg in indegree.items() if deg == 0))
    removed: set[str] = set()
    while queue:
        node = queue.popleft()
        removed.add(node)
        for nxt in sorted(succs.get(node, set()) & nodes):
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)
    cyclic = sorted(n for n in nodes if n not in removed)
    if not cyclic:
        return []
    # 在环上节点子图中做简单 DFS，抽取环路径用于依据展示
    cycles: list[list[str]] = []
    remaining = set(cyclic)
    while remaining:
        start = sorted(remaining)[0]
        stack = [(start, [start])]
        found: list[str] | None = None
        while stack:
            cur, path = stack.pop()
            for nxt in sorted(succs.get(cur, set()) & remaining):
                if nxt == start and len(path) >= 2:
                    found = path + [start]
                    break
                if nxt in path:
                    continue
                stack.append((nxt, path + [nxt]))
            if found:
                break
        if found:
            cycles.append(found)
            remaining.difference_update(found[:-1])
        else:
            cycles.append([start])
            remaining.discard(start)
    return cycles
