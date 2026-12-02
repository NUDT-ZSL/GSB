"""条件依赖图：节点为机关/线索/事件，边为条件引用、前置与授予关系。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .conditions import walk_refs
from .model import Project


@dataclass
class Edge:
    edge_id: str
    source: str
    target: str
    kind: str
    owner: str | None = None
    rule: str | None = None
    path: str | None = None
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "edge_id": self.edge_id,
            "source": self.source,
            "target": self.target,
            "kind": self.kind,
            "owner": self.owner,
            "rule": self.rule,
            "path": self.path,
            "detail": self.detail,
        }


class DependencyGraph:
    def __init__(self, edges: list[Edge]):
        self.edges = edges
        self.edge_by_id: dict[str, Edge] = {}
        self.out: dict[str, list[str]] = {}
        self.inn: dict[str, list[str]] = {}
        for edge in edges:
            self.edge_by_id[edge.edge_id] = edge
            self.out.setdefault(edge.source, []).append(edge.target)
            self.inn.setdefault(edge.target, []).append(edge.source)

        for key in self.out:
            self.out[key] = sorted(set(self.out[key]))
        for key in self.inn:
            self.inn[key] = sorted(set(self.inn[key]))

    def edges_from(self, node: str, kind: str | None = None) -> list[Edge]:
        return [e for e in self.edges if e.source == node and (kind is None or e.kind == kind)]

    def edges_to(self, node: str, kind: str | None = None) -> list[Edge]:
        return [e for e in self.edges if e.target == node and (kind is None or e.kind == kind)]

    def trigger_edges(self, mech_id: str, rule: str = "trigger") -> list[Edge]:
        return [e for e in self.edges if e.owner == mech_id and e.rule == rule]

    def forward_closure(self, seeds: list[str]) -> set[str]:
        """沿 source -> target 方向求可达闭包（含种子）。"""
        seen: set[str] = set()
        stack = list(seeds)
        while stack:
            node = stack.pop()
            if node in seen:
                continue
            seen.add(node)
            stack.extend(self.out.get(node, []))
        return seen

    def to_record(self) -> dict[str, Any]:
        return {"edges": [e.to_dict() for e in sorted(self.edges, key=lambda e: e.edge_id)]}


def build_graph(project: Project) -> DependencyGraph:
    edges: list[Edge] = []

    # 线索前置边：前置线索 -> 拥有该前置的线索
    for clue in project.clues:
        cid = clue["id"]
        for prereq in clue.get("prerequisites", []) or []:
            edges.append(Edge(
                edge_id=f"{cid}::prereq::{prereq}",
                source=prereq, target=cid, kind="clue_prereq",
                owner=cid, rule="clue_prereq",
                detail={"prerequisite": prereq},
            ))

    # 事件授予线索边
    for event in project.events:
        clue = event.get("clue")
        if clue:
            edges.append(Edge(
                edge_id=f"{event['id']}::event_grant::{clue}",
                source=event["id"], target=clue, kind="event_grant",
                owner=event["id"], rule="event",
                detail={"event_type": event.get("type"), "step": event.get("step")},
            ))

    # 机关条件引用边 + 授予边
    for mech in project.mechanisms:
        mid = mech["id"]
        for rule_name, cond in (("trigger", mech.get("trigger")),
                                 ("reset", mech.get("reset", {}).get("when") if isinstance(mech.get("reset"), dict) else None)):
            if not isinstance(cond, dict):
                continue
            for path, leaf, node_path in walk_refs(cond):
                if leaf.get("op") == "mech":
                    ref = leaf["mech"]
                    edge_id = f"{mid}::{rule_name}::{path}"
                    edges.append(Edge(
                        edge_id=edge_id, source=ref, target=mid, kind="mech_state",
                        owner=mid, rule=rule_name, path=path,
                        detail={"states": list(leaf.get("states", [])), "condition": leaf},
                    ))
                elif leaf.get("op") == "clue":
                    ref = leaf["clue"]
                    edge_id = f"{mid}::{rule_name}::{path}"
                    edges.append(Edge(
                        edge_id=edge_id, source=ref, target=mid, kind="clue_held",
                        owner=mid, rule=rule_name, path=path,
                        detail={"held": bool(leaf.get("held", True)), "condition": leaf},
                    ))
                elif leaf.get("op") == "scene":
                    ref = leaf["scene"]
                    edge_id = f"{mid}::{rule_name}::{path}"
                    edges.append(Edge(
                        edge_id=edge_id, source=ref, target=mid, kind="scene_ref",
                        owner=mid, rule=rule_name, path=path,
                        detail={"scene": ref, "condition": leaf},
                    ))
        for clue_id in mech.get("grants", []) or []:
            edges.append(Edge(
                edge_id=f"{mid}::grants::{clue_id}",
                source=mid, target=clue_id, kind="grant",
                owner=mid, rule="grants",
                detail={"clue": clue_id},
            ))

    return DependencyGraph(edges)


def coverage_sets(project: Project, closure_nodes: set[str]) -> tuple[list[str], list[str]]:
    mech_ids = set(project.mech_map)
    clue_ids = set(project.clue_map)
    mechanisms = sorted(n for n in closure_nodes if n in mech_ids)
    clues = sorted(n for n in closure_nodes if n in clue_ids)
    return mechanisms, clues


def compute_adjustment_coverage(
    old_project: Project,
    new_project: Project,
    changed_nodes: list[tuple[str, str]],
) -> tuple[list[str], list[str], set[str]]:
    """调整影响面：在新旧图的并集上从变更节点求前向闭包。

    并集保证删除/改写条件边后，旧图中仍受影响的下游节点也被覆盖。
    """
    old_graph = build_graph(old_project)
    new_graph = build_graph(new_project)

    union_out: dict[str, set[str]] = {}
    for graph in (old_graph, new_graph):
        for source, targets in graph.out.items():
            union_out.setdefault(source, set()).update(targets)

    seeds = [node_id for _kind, node_id in changed_nodes]
    seen: set[str] = set()
    stack = list(seeds)
    while stack:
        node = stack.pop()
        if node in seen:
            continue
        seen.add(node)
        stack.extend(union_out.get(node, ()))

    mechanisms, clues = coverage_sets(new_project, seen)
    return mechanisms, clues, seen
