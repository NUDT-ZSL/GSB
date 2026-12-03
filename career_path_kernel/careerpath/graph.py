"""技能依赖图：环路检测、环路成员输出、确定性破环与拓扑工具。

边方向约定：``prerequisite -> successor``，即箭头表示“先学前置，再学后继”。

破环策略（可配置 ``config.cycle_policy``）：
- ``break``：循环删除“当前位于环上、来源信任度最低（同源按边 id 排序）”的边，
  直到得到 DAG；被删边与所属环路成员全部记录，供研究员复核。
  若环上所有边都标记为 ``locked``（不可删除），则按不可破环报错。
- ``error``：发现任何环立即抛 ``CycleUnbreakableError``（用于严格样本/验收异常）。
"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field

from .config import Config
from .errors import CycleUnbreakableError
from .model import DepEdge

sys.setrecursionlimit(10000)


@dataclass
class CycleInfo:
    members: list[str]
    edge_ids: list[str]
    edges: list[dict]

    def to_dict(self) -> dict:
        return {"members": list(self.members), "edge_ids": list(self.edge_ids), "edges": self.edges}


@dataclass
class BrokenEdge:
    edge_id: str
    prerequisite: str
    successor: str
    source: str
    trust: int
    cycle_members: list[str]
    rule: str
    reason: str

    def to_dict(self) -> dict:
        return {
            "edge_id": self.edge_id,
            "prerequisite": self.prerequisite,
            "successor": self.successor,
            "source": self.source,
            "trust": self.trust,
            "cycle_members": list(self.cycle_members),
            "rule": self.rule,
            "reason": self.reason,
        }


class DependencyGraph:
    """有向依赖图的只读视图（可只包含破环后的活跃边）。"""

    def __init__(self, nodes: list[str], edges: list[DepEdge], active_ids: set[str] | None = None):
        self.nodes: list[str] = list(nodes)
        self.node_set: set[str] = set(nodes)
        self.edge_map: dict[str, DepEdge] = {e.id: e for e in edges}
        self.active_ids: set[str] = set(self.edge_map) if active_ids is None else set(active_ids)
        self.out: dict[str, list[str]] = {n: [] for n in nodes}
        self.inn: dict[str, list[str]] = {n: [] for n in nodes}
        self.pair_edges: dict[tuple[str, str], list[DepEdge]] = {}
        for edge in edges:
            if edge.id not in self.active_ids:
                continue
            self.out.setdefault(edge.prerequisite, []).append(edge.successor)
            self.inn.setdefault(edge.successor, []).append(edge.prerequisite)
            self.pair_edges.setdefault((edge.prerequisite, edge.successor), []).append(edge)
        for n in self.out:
            self.out[n].sort()
        for n in self.inn:
            self.inn[n].sort()

    @property
    def active_edges(self) -> list[DepEdge]:
        return [self.edge_map[eid] for eid in sorted(self.active_ids)]

    def is_dag(self) -> bool:
        return len(self.topological_order()) == len(self.nodes)

    def topological_order(self, nodes: list[str] | None = None) -> list[str]:
        """Kahn 拓扑排序；同层按技能 id 字典序保证确定性。"""
        target = list(self.nodes if nodes is None else nodes)
        target_set = set(target)
        indeg = {n: 0 for n in target}
        for u in target:
            for v in self.out.get(u, []):
                if v in target_set:
                    indeg[v] += 1
        ready = sorted(n for n in target if indeg[n] == 0)
        order: list[str] = []
        while ready:
            u = ready.pop(0)
            order.append(u)
            for v in self.out.get(u, []):
                if v not in target_set:
                    continue
                indeg[v] -= 1
                if indeg[v] == 0:
                    ready.append(v)
                    ready.sort()
        return order

    def prerequisites(self, skill: str) -> list[str]:
        """直接前置技能（已按 id 排序）。"""
        return list(self.inn.get(skill, []))

    def ancestor_closure(self, skill: str) -> set[str]:
        """传递前置闭包（不含自身）。"""
        seen: set[str] = set()
        stack = list(self.inn.get(skill, []))
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(self.inn.get(cur, []))
        return seen

    def ancestor_closure_many(self, skills) -> set[str]:
        seen: set[str] = set()
        for skill in skills:
            seen |= self.ancestor_closure(skill)
        return seen

    def descendants(self, skill: str) -> set[str]:
        seen: set[str] = set()
        stack = list(self.out.get(skill, []))
        while stack:
            cur = stack.pop()
            if cur in seen:
                continue
            seen.add(cur)
            stack.extend(self.out.get(cur, []))
        return seen


@dataclass
class GraphBuildResult:
    original: DependencyGraph
    dag: DependencyGraph
    cycles: list[CycleInfo] = field(default_factory=list)
    broken_edges: list[BrokenEdge] = field(default_factory=list)
    cycle_policy: str = "break"

    @property
    def was_broken(self) -> bool:
        return bool(self.broken_edges)

    def to_dict(self) -> dict:
        return {
            "cycle_policy": self.cycle_policy,
            "cycle_count": len(self.cycles),
            "cycles": [c.to_dict() for c in self.cycles],
            "broken_edges": [b.to_dict() for b in self.broken_edges],
            "dag_edge_ids": sorted(self.dag.active_ids),
            "dag_edge_count": len(self.dag.active_ids),
        }


def _tarjan_scc(graph: DependencyGraph) -> list[list[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    sccs: list[list[str]] = []
    counter = 0

    def strongconnect(v: str) -> None:
        nonlocal counter
        index[v] = counter
        low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in graph.out.get(v, []):
            if w not in index:
                strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp: list[str] = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    for node in graph.nodes:
        if node not in index:
            strongconnect(node)
    return sccs


def _edge_between(graph: DependencyGraph, u: str, v: str) -> DepEdge | None:
    edges = graph.pair_edges.get((u, v), [])
    return edges[0] if edges else None


def enumerate_cycles(graph: DependencyGraph) -> list[CycleInfo]:
    """枚举全部初等有向环；每个环以字典序最小成员为起点，避免重复。"""
    cycles: list[CycleInfo] = []
    cyclic_nodes: set[str] = set()
    for comp in _tarjan_scc(graph):
        if len(comp) > 1:
            cyclic_nodes.update(comp)
        elif len(comp) == 1:
            node = comp[0]
            if node in graph.out.get(node, []):
                cyclic_nodes.add(node)

    for start in sorted(cyclic_nodes):
        def dfs(cur: str, path: list[str]) -> None:
            for nxt in graph.out.get(cur, []):
                if nxt == start and len(path) >= 1:
                    members = list(path)
                    edge_ids: list[str] = []
                    edge_dicts: list[dict] = []
                    ok = True
                    for a, b in zip(members, members[1:] + [start]):
                        edge = _edge_between(graph, a, b)
                        if edge is None:
                            ok = False
                            break
                        edge_ids.append(edge.id)
                        edge_dicts.append({
                            "edge_id": edge.id,
                            "prerequisite": edge.prerequisite,
                            "successor": edge.successor,
                            "source": edge.source,
                        })
                    if ok:
                        cycles.append(CycleInfo(members=members, edge_ids=edge_ids, edges=edge_dicts))
                elif nxt in cyclic_nodes and nxt not in path and nxt >= start:
                    path.append(nxt)
                    dfs(nxt, path)
                    path.pop()

        dfs(start, [start])

    # 去重（相同成员集合 + 相同边集合）并按成员排序输出
    seen: set[tuple[str, ...]] = set()
    unique: list[CycleInfo] = []
    for cycle in cycles:
        key = tuple(cycle.edge_ids)
        if key in seen:
            continue
        seen.add(key)
        unique.append(cycle)
    unique.sort(key=lambda c: (c.members, c.edge_ids))
    return unique


def build_graph(skills: list[str], edges: list[DepEdge], config: Config) -> GraphBuildResult:
    """构建原图、检测环，并按策略产出破环后的 DAG。"""
    original = DependencyGraph(skills, edges)
    cycles = enumerate_cycles(original)

    if not cycles:
        return GraphBuildResult(original=original, dag=original, cycles=[], broken_edges=[],
                               cycle_policy=config.cycle_policy)

    if config.cycle_policy == "error":
        raise CycleUnbreakableError(
            f"技能依赖图检测到 {len(cycles)} 个环，且配置 cycle_policy=error（严格模式），"
            f"判定为不可打破；未生成路径结果。",
            {
                "cycle_policy": config.cycle_policy,
                "cycles": [c.to_dict() for c in cycles],
                "hint": "将样本 config.json 的 cycle_policy 改为 break，或移除/标记环边后重试。",
            },
        )

    active = {e.id for e in edges}
    broken: list[BrokenEdge] = []
    current_cycles = cycles
    guard = 0
    while current_cycles:
        guard += 1
        if guard > len(edges) + 2:
            raise CycleUnbreakableError("破环迭代超出边数上限，图结构异常。",
                                        {"cycles": [c.to_dict() for c in current_cycles]})
        cycle_edge_ids = {eid for cycle in current_cycles for eid in cycle.edge_ids}
        candidates = [original.edge_map[eid] for eid in cycle_edge_ids if eid in active]
        removable = [e for e in candidates if not getattr(e, "locked", False)]
        if not removable:
            raise CycleUnbreakableError(
                "环上的依赖边均被标记为 locked（不可删除），无法自动打破环路。",
                {"cycles": [c.to_dict() for c in current_cycles],
                 "locked_edge_ids": sorted(cycle_edge_ids)},
            )
        chosen = sorted(
            removable,
            key=lambda e: (config.trust_of(e.source), e.id),
        )[0]
        involved = [c for c in current_cycles if chosen.id in c.edge_ids]
        member_union = sorted({m for c in involved for m in c.members})
        active.discard(chosen.id)
        trust = config.trust_of(chosen.source)
        reason = (
            f"环 {member_union} 上的边中，{chosen.id}（{chosen.prerequisite}→{chosen.successor}，"
            f"来源 {chosen.source}，信任度 {trust}）信任度最低，按确定性破环规则移除该边；"
            f"原边保留在数据库 dependency_edges 中，仅在路径生成使用的 DAG 中停用。"
        )
        broken.append(BrokenEdge(
            edge_id=chosen.id, prerequisite=chosen.prerequisite, successor=chosen.successor,
            source=chosen.source, trust=trust, cycle_members=member_union,
            rule="min_source_trust_then_edge_id", reason=reason,
        ))
        dag_view = DependencyGraph(skills, edges, active_ids=active)
        current_cycles = enumerate_cycles(dag_view)

    dag = DependencyGraph(skills, edges, active_ids=active)
    return GraphBuildResult(original=original, dag=dag, cycles=cycles, broken_edges=broken,
                            cycle_policy=config.cycle_policy)
