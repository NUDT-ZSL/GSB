"""Local graph validation: adjacency/degree consistency and referential integrity.

A legal graph must have:

* unique node ids with known node types and fixed-length numeric features;
* unique edge ids with known edge types, positive weights and existing endpoints;
* adjacency lists whose edge ids all exist and are incident to the owner node;
* ``degree_decl[node] == len(adjacency[node])`` for every node;
* no duplicate typed edges (same ``(type, source, target)``).

Every problem is returned as a locatable error object (``code`` plus
``node_id`` / ``edge_id`` / ``edge_ids``).  The CLI exits with
:data:`skillrec.errors.EXIT_GRAPH_INVALID` when errors are present.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from .errors import make_error
from .schema import EDGE_TYPES, NODE_TYPES


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


class ValidationReport:
    def __init__(self, errors: list[dict[str, Any]], warnings: list[dict[str, Any]], stats: dict[str, Any]):
        self.errors = errors
        self.warnings = warnings
        self.stats = stats

    @property
    def ok(self) -> bool:
        return not self.errors

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "errors": self.errors,
            "warnings": self.warnings,
            "stats": self.stats,
        }


def validate_graph(graph: Any) -> ValidationReport:
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    if not isinstance(graph, dict):
        return ValidationReport(
            [make_error("E_GRAPH_ROOT", "graph root must be a JSON object")],
            [],
            {},
        )

    for field in ("nodes", "edges", "adjacency", "degree_decl"):
        if field not in graph:
            errors.append(make_error("E_MISSING_FIELD", f"missing top-level field '{field}'", field=field))
    if errors:
        return ValidationReport(errors, warnings, {"validated": False})

    nodes = graph["nodes"]
    edges = graph["edges"]
    adjacency = graph["adjacency"]
    degree_decl = graph["degree_decl"]
    meta = graph.get("meta") if isinstance(graph.get("meta"), dict) else {}
    declared_feature_dim = meta.get("feature_dim")

    if not isinstance(nodes, list):
        errors.append(make_error("E_NODES_SHAPE", "'nodes' must be a list"))
        nodes = []
    if not isinstance(edges, list):
        errors.append(make_error("E_EDGES_SHAPE", "'edges' must be a list"))
        edges = []
    if not isinstance(adjacency, dict):
        errors.append(make_error("E_ADJACENCY_SHAPE", "'adjacency' must be an object keyed by node id"))
        adjacency = {}
    if not isinstance(degree_decl, dict):
        errors.append(make_error("E_DEGREE_DECL_SHAPE", "'degree_decl' must be an object keyed by node id"))
        degree_decl = {}
    if errors:
        return ValidationReport(errors, warnings, {"validated": False})

    # ---- nodes ---------------------------------------------------------
    node_ids: set[str] = set()
    node_types: dict[str, str] = {}
    observed_feature_dims: set[int] = set()
    for index, node in enumerate(nodes):
        if not isinstance(node, dict):
            errors.append(make_error("E_NODE_SHAPE", f"node at index {index} is not an object", details={"index": index}))
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            errors.append(make_error("E_NODE_ID", f"node at index {index} has no string 'id'", details={"index": index}))
            continue
        if node_id in node_ids:
            errors.append(make_error("E_DUPLICATE_NODE_ID", f"duplicate node id '{node_id}'", node_id=node_id))
        node_ids.add(node_id)

        node_type = node.get("type")
        if node_type not in NODE_TYPES:
            errors.append(
                make_error(
                    "E_UNKNOWN_NODE_TYPE",
                    f"node '{node_id}' has unknown type {node_type!r}; expected one of {list(NODE_TYPES)}",
                    node_id=node_id,
                )
            )
        else:
            node_types[node_id] = node_type

        features = node.get("features")
        if not isinstance(features, list) or not features:
            errors.append(make_error("E_FEATURES_MISSING", f"node '{node_id}' has no feature vector", node_id=node_id))
        elif not all(_is_number(value) for value in features):
            errors.append(make_error("E_FEATURES_NUMERIC", f"node '{node_id}' features must all be numbers", node_id=node_id))
        else:
            observed_feature_dims.add(len(features))
            if declared_feature_dim is not None and isinstance(declared_feature_dim, int):
                if len(features) != declared_feature_dim:
                    errors.append(
                        make_error(
                            "E_FEATURE_DIM",
                            f"node '{node_id}' feature dim {len(features)} != meta.feature_dim {declared_feature_dim}",
                            node_id=node_id,
                            details={"actual": len(features), "declared": declared_feature_dim},
                        )
                    )

    if declared_feature_dim is None and len(observed_feature_dims) > 1:
        errors.append(
            make_error(
                "E_FEATURE_DIM_INCONSISTENT",
                f"node feature vectors have inconsistent dimensions {sorted(observed_feature_dims)}",
                details={"dims": sorted(observed_feature_dims)},
            )
        )

    # ---- edges ---------------------------------------------------------
    edge_ids: set[str] = set()
    edge_by_id: dict[str, dict[str, Any]] = {}
    triple_groups: dict[tuple[str, str, str], list[str]] = {}
    for index, edge in enumerate(edges):
        if not isinstance(edge, dict):
            errors.append(make_error("E_EDGE_SHAPE", f"edge at index {index} is not an object", details={"index": index}))
            continue
        edge_id = edge.get("id")
        if not isinstance(edge_id, str) or not edge_id:
            errors.append(make_error("E_EDGE_ID", f"edge at index {index} has no string 'id'", details={"index": index}))
            edge_id = f"<index-{index}>"
        if edge_id in edge_ids:
            errors.append(make_error("E_DUPLICATE_EDGE_ID", f"duplicate edge id '{edge_id}'", edge_id=edge_id))
        edge_ids.add(edge_id)
        edge_by_id[edge_id] = edge

        edge_type = edge.get("type")
        if edge_type not in EDGE_TYPES:
            errors.append(
                make_error(
                    "E_UNKNOWN_EDGE_TYPE",
                    f"edge '{edge_id}' has unknown type {edge_type!r}; expected one of {list(EDGE_TYPES)}",
                    edge_id=edge_id,
                )
            )

        source = edge.get("source")
        target = edge.get("target")
        if not isinstance(source, str) or source not in node_ids:
            errors.append(
                make_error(
                    "E_DANGLING_EDGE_ENDPOINT",
                    f"edge '{edge_id}' source '{source}' does not exist in node table",
                    node_id=source if isinstance(source, str) else None,
                    edge_id=edge_id,
                )
            )
        if not isinstance(target, str) or target not in node_ids:
            errors.append(
                make_error(
                    "E_DANGLING_EDGE_ENDPOINT",
                    f"edge '{edge_id}' target '{target}' does not exist in node table",
                    node_id=target if isinstance(target, str) else None,
                    edge_id=edge_id,
                )
            )

        weight = edge.get("weight", 1.0)
        if not _is_number(weight) or weight <= 0:
            errors.append(
                make_error(
                    "E_EDGE_WEIGHT",
                    f"edge '{edge_id}' weight must be a positive number, got {weight!r}",
                    edge_id=edge_id,
                    details={"weight": weight},
                )
            )

        if isinstance(edge_type, str) and isinstance(source, str) and isinstance(target, str):
            triple_groups.setdefault((edge_type, source, target), []).append(edge_id)

    for (edge_type, source, target), group in triple_groups.items():
        if len(group) > 1:
            errors.append(
                make_error(
                    "E_DUPLICATE_EDGE",
                    f"duplicate typed edge ({edge_type}, {source} -> {target}) appears as edges {group}",
                    node_id=source,
                    edge_id=group[0],
                    edge_ids=group,
                    details={"edge_type": edge_type, "source": source, "target": target},
                )
            )

    # ---- adjacency -----------------------------------------------------
    adjacency_counts: dict[str, int] = {}
    for node_id, items in adjacency.items():
        if node_id not in node_ids:
            errors.append(make_error("E_ADJACENCY_UNKNOWN_NODE", f"adjacency key '{node_id}' is not a node", node_id=node_id))
        if not isinstance(items, list):
            errors.append(make_error("E_ADJACENCY_SHAPE", f"adjacency of node '{node_id}' must be a list", node_id=node_id))
            adjacency_counts[node_id] = 0
            continue
        seen_in_list: set[str] = set()
        for edge_id in items:
            if not isinstance(edge_id, str):
                errors.append(
                    make_error("E_ADJACENCY_ENTRY", f"adjacency of node '{node_id}' contains non-string edge id {edge_id!r}", node_id=node_id)
                )
                continue
            if edge_id in seen_in_list:
                errors.append(
                    make_error(
                        "E_DUPLICATE_ADJACENCY_ENTRY",
                        f"node '{node_id}' lists edge '{edge_id}' more than once in adjacency",
                        node_id=node_id,
                        edge_id=edge_id,
                    )
                )
            seen_in_list.add(edge_id)
            edge = edge_by_id.get(edge_id)
            if edge is None:
                errors.append(
                    make_error(
                        "E_DANGLING_ADJACENCY_EDGE",
                        f"node '{node_id}' adjacency references missing edge id '{edge_id}'",
                        node_id=node_id,
                        edge_id=edge_id,
                    )
                )
                continue
            if edge.get("source") != node_id and edge.get("target") != node_id:
                errors.append(
                    make_error(
                        "E_ADJACENCY_NOT_INCIDENT",
                        f"edge '{edge_id}' is not incident to node '{node_id}' "
                        f"(endpoints {edge.get('source')} -> {edge.get('target')})",
                        node_id=node_id,
                        edge_id=edge_id,
                    )
                )
        adjacency_counts[node_id] = len(items)

    for node_id in node_ids:
        if node_id not in adjacency:
            errors.append(make_error("E_ADJACENCY_MISSING_NODE", f"node '{node_id}' has no adjacency list", node_id=node_id))

    # ---- degree declarations ------------------------------------------
    for node_id, declared in degree_decl.items():
        if node_id not in node_ids:
            errors.append(
                make_error("E_DEGREE_DECL_UNKNOWN_NODE", f"degree_decl key '{node_id}' is not a node", node_id=node_id)
            )
            continue
        if not _is_number(declared) or isinstance(declared, bool) or int(declared) != declared or declared < 0:
            errors.append(
                make_error(
                    "E_DEGREE_DECL_BAD_VALUE",
                    f"degree_decl['{node_id}'] must be a non-negative integer, got {declared!r}",
                    node_id=node_id,
                )
            )
            continue
        actual = adjacency_counts.get(node_id, 0)
        if int(declared) != actual:
            errors.append(
                make_error(
                    "E_DEGREE_MISMATCH",
                    f"degree declaration for node '{node_id}' is {declared} but adjacency has {actual} item(s)",
                    node_id=node_id,
                    details={"declared_degree": int(declared), "adjacency_count": actual,
                             "adjacency_edge_ids": adjacency.get(node_id, [])},
                )
            )

    for node_id in node_ids:
        if node_id not in degree_decl:
            errors.append(make_error("E_DEGREE_DECL_MISSING", f"node '{node_id}' has no degree declaration", node_id=node_id))

    # ---- soft integrity warnings --------------------------------------
    for edge_id, edge in edge_by_id.items():
        for endpoint in (edge.get("source"), edge.get("target")):
            if isinstance(endpoint, str) and endpoint in adjacency:
                listed = adjacency[endpoint]
                if isinstance(listed, list) and edge_id not in listed:
                    warnings.append(
                        make_error(
                            "W_EDGE_NOT_IN_ADJACENCY",
                            f"edge '{edge_id}' is not listed in adjacency of endpoint '{endpoint}'",
                            node_id=endpoint,
                            edge_id=edge_id,
                        )
                    )

    degree_distribution = Counter(adjacency_counts.get(node_id, 0) for node_id in node_ids)
    stats = {
        "validated": True,
        "nodes": len(nodes),
        "edges": len(edges),
        "node_types": dict(Counter(node_types.values())),
        "edge_types": dict(Counter(e.get("type") for e in edges if isinstance(e, dict))),
        "adjacency_nodes": len(adjacency),
        "degree_declared_nodes": len(degree_decl),
        "degree_distribution": {str(deg): count for deg, count in sorted(degree_distribution.items())},
        "error_count": len(errors),
        "warning_count": len(warnings),
    }
    return ValidationReport(errors, warnings, stats)
