from __future__ import annotations

from collections import deque
from typing import Any, Iterable

from .model import Artifact, KernelState


def _ordered_nodes(nodes: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for node in nodes:
        if node not in seen:
            seen.add(node)
            result.append(node)
    return result


def tarjan_scc(nodes: list[str], adjacency: dict[str, list[str]]) -> list[list[str]]:
    index = 0
    indices: dict[str, int] = {}
    lowlinks: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    components: list[list[str]] = []
    node_rank = {node: position for position, node in enumerate(nodes)}

    def visit(node: str) -> None:
        nonlocal index
        indices[node] = index
        lowlinks[node] = index
        index += 1
        stack.append(node)
        on_stack.add(node)

        neighbours = sorted(
            adjacency.get(node, []),
            key=lambda item: node_rank.get(item, len(node_rank)),
        )
        for neighbour in neighbours:
            if neighbour not in indices:
                visit(neighbour)
                lowlinks[node] = min(lowlinks[node], lowlinks[neighbour])
            elif neighbour in on_stack:
                lowlinks[node] = min(lowlinks[node], indices[neighbour])

        if lowlinks[node] == indices[node]:
            component: list[str] = []
            while True:
                member = stack.pop()
                on_stack.remove(member)
                component.append(member)
                if member == node:
                    break
            component.sort(key=lambda item: node_rank.get(item, len(node_rank)))
            components.append(component)

    for node in nodes:
        if node not in indices:
            visit(node)
    return components


def scc_component_order(
    nodes: list[str],
    adjacency: dict[str, list[str]],
    components: list[list[str]],
) -> list[list[str]]:
    node_to_component: dict[str, int] = {}
    node_rank = {node: position for position, node in enumerate(nodes)}
    for component_index, component in enumerate(components):
        for node in component:
            node_to_component[node] = component_index

    component_edges: dict[int, set[int]] = {
        index: set() for index in range(len(components))
    }
    indegree = [0] * len(components)
    for node in nodes:
        source_component = node_to_component[node]
        for neighbour in adjacency.get(node, []):
            target_component = node_to_component[neighbour]
            if (
                source_component != target_component
                and target_component not in component_edges[source_component]
            ):
                component_edges[source_component].add(target_component)
                indegree[target_component] += 1

    def component_rank(component_index: int) -> int:
        return min(
            node_rank.get(node, len(node_rank))
            for node in components[component_index]
        )

    ready = [
        index for index, degree in enumerate(indegree) if degree == 0
    ]
    ready.sort(key=component_rank)
    result: list[list[str]] = []
    while ready:
        component_index = ready.pop(0)
        result.append(components[component_index])
        for neighbour in sorted(
            component_edges[component_index], key=component_rank
        ):
            indegree[neighbour] -= 1
            if indegree[neighbour] == 0:
                ready.append(neighbour)
                ready.sort(key=component_rank)
    if len(result) != len(components):
        raise ValueError("SCC condensation unexpectedly contains a cycle")
    return result


def cycle_sequences(
    nodes: list[str],
    adjacency: dict[str, list[str]],
    components: list[list[str]],
) -> list[list[str]]:
    node_rank = {node: position for position, node in enumerate(nodes)}
    cycles: list[list[str]] = []
    for component in components:
        members = set(component)
        has_self_loop = any(
            node in adjacency.get(node, []) for node in component
        )
        if len(component) == 1 and not has_self_loop:
            continue
        start = component[0]
        path: list[str] = []
        on_path: set[str] = set()

        def find(node: str) -> bool:
            path.append(node)
            on_path.add(node)
            for neighbour in sorted(
                adjacency.get(node, []),
                key=lambda item: node_rank.get(item, len(node_rank)),
            ):
                if neighbour not in members:
                    continue
                if neighbour == start:
                    path.append(start)
                    return True
                if neighbour not in on_path and find(neighbour):
                    return True
            path.pop()
            on_path.remove(node)
            return False

        if find(start):
            cycles.append(path)
    return cycles


def reachable_paths(
    nodes: list[str],
    adjacency: dict[str, list[str]],
    online: dict[str, bool] | None,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    node_rank = {node: position for position, node in enumerate(nodes)}
    direct: dict[str, list[str]] = {}
    paths: dict[str, list[str]] = {}
    for source in nodes:
        if online is not None and not online.get(source, True):
            direct[source] = []
            paths[source] = [source]
            continue
        queue: deque[str] = deque([source])
        previous: dict[str, str | None] = {source: None}
        while queue:
            current = queue.popleft()
            for neighbour in sorted(
                adjacency.get(current, []),
                key=lambda item: node_rank.get(item, len(node_rank)),
            ):
                if neighbour in previous:
                    continue
                if online is not None and not online.get(neighbour, True):
                    continue
                previous[neighbour] = current
                queue.append(neighbour)
        reachable = sorted(
            previous,
            key=lambda item: node_rank.get(item, len(node_rank)),
        )
        direct[source] = [node for node in reachable if node != source]
        for target in reachable:
            path: list[str] = []
            cursor: str | None = target
            while cursor is not None:
                path.append(cursor)
                cursor = previous[cursor]
            paths[f"{source}->{target}"] = list(reversed(path))
    return direct, paths


def _adjacency(
    nodes: list[str], edges: list[tuple[str, str]]
) -> dict[str, list[str]]:
    node_set = set(nodes)
    adjacency: dict[str, set[str]] = {node: set() for node in nodes}
    for source, target in edges:
        if source in node_set and target in node_set:
            adjacency[source].add(target)
    return {
        node: sorted(
            adjacency[node],
            key=lambda item: nodes.index(item),
        )
        for node in nodes
    }


def analyse_repo_topology(state: KernelState) -> dict[str, Any]:
    repos = _ordered_nodes(state.repos)
    repo_set = set(repos)
    diagnostics: list[dict[str, Any]] = []
    valid_edges: list[tuple[str, str]] = []
    unknown_edges: list[dict[str, str]] = []

    for edge in state.edges:
        source = edge["from"]
        target = edge["to"]
        if source not in repo_set or target not in repo_set:
            unknown_edges.append(
                {"from": source, "to": target, "code": "TOPOLOGY_EDGE_ENDPOINT_MISSING"}
            )
            diagnostics.append(
                {
                    "code": "TOPOLOGY_EDGE_ENDPOINT_MISSING",
                    "from": source,
                    "to": target,
                    "message": "镜像边端点不在仓库清单中，边未被静默采用",
                }
            )
            continue
        valid_edges.append((source, target))

    adjacency = _adjacency(repos, valid_edges)
    components = tarjan_scc(repos, adjacency)
    ordered_components = scc_component_order(repos, adjacency, components)
    component_of: dict[str, int] = {}
    for index, component in enumerate(ordered_components):
        for repo in component:
            component_of[repo] = index

    component_edges: set[tuple[int, int]] = set()
    for source in repos:
        for target in adjacency[source]:
            if component_of[source] != component_of[target]:
                component_edges.add((component_of[source], component_of[target]))

    component_adjacency: dict[int, list[int]] = {
        index: [] for index in range(len(ordered_components))
    }
    for source, target in sorted(component_edges):
        component_adjacency[source].append(target)
    component_reachability: list[dict[str, Any]] = []
    for source in range(len(ordered_components)):
        seen: set[int] = set()
        queue: deque[int] = deque(component_adjacency[source])
        previous: dict[int, int | None] = {
            target: source for target in component_adjacency[source]
        }
        while queue:
            current = queue.popleft()
            if current in seen:
                continue
            seen.add(current)
            for target in component_adjacency[current]:
                if target not in previous:
                    previous[target] = current
                    queue.append(target)
        for target in sorted(seen):
            path_components: list[int] = []
            cursor: int | None = target
            while cursor is not None:
                path_components.append(cursor)
                if cursor == source:
                    break
                cursor = previous.get(cursor)
            component_reachability.append(
                {
                    "from_scc": source,
                    "to_scc": target,
                    "reachable": True,
                    "path_sccs": list(reversed(path_components)),
                }
            )

    structural_direct, structural_paths = reachable_paths(
        repos, adjacency, online=None
    )
    online_adjacency = _adjacency(
        repos,
        [
            (source, target)
            for source, target in valid_edges
            if state.repo_online.get(source, True)
            and state.repo_online.get(target, True)
        ],
    )
    operational_direct, operational_paths = reachable_paths(
        repos, online_adjacency, online=state.repo_online
    )

    channel_reachability: list[dict[str, Any]] = []
    for source_channel_id in state.channel_order:
        source_channel = state.channels[source_channel_id]
        if source_channel.repo_id not in repo_set:
            diagnostics.append(
                {
                    "code": "CHANNEL_REPO_MISSING",
                    "channel": source_channel_id,
                    "repo": source_channel.repo_id,
                }
            )
            continue
        for target_channel_id in state.channel_order:
            target_channel = state.channels[target_channel_id]
            if target_channel.repo_id not in repo_set:
                continue
            structural = target_channel.repo_id in structural_direct[
                source_channel.repo_id
            ]
            operational = target_channel.repo_id in operational_direct[
                source_channel.repo_id
            ]
            condensation_reachable = (
                component_of[source_channel.repo_id]
                == component_of[target_channel.repo_id]
                or any(
                    row["from_scc"] == component_of[source_channel.repo_id]
                    and row["to_scc"] == component_of[target_channel.repo_id]
                    for row in component_reachability
                )
            )
            path_key = (
                f"{source_channel.repo_id}->{target_channel.repo_id}"
            )
            channel_reachability.append(
                {
                    "source_channel": source_channel_id,
                    "target_channel": target_channel_id,
                    "source_repo": source_channel.repo_id,
                    "target_repo": target_channel.repo_id,
                    "structural_reachable": structural,
                    "operational_reachable": operational,
                    "condensation_reachable": condensation_reachable,
                    "repo_path": structural_paths.get(path_key, []),
                    "operational_path": operational_paths.get(path_key, []),
                    "source_scc": component_of[source_channel.repo_id],
                    "target_scc": component_of[target_channel.repo_id],
                }
            )

    required_paths: list[dict[str, Any]] = []
    for requirement in state.expected_paths:
        source = str(requirement["from"])
        target = str(requirement["to"])
        code = str(requirement.get("business_code", "MISSING_TOPOLOGY_EDGE"))
        unknown_nodes = [
            repo for repo in (source, target) if repo not in repo_set
        ]
        reachable = (
            not unknown_nodes and target in structural_direct.get(source, [])
        )
        item = {
            "from": source,
            "to": target,
            "reachable": reachable,
            "code": None if reachable else code,
            "path": structural_paths.get(f"{source}->{target}", []),
        }
        if unknown_nodes:
            item["code"] = "TOPOLOGY_NODE_MISSING"
            item["unknown_repositories"] = unknown_nodes
            diagnostics.append(
                {
                    "code": "TOPOLOGY_NODE_MISSING",
                    "from": source,
                    "to": target,
                    "unknown_repositories": unknown_nodes,
                }
            )
        elif not reachable:
            diagnostics.append(
                {
                    "code": code,
                    "from": source,
                    "to": target,
                    "message": "声明的必需镜像路径不存在",
                }
            )
        required_paths.append(item)

    for repo in repos:
        if not state.repo_online.get(repo, True):
            diagnostics.append(
                {
                    "code": "REPOSITORY_OFFLINE",
                    "repo": repo,
                    "message": "仓库当前处于下线状态",
                }
            )

    return {
        "repositories": [
            {
                "repo": repo,
                "online": bool(state.repo_online.get(repo, True)),
                "scc": component_of[repo],
                "structural_downstream": structural_direct[repo],
                "operational_downstream": operational_direct[repo],
            }
            for repo in repos
        ],
        "edges": [
            {"from": source, "to": target} for source, target in valid_edges
        ],
        "unknown_edges": unknown_edges,
        "sccs": [
            {
                "scc": index,
                "members": list(component),
                "cyclic": len(component) > 1
                or any(repo in adjacency[repo] for repo in component),
            }
            for index, component in enumerate(ordered_components)
        ],
        "condensation_edges": [
            {"from": source, "to": target}
            for source, target in sorted(component_edges)
        ],
        "condensation_reachability": component_reachability,
        "cycles": cycle_sequences(repos, adjacency, ordered_components),
        "structural_reachability": structural_direct,
        "operational_reachability": operational_direct,
        "channel_reachability": channel_reachability,
        "required_paths": required_paths,
        "diagnostics": diagnostics,
        "business_codes": sorted(
            {item["code"] for item in diagnostics if item.get("code")}
        ),
    }


def analyse_artifact_dependencies(
    state: KernelState,
) -> dict[str, Any]:
    live = state.live_artifacts()
    ids = [artifact.artifact_id for artifact in live]
    id_set = set(ids)
    adjacency: dict[str, list[str]] = {artifact_id: [] for artifact_id in ids}
    dependencies_by_artifact: dict[str, list[str]] = {
        artifact_id: [] for artifact_id in ids
    }
    dependents: dict[str, list[str]] = {
        artifact_id: [] for artifact_id in ids
    }
    unresolved: dict[str, list[str]] = {
        artifact_id: [] for artifact_id in ids
    }
    for artifact in live:
        for dependency_id in artifact.dependencies:
            if dependency_id in id_set:
                adjacency[dependency_id].append(artifact.artifact_id)
                dependencies_by_artifact[artifact.artifact_id].append(
                    dependency_id
                )
                dependents[dependency_id].append(artifact.artifact_id)
            else:
                unresolved[artifact.artifact_id].append(dependency_id)

    components = tarjan_scc(ids, adjacency)
    ordered_components = scc_component_order(ids, adjacency, components)
    component_of: dict[str, int] = {}
    for index, component in enumerate(ordered_components):
        for artifact_id in component:
            component_of[artifact_id] = index

    cycles = cycle_sequences(ids, adjacency, ordered_components)
    cyclic_ids: set[str] = set()
    for cycle in cycles:
        cyclic_ids.update(cycle)

    return {
        "nodes": ids,
        "edges": [
            {"dependency": dependency_id, "dependent": dependent_id}
            for dependency_id in ids
            for dependent_id in adjacency[dependency_id]
        ],
        "dependencies_by_artifact": dependencies_by_artifact,
        "reverse_dependencies": dependents,
        "unresolved_dependencies": unresolved,
        "sccs": [
            {
                "scc": index,
                "members": list(component),
                "cyclic": len(component) > 1
                or any(node in adjacency[node] for node in component),
            }
            for index, component in enumerate(ordered_components)
        ],
        "dependency_first_components": ordered_components,
        "cycles": cycles,
        "cycle_nodes": sorted(cyclic_ids),
        "component_of": component_of,
    }


def dependency_closure(
    artifact_ids: Iterable[str],
    reverse_dependencies: dict[str, list[str]],
) -> list[str]:
    seeds = list(artifact_ids)
    seen: set[str] = set(seeds)
    queue: deque[str] = deque(seeds)
    result: list[str] = []
    while queue:
        current = queue.popleft()
        result.append(current)
        for dependent in reverse_dependencies.get(current, []):
            if dependent not in seen:
                seen.add(dependent)
                queue.append(dependent)
    return result


def dependency_chain_to_missing(
    artifact: Artifact,
    artifacts: dict[str, Artifact],
) -> list[str]:
    path: list[str] = [artifact.artifact_id]
    on_path: set[str] = {artifact.artifact_id}

    def walk(current: Artifact) -> bool:
        for dependency_id in current.dependencies:
            dependency = artifacts.get(dependency_id)
            if dependency is None or not dependency.live:
                path.append(dependency_id)
                return True
            if dependency_id in on_path:
                path.append(dependency_id)
                return True
            on_path.add(dependency_id)
            path.append(dependency_id)
            if walk(dependency):
                return True
            path.pop()
            on_path.remove(dependency_id)
        return False

    return path if walk(artifact) else []
