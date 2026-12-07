"""批次-制品依赖图构建与跨批次循环依赖检测。"""

from __future__ import annotations

from collections import defaultdict
from typing import Dict, List, Set, Tuple

from .model import BatchManifest, CycleInfo, DependencyGraph, DuplicateUpload, Edge


def build_graph(
    manifests: Dict[str, BatchManifest],
    duplicates: List[DuplicateUpload],
    parse_errors: List[str],
) -> DependencyGraph:
    """以批次为节点、以“前置产出 -> 依赖消费”为有向边构建依赖图。

    每条边逐一确认两端批次标识、制品名称与版本声明均存在且可解析；
    找不到任何产出者的依赖不会产生边，它在就绪判定阶段按制品缺失处理。
    """
    producers: Dict[str, List[Tuple[str, object]]] = defaultdict(list)
    for batch_id in sorted(manifests):
        manifest = manifests[batch_id]
        for artifact in manifest.produces:
            producers[artifact.name].append((batch_id, artifact))

    edges: List[Edge] = []
    adjacency: Dict[str, List[str]] = {batch_id: [] for batch_id in manifests}
    predecessors: Dict[str, List[str]] = {batch_id: [] for batch_id in manifests}
    outgoing: Dict[str, List[Edge]] = {batch_id: [] for batch_id in manifests}
    incoming: Dict[str, List[Edge]] = {batch_id: [] for batch_id in manifests}

    for dst in sorted(manifests):
        manifest = manifests[dst]
        for dependency in manifest.depends_on:
            for src, producer_artifact in sorted(producers.get(dependency.artifact, []), key=lambda item: item[0]):
                edge = Edge(
                    src=src,
                    dst=dst,
                    artifact=dependency.artifact,
                    producer_version=producer_artifact.version,
                    required_range=dependency.version_range,
                    satisfies=dependency.version_range.satisfies(producer_artifact.version),
                )
                edges.append(edge)
                adjacency[src].append(dst)
                predecessors[dst].append(src)
                outgoing[src].append(edge)
                incoming[dst].append(edge)

    indegree = {batch_id: len(set(predecessors[batch_id])) for batch_id in manifests}
    for batch_id in adjacency:
        adjacency[batch_id] = sorted(set(adjacency[batch_id]))
        predecessors[batch_id] = sorted(set(predecessors[batch_id]))

    return DependencyGraph(
        batches=dict(manifests),
        edges=edges,
        adjacency=adjacency,
        predecessors=predecessors,
        indegree=indegree,
        outgoing=outgoing,
        incoming=incoming,
        producers=dict(producers),
        duplicates=duplicates,
        parse_errors=list(parse_errors),
    )


def _tarjan_scc(graph: DependencyGraph) -> List[List[str]]:
    """递归 Tarjan 强连通分量，分量按发现顺序返回，节点在分量内按编号升序。"""
    index_counter = 0
    stack: List[str] = []
    on_stack: Set[str] = set()
    indices: Dict[str, int] = {}
    lowlink: Dict[str, int] = {}
    components: List[List[str]] = []

    def strong_connect(node: str) -> None:
        nonlocal index_counter
        indices[node] = index_counter
        lowlink[node] = index_counter
        index_counter += 1
        stack.append(node)
        on_stack.add(node)

        for neighbor in graph.adjacency.get(node, []):
            if neighbor not in indices:
                strong_connect(neighbor)
                lowlink[node] = min(lowlink[node], lowlink[neighbor])
            elif neighbor in on_stack:
                lowlink[node] = min(lowlink[node], indices[neighbor])

        if lowlink[node] == indices[node]:
            component: List[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            components.append(sorted(component))

    for batch_id in sorted(graph.batches):
        if batch_id not in indices:
            strong_connect(batch_id)
    return components


def detect_cycles(graph: DependencyGraph) -> List[CycleInfo]:
    """返回所有循环依赖分量（多节点 SCC 或带自指回边的单节点 SCC）。

    诊断结果标注环上每个批次在哪条依赖边、以哪一侧（src/dst）进入环，
    并汇总分量涉及的制品名称。
    """
    components = _tarjan_scc(graph)
    member_of: Dict[str, Tuple[str, ...]] = {}
    cyclic_components: List[Tuple[str, ...]] = []
    for component in components:
        members = tuple(component)
        if len(members) > 1:
            cyclic_components.append(members)
            for member in members:
                member_of[member] = members

    cycles: List[CycleInfo] = []
    for members in cyclic_components:
        member_set = set(members)
        internal_edges = [
            edge
            for edge in graph.edges
            if edge.src in member_set and edge.dst in member_set
        ]
        artifacts = sorted({edge.artifact for edge in internal_edges})
        entries = _cycle_entries(members, internal_edges)
        cycles.append(
            CycleInfo(
                component=members,
                artifacts=tuple(artifacts),
                self_loop=False,
                entries=tuple(entries),
            )
        )

    for batch_id in sorted(graph.batches):
        self_edges = [edge for edge in graph.outgoing.get(batch_id, []) if edge.dst == batch_id]
        if self_edges:
            artifacts = sorted({edge.artifact for edge in self_edges})
            members = (batch_id,)
            entries = _cycle_entries(members, self_edges)
            cycles.append(
                CycleInfo(
                    component=members,
                    artifacts=tuple(artifacts),
                    self_loop=True,
                    entries=tuple(entries),
                )
            )

    cycles.sort(key=lambda item: item.component)
    return cycles


def _cycle_entries(members: Tuple[str, ...], internal_edges: List[Edge]) -> List[dict]:
    """为分量内每个批次生成入环标注（依赖边与所在侧）。"""
    entries: List[dict] = []
    for batch_id in members:
        as_src = sorted(
            {
                (edge.dst, edge.artifact)
                for edge in internal_edges
                if edge.src == batch_id
            }
        )
        as_dst = sorted(
            {
                (edge.src, edge.artifact)
                for edge in internal_edges
                if edge.dst == batch_id
            }
        )
        entries.append(
            {
                "batch_id": batch_id,
                "enter_as_src": [
                    {"edge": f"{batch_id}->{other}", "artifact": artifact, "side": "src"}
                    for other, artifact in as_src
                ],
                "enter_as_dst": [
                    {"edge": f"{other}->{batch_id}", "artifact": artifact, "side": "dst"}
                    for other, artifact in as_dst
                ],
            }
        )
    return entries


def cyclic_batches(cycles: List[CycleInfo]) -> Set[str]:
    """汇总所有循环依赖批次，这些批次不得进入合并候选。"""
    result: Set[str] = set()
    for cycle in cycles:
        result.update(cycle.component)
    return result
