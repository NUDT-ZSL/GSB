"""Source dependency graph loading and impact-closure analysis.

The graph uses conventional dependency edges::

    dependent -> dependency

For example ``consumer.py -> common.py`` and ``target -> unit -> source.py``.
A commit changes dependency nodes; impact propagation therefore follows reverse
edges from changed files to consumers, build units and targets.
"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .errors import InputValidationError
from .util import short_hash

MAX_PATHS_PER_TARGET = 256


def file_id(path: str) -> str:
    return f"file:{path}"


def unit_id(target_id: str, unit: str) -> str:
    return f"unit:{target_id}/{unit}"


def target_node_id(target_id: str) -> str:
    return f"target:{target_id}"


def node_label(node: dict[str, Any], node_id: str) -> str:
    if node.get("label"):
        return str(node["label"])
    node_type = node.get("type", node_id.split(":", 1)[0])
    if node_type == "file":
        return str(node.get("path", node_id.split(":", 1)[1] if ":" in node_id else node_id))
    if node_type == "target":
        return str(node.get("target_id", node_id.split(":", 1)[1] if ":" in node_id else node_id))
    if node_type == "unit":
        target_id = node.get("target_id")
        unit_name = node.get("unit_name") or (node_id.split("/", 1)[-1] if "/" in node_id else node_id)
        return f"{target_id}/{unit_name}" if target_id else str(unit_name)
    return node_id


class DependencyGraph:
    def __init__(self, data: dict[str, Any]):
        if not isinstance(data, dict):
            raise InputValidationError("source_graph must be an object")
        self.data = data
        self.nodes: dict[str, dict[str, Any]] = {}
        for index, node in enumerate(data.get("nodes", [])):
            if not isinstance(node, dict) or "id" not in node:
                raise InputValidationError(f"source_graph.nodes[{index}] is missing id")
            if node["id"] in self.nodes:
                raise InputValidationError(f"duplicate graph node id: {node['id']}")
            self.nodes[node["id"]] = node

        self.outgoing: dict[str, list[dict[str, str]]] = defaultdict(list)
        self.incoming: dict[str, list[dict[str, str]]] = defaultdict(list)
        for index, edge in enumerate(data.get("edges", [])):
            if not isinstance(edge, dict) or "from" not in edge or "to" not in edge:
                raise InputValidationError(f"source_graph.edges[{index}] needs from/to")
            source, target = edge["from"], edge["to"]
            if source not in self.nodes:
                raise InputValidationError(f"edge {index} references unknown node {source!r}")
            if target not in self.nodes:
                raise InputValidationError(f"edge {index} references unknown node {target!r}")
            normalized = {
                "from": source,
                "to": target,
                "type": str(edge.get("type", "depends_on")),
                "id": str(edge.get("id", f"edge:{source}->{target}")),
            }
            self.outgoing[source].append(normalized)
            self.incoming[target].append(normalized)

        for edges in self.outgoing.values():
            edges.sort(key=lambda edge: (edge["to"], edge["type"], edge["id"]))
        for edges in self.incoming.values():
            edges.sort(key=lambda edge: (edge["from"], edge["type"], edge["id"]))

    def label(self, node_id: str) -> str:
        return node_label(self.nodes.get(node_id, {"id": node_id}), node_id)

    def reachable_files(self, start_ids: Iterable[str]) -> list[str]:
        """Return all file nodes reachable through conventional dependency edges."""
        seen: set[str] = set()
        stack = list(start_ids)
        while stack:
            current = stack.pop()
            if current in seen:
                continue
            seen.add(current)
            for edge in self.outgoing.get(current, []):
                stack.append(edge["to"])
        return sorted(node_id for node_id in seen if self.nodes[node_id].get("type") == "file")


def normalize_changed_files(changed_files: Any) -> list[dict[str, str]]:
    if not isinstance(changed_files, list) or not changed_files:
        raise InputValidationError("commit.changed_files must be a non-empty list")
    result: list[dict[str, str]] = []
    seen: set[str] = set()
    for index, item in enumerate(changed_files):
        if isinstance(item, str):
            path = item
            metadata: dict[str, str] = {}
        elif isinstance(item, dict) and item.get("path"):
            path = str(item["path"])
            metadata = {
                key: str(item[key])
                for key in ("change_type", "before_raw_sha256", "after_raw_sha256",
                            "before_semantic_sha256", "after_semantic_sha256", "note")
                if item.get(key) is not None
            }
        else:
            raise InputValidationError(f"changed_files[{index}] must be a path string or object with path")
        if path in seen:
            raise InputValidationError(f"duplicate changed file in commit: {path}")
        seen.add(path)
        result.append({"path": path, "file_id": file_id(path), **metadata})
    return result


def _enumerate_impact_paths(
    graph: DependencyGraph,
    start: str,
    changed_ids: set[str],
) -> dict[str, list[tuple[str, ...]]]:
    """Enumerate simple reverse-edge paths ending at target nodes."""
    paths_by_target: dict[str, list[tuple[str, ...]]] = defaultdict(list)
    truncated = False

    def dfs(current: str, path: list[str], edge_types: list[str], on_path: set[str]) -> None:
        nonlocal truncated
        node = graph.nodes.get(current, {})
        if node.get("type") == "target":
            paths_by_target[current].append(tuple(path))
            if len(paths_by_target[current]) >= MAX_PATHS_PER_TARGET:
                truncated = True
                return
        for edge in graph.incoming.get(current, []):
            nxt = edge["from"]
            if nxt in on_path:
                continue
            if len(paths_by_target.get(_terminal_target_guess(graph, nxt), [])) >= MAX_PATHS_PER_TARGET:
                continue
            path.append(nxt)
            edge_types.append(edge["type"])
            on_path.add(nxt)
            dfs(nxt, path, edge_types, on_path)
            on_path.remove(nxt)
            edge_types.pop()
            path.pop()

    dfs(start, [start], [], {start})
    return dict(paths_by_target)


def _terminal_target_guess(graph: DependencyGraph, node_id: str) -> str:
    # Path enumeration records targets at the target node itself; this helper is
    # only used for a conservative cap while traversing intermediate nodes.
    return node_id


def analyze_impact(graph: DependencyGraph, changed_files: Any) -> dict[str, Any]:
    normalized_changes = normalize_changed_files(changed_files)
    changed_by_id = {item["file_id"]: item for item in normalized_changes}
    missing = [item["path"] for item in normalized_changes if item["file_id"] not in graph.nodes]
    if missing:
        raise InputValidationError(
            "changed files are absent from source dependency graph: " + ", ".join(missing)
        )

    raw_paths_by_target: dict[str, set[tuple[str, ...]]] = defaultdict(set)
    for change in normalized_changes:
        found = _enumerate_impact_paths(graph, change["file_id"], set(changed_by_id))
        for target_id, paths in found.items():
            raw_paths_by_target[target_id].update(paths)

    affected_targets: dict[str, Any] = {}
    for target_node_id in sorted(raw_paths_by_target):
        target_node = graph.nodes[target_node_id]
        target_name = str(target_node.get("target_id", target_node_id.split(":", 1)[-1]))
        unique_paths = sorted(raw_paths_by_target[target_node_id], key=lambda p: (len(p), p))
        path_records: list[dict[str, Any]] = []
        trigger_union: set[str] = set()
        unit_union: set[str] = set()

        for path in unique_paths[:MAX_PATHS_PER_TARGET]:
            labels = [graph.label(node_id) for node_id in path]
            edge_types: list[str] = []
            for left, right in zip(path, path[1:]):
                edges = [e for e in graph.incoming.get(right, []) if e["from"] == left]
                edge_types.append(edges[0]["type"] if edges else "impact")
            triggers = [
                changed_by_id[node_id]["path"]
                for node_id in path
                if node_id in changed_by_id
            ]
            trigger_union.update(triggers)
            for node_id in path:
                if graph.nodes.get(node_id, {}).get("type") == "unit":
                    unit_union.add(node_id)
            path_records.append(
                {
                    "path_id": f"path-{short_hash('|'.join(path), 16)}",
                    "nodes": list(path),
                    "labels": labels,
                    "path": " -> ".join(labels),
                    "edge_types": edge_types,
                    "trigger_files": triggers,
                }
            )

        primary = path_records[0] if path_records else None
        affected_targets[target_node_id] = {
            "target_id": target_name,
            "target_node_id": target_node_id,
            "status": "affected",
            "trigger_files": sorted(trigger_union),
            "trigger_change_types": sorted(
                {changed_by_id[node_file_id].get("change_type", "modified")
                 for path in trigger_union
                 for node_file_id in [file_id(path)] if node_file_id in changed_by_id}
            ),
            "affected_unit_node_ids": sorted(unit_union),
            "affected_units": sorted(graph.nodes[uid].get("unit_name", uid.split("/", 1)[-1])
                                  for uid in unit_union),
            "path_count": len(unique_paths),
            "reported_path_count": len(path_records),
            "paths_truncated": len(unique_paths) > len(path_records),
            "primary_path": primary,
            "paths": path_records,
            "source_closure_file_count": len(graph.reachable_files([target_node_id])),
        }

    return {
        "changed_files": normalized_changes,
        "affected_target_ids": sorted(item["target_id"] for item in affected_targets.values()),
        "affected_target_node_ids": sorted(affected_targets),
        "targets": affected_targets,
    }
