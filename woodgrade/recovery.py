from __future__ import annotations

from collections import defaultdict, deque
from typing import Any

from .simulation import (
    build_graph_index,
    control_event_id,
    control_event_target,
    control_event_type,
    ordered_control_events,
    propagate_failures,
)


def _numeric(value: Any, default: float) -> float:
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return default


def _dependency_metadata(graph_index: dict[str, Any]) -> dict[str, Any]:
    adjacency = graph_index["adjacency"]
    reverse: dict[str, list[str]] = {node_id: [] for node_id in adjacency}
    indegree = {node_id: 0 for node_id in adjacency}
    for source, targets in adjacency.items():
        for target in targets:
            reverse[target].append(source)
            indegree[target] += 1
    for node_id in reverse:
        reverse[node_id].sort()

    queue = deque(sorted(node_id for node_id, degree in indegree.items() if degree == 0))
    topo: list[str] = []
    while queue:
        current = queue.popleft()
        topo.append(current)
        for target in adjacency[current]:
            indegree[target] -= 1
            if indegree[target] == 0:
                queue.append(target)
    if len(topo) != len(adjacency):
        raise ValueError("dependency graph contains a cycle")

    depths: dict[str, int] = {}
    ancestors: dict[str, set[str]] = {}
    for node_id in topo:
        predecessors = reverse[node_id]
        depths[node_id] = max((depths.get(item, 0) + 1 for item in predecessors), default=0)
        current = set()
        for predecessor in predecessors:
            current.add(predecessor)
            current.update(ancestors.get(predecessor, set()))
        ancestors[node_id] = current
    return {
        "topo_order": topo,
        "reverse": reverse,
        "dependency_depth": depths,
        "ancestors": ancestors,
    }


def build_recovery_order(raw: dict[str, Any]) -> dict[str, Any]:
    graph_index = build_graph_index(raw)
    metadata = _dependency_metadata(graph_index)
    controls = ordered_control_events(raw)
    nodes_by_id = graph_index["node_by_id"]
    section_ids = graph_index["section_ids"]
    config_costs = raw.get("config", {}).get("recovery_costs", {})
    if not isinstance(config_costs, dict):
        config_costs = {}

    fault_targets: set[str] = set()
    recovery_candidates: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for control in controls:
        event = control["event"]
        target = control_event_target(event)
        event_type = control_event_type(event)
        event_id = control_event_id(event, control["index"])
        if event_type == "fault":
            fault_targets.add(target)
        elif event_type == "recovery":
            event_cost = _numeric(
                event.get("cost", config_costs.get(target, nodes_by_id[target].get("recovery_cost", 1.0))),
                1.0,
            )
            recovery_candidates[target].append(
                {
                    "event_id": event_id,
                    "source_index": control["index"],
                    "time": control["time"],
                    "cost": event_cost,
                }
            )

    chosen_recoveries: dict[str, dict[str, Any]] = {}
    for target, candidates in recovery_candidates.items():
        chosen_recoveries[target] = sorted(
            candidates,
            key=lambda item: (item["cost"], item["source_index"], item["event_id"]),
        )[0]

    missing_recoveries = sorted(fault_targets - set(chosen_recoveries))
    ancestors = metadata["ancestors"]
    dependency_depth = metadata["dependency_depth"]
    topo_index = {node_id: index for index, node_id in enumerate(metadata["topo_order"])}
    faulted = set(fault_targets) | set(chosen_recoveries)

    prerequisite_sets = {
        node_id: ancestors[node_id] & faulted
        for node_id in sorted(faulted, key=lambda item: topo_index.get(item, len(topo_index)))
    }
    layers: dict[str, int] = {}
    for node_id in sorted(faulted, key=lambda item: topo_index.get(item, len(topo_index))):
        prerequisites = prerequisite_sets[node_id]
        layers[node_id] = max((layers.get(item, 0) + 1 for item in prerequisites), default=0)

    actions = []
    for node_id in faulted:
        if node_id not in chosen_recoveries:
            continue
        recovery = chosen_recoveries[node_id]
        actions.append(
            {
                "node_id": node_id,
                "node_type": nodes_by_id[node_id]["type"],
                "layer": layers[node_id],
                "recovery_cost": recovery["cost"],
                "dependency_depth": dependency_depth.get(node_id, 0),
                "recovery_event_id": recovery["event_id"],
                "recovery_source_index": recovery["source_index"],
                "prerequisite_node_ids": sorted(
                    prerequisite_sets[node_id],
                    key=lambda item: (
                        layers.get(item, 0),
                        dependency_depth.get(item, 0),
                        item,
                    ),
                ),
            }
        )
    actions.sort(
        key=lambda item: (
            item["layer"],
            item["recovery_cost"],
            item["dependency_depth"],
            item["node_id"],
            item["recovery_event_id"],
        )
    )

    generated_conflicts = []
    if missing_recoveries:
        generated_conflicts.append(
            {
                "kind": "missing_recovery_action",
                "node_ids": missing_recoveries,
                "order_index": None,
            }
        )
    repaired: set[str] = set()
    for order_index, action in enumerate(actions, start=1):
        unfinished = [
            prerequisite
            for prerequisite in action["prerequisite_node_ids"]
            if prerequisite not in repaired
        ]
        if unfinished:
            generated_conflicts.append(
                {
                    "kind": "prerequisite_not_recovered",
                    "order_index": order_index,
                    "node_id": action["node_id"],
                    "unfinished_prerequisite_ids": unfinished,
                }
            )
        action["order_index"] = order_index
        repaired.add(action["node_id"])

    remaining_faults = fault_targets - repaired
    reachable_after = propagate_failures(remaining_faults, graph_index)
    sections_without_clear_path = sorted(section_ids & set(reachable_after))
    all_sections_reachable = not sections_without_clear_path and not remaining_faults

    source_conflicts = []
    active: set[str] = set()
    for control in controls:
        event = control["event"]
        target = control_event_target(event)
        event_type = control_event_type(event)
        if event_type == "fault":
            active.add(target)
        elif event_type == "recovery":
            unfinished = sorted((ancestors.get(target, set()) & active) - {target})
            if unfinished:
                source_conflicts.append(
                    {
                        "kind": "prerequisite_not_recovered",
                        "event_id": control_event_id(event, control["index"]),
                        "event_index": control["index"],
                        "time": control["time"],
                        "node_id": target,
                        "unfinished_prerequisite_ids": unfinished,
                    }
                )
            active.discard(target)

    feasible = not generated_conflicts
    return {
        "schema": "woodgrade-recovery-v1",
        "faulted_node_ids": sorted(fault_targets),
        "recovery_event_node_ids": sorted(chosen_recoveries),
        "missing_recovery_node_ids": missing_recoveries,
        "ordered_actions": actions if feasible else None,
        "validation": {
            "feasible": feasible,
            "conflicts": generated_conflicts,
            "all_faults_cleared": not remaining_faults,
            "remaining_fault_ids": sorted(remaining_faults),
            "sections_with_failed_path": sections_without_clear_path,
            "all_sections_reachable_after_recovery": all_sections_reachable,
        },
        "source_event_order": {
            "feasible": not source_conflicts,
            "conflicts": source_conflicts,
        },
    }
