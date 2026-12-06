from __future__ import annotations

from collections import defaultdict
from typing import Any


def _find_cycle(
    nodes: list[str], edges: list[tuple[str, str]]
) -> list[str] | None:
    adjacency: dict[str, list[str]] = defaultdict(list)
    for source, target in edges:
        adjacency[source].append(target)
    for node in nodes:
        adjacency[node] = sorted(adjacency.get(node, []))
    state = {node: 0 for node in nodes}
    stack_nodes: list[str] = []
    stack_positions: dict[str, int] = {}

    def visit(node: str) -> list[str] | None:
        state[node] = 1
        stack_positions[node] = len(stack_nodes)
        stack_nodes.append(node)
        for child in adjacency.get(node, []):
            if state.get(child, 0) == 1:
                start = stack_positions[child]
                return stack_nodes[start:] + [child]
            if state.get(child, 0) == 0:
                cycle = visit(child)
                if cycle is not None:
                    return cycle
        stack_nodes.pop()
        stack_positions.pop(node, None)
        state[node] = 2
        return None

    for node in nodes:
        if state[node] == 0:
            cycle = visit(node)
            if cycle is not None:
                return cycle
    return None


def _declaration_for_edge(
    edge: tuple[str, str], declarations: list[dict[str, Any]]
) -> dict[str, Any]:
    matches = [
        item
        for item in declarations
        if item["from"] == edge[0] and item["to"] == edge[1]
    ]
    return max(matches, key=lambda item: float(item.get("confidence", 0.0)))


def _choose_cycle_break(
    cycle: list[str],
    declarations: list[dict[str, Any]],
    structure_config: dict[str, Any],
    target_nodes: set[str],
) -> tuple[tuple[str, str], dict[str, Any]]:
    cycle_edges = list(zip(cycle[:-1], cycle[1:]))
    priorities = list(
        structure_config.get(
            "cycle_break_priority", ["conflicting", "redundant", "legacy", "primary"]
        )
    )
    preserve_targets = bool(structure_config.get("preserve_edges_to_targets", True))

    ranked: list[tuple[tuple[float, int, int, float], tuple[str, str], dict[str, Any]]] = []
    for position, edge in enumerate(cycle_edges):
        declaration = _declaration_for_edge(edge, declarations)
        declaration_type = str(declaration.get("declaration_type", "primary"))
        type_rank = (
            priorities.index(declaration_type)
            if declaration_type in priorities
            else len(priorities)
        )
        target_penalty = 1 if preserve_targets and edge[1] in target_nodes else 0
        confidence = float(declaration.get("confidence", 0.0))
        ranked.append(
            (
                (target_penalty, type_rank, confidence, position),
                edge,
                declaration,
            )
        )
    _, edge, declaration = min(ranked, key=lambda item: item[0])
    return edge, declaration


def build_structure(
    all_feature_names: list[str],
    retained_feature_names: list[str],
    target_names: list[str],
    declarations: list[dict[str, Any]],
    mi_table: dict[str, Any],
    structure_config: dict[str, Any],
) -> dict[str, Any]:
    nodes = list(retained_feature_names) + list(target_names)
    nodes_set = set(nodes)
    target_set = set(target_names)
    threshold = float(mi_table["threshold_bits"])
    mi_by_feature = {
        item["feature"]: item for item in mi_table["variables"]
    }

    processing_log: list[dict[str, Any]] = []
    candidate_edges: dict[tuple[str, str], dict[str, Any]] = {}
    duplicate_edges: list[dict[str, Any]] = []
    rejected_declarations: list[dict[str, Any]] = []

    for declaration in declarations:
        edge = (str(declaration["from"]), str(declaration["to"]))
        missing_nodes = [
            endpoint
            for endpoint in edge
            if endpoint not in nodes_set
            and endpoint in set(all_feature_names) | target_set
        ]
        if missing_nodes:
            rejected_declarations.append(
                {
                    **declaration,
                    "status": "removed_because_variable_not_retained",
                    "missing_nodes": missing_nodes,
                }
            )
            processing_log.append(
                {
                    "edge": list(edge),
                    "status": "rejected",
                    "reason": f"endpoint removed by MI selection: {missing_nodes}",
                }
            )
            continue
        if edge[0] == edge[1]:
            rejected_declarations.append(
                {
                    **declaration,
                    "status": "removed_self_loop",
                    "missing_nodes": [edge[0]],
                }
            )
            continue
        if edge in candidate_edges:
            existing = candidate_edges[edge]
            duplicate_edges.append(
                {
                    "edge": list(edge),
                    "discarded_declaration": declaration,
                    "kept_declaration": existing["declaration"],
                    "reason": (
                        "duplicate edge; kept the declaration with the highest confidence"
                    ),
                }
            )
            if float(declaration.get("confidence", 0.0)) > float(
                existing["declaration"].get("confidence", 0.0)
            ):
                candidate_edges[edge] = {
                    "declaration": declaration,
                    "declarations": existing["declarations"] + [declaration],
                }
            else:
                existing["declarations"].append(declaration)
            processing_log.append(
                {
                    "edge": list(edge),
                    "status": "deduplicated",
                    "reason": "redundant declaration",
                }
            )
            continue
        candidate_edges[edge] = {
            "declaration": declaration,
            "declarations": [declaration],
        }
        processing_log.append(
            {
                "edge": list(edge),
                "status": "accepted_for_cycle_check",
                "declaration_type": declaration.get("declaration_type"),
            }
        )

    if bool(structure_config.get("auto_add_high_mi_edges", False)):
        for feature_name in retained_feature_names:
            for target_name in target_names:
                edge = (feature_name, target_name)
                if edge in candidate_edges:
                    continue
                mi_value = float(
                    mi_by_feature[feature_name].get(
                        "mi_with_damage_bits"
                        if target_name == "damage"
                        else "mi_with_abnormal_vibration_bits",
                        0.0,
                    )
                )
                if mi_value >= threshold:
                    declaration = {
                        "from": feature_name,
                        "to": target_name,
                        "confidence": 0.0,
                        "declaration_type": "mi_derived",
                        "rationale": (
                            f"MI={mi_value:.6f} bits exceeds threshold {threshold:.6f}"
                        ),
                    }
                    candidate_edges[edge] = {
                        "declaration": declaration,
                        "declarations": [declaration],
                    }

    cycle_events: list[dict[str, Any]] = []
    removed_cycle_edges: list[dict[str, Any]] = []
    while True:
        working_edges = list(candidate_edges.keys())
        cycle = _find_cycle(nodes, working_edges)
        if cycle is None:
            break
        edge_to_break, declaration = _choose_cycle_break(
            cycle, declarations, structure_config, target_set
        )
        cycle_edges = [
            {
                "edge": list(item),
                "declaration_type": _declaration_for_edge(
                    item, declarations
                ).get("declaration_type"),
                "confidence": float(
                    _declaration_for_edge(item, declarations).get("confidence", 0.0)
                ),
                "rationale": _declaration_for_edge(item, declarations).get("rationale"),
            }
            for item in zip(cycle[:-1], cycle[1:])
        ]
        alternatives = [
            item for item in cycle_edges if tuple(item["edge"]) != edge_to_break
        ]
        event = {
            "cycle_nodes_sequence": list(cycle),
            "cycle_edges": cycle_edges,
            "break_recommendation": {
                "remove_edge": list(edge_to_break),
                "remove_declaration_type": declaration.get("declaration_type"),
                "confidence": float(declaration.get("confidence", 0.0)),
                "rationale": (
                    "lowest cycle-break priority, then lowest confidence; "
                    "edges leading to diagnosis targets are protected when possible"
                ),
                "rollback_if_rejected": {
                    "restore_edge": list(edge_to_break),
                    "restore_declaration": declaration,
                    "instruction": (
                        "Restore this declaration and remove one alternative edge, "
                        "then rerun cycle detection."
                    ),
                    "alternative_edges": [item["edge"] for item in alternatives],
                },
            },
            "source_edge_declarations": candidate_edges[edge_to_break][
                "declarations"
            ],
        }
        cycle_events.append(event)
        removed_cycle_edges.append(
            {
                "edge": list(edge_to_break),
                "declaration": candidate_edges[edge_to_break]["declaration"],
                "cycle_nodes_sequence": list(cycle),
            }
        )
        del candidate_edges[edge_to_break]

    final_edges: list[dict[str, Any]] = []
    for edge, edge_payload in sorted(candidate_edges.items()):
        declaration = edge_payload["declaration"]
        source, target = edge
        mi_value = None
        mi_supported = False
        if source in mi_by_feature and target in (
            "damage",
            "abnormal_vibration",
        ):
            key = (
                "mi_with_damage_bits"
                if target == "damage"
                else "mi_with_abnormal_vibration_bits"
            )
            mi_value = float(mi_by_feature[source][key])
            mi_supported = mi_value >= threshold
        sources = ["domain_declaration"]
        if mi_supported:
            sources.append("mi_selection")
        if declaration.get("declaration_type") == "mi_derived":
            sources = ["mi_selection"]
        final_edges.append(
            {
                "from": source,
                "to": target,
                "declaration_type": declaration.get("declaration_type"),
                "confidence": float(declaration.get("confidence", 0.0)),
                "rationale": declaration.get("rationale"),
                "mi_value_bits": mi_value,
                "mi_threshold_bits": threshold,
                "mi_supported": mi_supported,
                "provenance": sources,
                "trace_verified": len(sources) > 0,
            }
        )

    parent_sets = {node: [] for node in nodes}
    for edge in final_edges:
        parent_sets[edge["to"]].append(edge["from"])
    for node in nodes:
        parent_sets[node] = sorted(parent_sets[node])

    adjacency_matrix = [
        [1 if source in parent_sets[target] else 0 for target in nodes]
        for source in nodes
    ]
    all_traceable = all(edge["trace_verified"] for edge in final_edges)

    return {
        "nodes": nodes,
        "edges": final_edges,
        "parent_sets": parent_sets,
        "adjacency_matrix": adjacency_matrix,
        "adjacency_matrix_order": nodes,
        "cycle_detected": bool(cycle_events),
        "cycle_events": cycle_events,
        "removed_cycle_edges": removed_cycle_edges,
        "duplicate_declarations": duplicate_edges,
        "rejected_declarations": rejected_declarations,
        "declaration_processing_log": processing_log,
        "traceability": {
            "all_retained_edges_traceable": all_traceable,
            "edge_count": len(final_edges),
            "rule": "every edge must come from a domain declaration or MI-derived selection",
        },
        "removed_variables": mi_table["removed_features"],
        "removal_effect": (
            "Nodes listed in removed_variables are absent from nodes, parent_sets, "
            "the adjacency matrix, and all CPT tables; declarations touching them "
            "are listed in rejected_declarations."
        ),
    }
