"""批次依赖图与补传影响闭包。

依赖传播方向：若批次 A 的产出（链路基线/共享资源）被批次 B 依赖，
则 A 的补传变化沿 A -> B 传播。共享同一资源（衬砌区段、控制点等）
的批次同样进入受影响集合，最后对显式依赖边做传递闭包。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

from .model import ParsedDataset


@dataclass
class AffectInfo:
    batch_uid: str
    reasons: list[str] = field(default_factory=list)
    paths: list[str] = field(default_factory=list)


@dataclass
class ClosureResult:
    roots: list[str]
    updated_resources: list[str]
    members: dict[str, AffectInfo]
    traversed_edges: list[dict[str, str]]

    @property
    def affected_uids(self) -> list[str]:
        return list(self.members.keys())

    def reason_lines(self) -> list[str]:
        lines = []
        for uid, info in self.members.items():
            lines.append(f"{uid} <- {'; '.join(info.reasons)}")
        return lines


def build_resource_index(dataset: ParsedDataset) -> dict[str, set[str]]:
    index: dict[str, set[str]] = {}
    for uid, manifest in dataset.manifests.items():
        for resource in manifest.resource_ids:
            index.setdefault(resource, set()).add(uid)
    for supplement in dataset.supplements:
        resources = set(supplement.updated_resource_ids)
        for item in supplement.items:
            resources.update(item.resource_ids)
        for resource in resources:
            index.setdefault(resource, set()).add(supplement.batch_uid)
    return index


def build_adjacency(dataset: ParsedDataset) -> tuple[dict[str, list[str]], list[dict[str, str]]]:
    adjacency: dict[str, list[str]] = {uid: [] for uid in dataset.manifests}
    edges: list[dict[str, str]] = []

    def add_edge(source: str, target: str, relation: str) -> None:
        if source not in dataset.manifests or target not in dataset.manifests:
            return
        edge = {"from": source, "to": target, "relation": relation}
        if edge not in edges:
            edges.append(edge)
        if target not in adjacency.setdefault(source, []):
            adjacency[source].append(target)

    for uid, manifest in dataset.manifests.items():
        for dependency in manifest.depends_on:
            add_edge(dependency, uid, "DECLARED_DEPENDS_ON")

    for edge in dataset.raw.get("dependency_edges", []) or []:
        if not isinstance(edge, dict):
            continue
        source = edge.get("from_batch_uid") or edge.get("from")
        target = edge.get("to_batch_uid") or edge.get("to")
        if source and target:
            add_edge(str(source), str(target), str(edge.get("relation") or "DEPENDENCY"))
    return adjacency, edges


def compute_closure(
    dataset: ParsedDataset,
    roots: Iterable[str],
    updated_resources: Optional[Iterable[str]] = None,
) -> ClosureResult:
    adjacency, edges = build_adjacency(dataset)
    resource_index = build_resource_index(dataset)
    root_list = [root for root in roots if root in dataset.manifests]
    resources = sorted({r for r in (updated_resources or []) if r})

    members: dict[str, AffectInfo] = {}
    queue: list[str] = []

    seen_queue: set[str] = set()

    def enqueue(uid: str) -> None:
        if uid in dataset.manifests and uid not in seen_queue:
            seen_queue.add(uid)
            queue.append(uid)

    for root in root_list:
        info = members.setdefault(root, AffectInfo(batch_uid=root))
        if "ROOT_SUPPLEMENT" not in info.reasons:
            info.reasons.append("ROOT_SUPPLEMENT")
        enqueue(root)

    for resource in resources:
        for uid in sorted(resource_index.get(resource, set())):
            info = members.setdefault(uid, AffectInfo(batch_uid=uid))
            reason = f"SHARED_RESOURCE:{resource}"
            if reason not in info.reasons:
                info.reasons.append(reason)
            if not info.paths:
                info.paths.append(f"resource:{resource}")
            enqueue(uid)

    traversed: list[dict[str, str]] = []
    while queue:
        current = queue.pop(0)
        current_info = members.get(current)
        current_path = current_info.paths[0] if current_info and current_info.paths else current
        for target in adjacency.get(current, []):
            edge = next((e for e in edges if e["from"] == current and e["to"] == target), None)
            relation = edge["relation"] if edge else "DEPENDENCY"
            reason = f"DEPENDENCY_CHAIN:{relation}"
            target_info = members.setdefault(target, AffectInfo(batch_uid=target))
            if reason not in target_info.reasons:
                target_info.reasons.append(reason)
            path = f"{current_path} -> {current} -> {target}"
            if path not in target_info.paths:
                target_info.paths.append(path)
            traversed.append({"from": current, "to": target, "relation": relation})
            enqueue(target)

    ordered = [uid for uid in dataset.manifests if uid in members]
    return ClosureResult(
        roots=root_list,
        updated_resources=resources,
        members={uid: members[uid] for uid in ordered},
        traversed_edges=traversed,
    )


def supplement_roots_and_resources(dataset: ParsedDataset) -> list[dict[str, Any]]:
    waves: list[dict[str, Any]] = []
    for supplement in sorted(dataset.supplements, key=lambda s: (s.logical_time, s.supplement_id)):
        resources = set(supplement.updated_resource_ids)
        for item in supplement.items:
            resources.update(item.resource_ids)
        waves.append(
            {
                "supplement_id": supplement.supplement_id,
                "root_batch_uid": supplement.batch_uid,
                "logical_time": supplement.logical_time,
                "source_party": supplement.source_party,
                "note": supplement.note,
                "updated_resources": sorted(resources),
                "item_ids": [item.item_id for item in supplement.items],
            }
        )
    return waves
