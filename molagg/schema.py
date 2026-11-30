from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

import numpy as np


ScalarId = int | str


def stable_id_key(value: Any) -> tuple[int, int | float, str]:
    """Total order for JSON scalar identifiers, independent of hash order."""
    if isinstance(value, bool):
        return (0, int(value), "")
    if isinstance(value, (int, float)):
        return (0, value, "")
    return (1, 0.0, str(value))


def _as_scalar_id(value: Any) -> ScalarId:
    if isinstance(value, bool) or not isinstance(value, (int, str)):
        raise ValueError("identifiers must be JSON integers or strings")
    return value


def _as_float_vector(value: Any, *, where: str, errors: list[dict[str, Any]]) -> np.ndarray:
    try:
        array = np.asarray(value, dtype=np.float64)
    except (TypeError, ValueError):
        errors.append(_schema_error("INVALID_FEATURE_VECTOR", where, "feature vector is not numeric"))
        return np.empty(0, dtype=np.float64)
    if array.ndim != 1 or array.size == 0:
        errors.append(_schema_error("INVALID_FEATURE_VECTOR", where, "feature vector must be a non-empty 1-D array"))
        return np.empty(0, dtype=np.float64)
    if not np.all(np.isfinite(array)):
        errors.append(_schema_error("NON_FINITE_FEATURE", where, "feature vector contains NaN or infinity"))
    return array


def _schema_error(code: str, where: str, message: str, **extra: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {"code": code, "where": where, "message": message}
    payload.update(extra)
    return payload


def error_object(
    code: str,
    message: str,
    *,
    molecule_id: ScalarId,
    node_id: ScalarId | None = None,
    adjacency_index: int | None = None,
    edge_id: ScalarId | None = None,
    neighbor_id: ScalarId | None = None,
    **details: Any,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "code": code,
        "message": message,
        "molecule_id": molecule_id,
    }
    if node_id is not None:
        result["node_id"] = node_id
    if adjacency_index is not None:
        result["adjacency_index"] = adjacency_index
    if edge_id is not None:
        result["edge_id"] = edge_id
    if neighbor_id is not None:
        result["neighbor_id"] = neighbor_id
    result.update(details)
    return result


@dataclass(frozen=True)
class BucketDefinition:
    name: str
    min_degree: int
    max_degree: int | None

    def contains(self, degree: int) -> bool:
        return degree >= self.min_degree and (self.max_degree is None or degree <= self.max_degree)


@dataclass(frozen=True)
class AggregationSettings:
    neighbor_feature_scale: float = 0.0
    self_loop_coefficient: float = 1.0
    duplicate_policy: str = "error"
    tolerance: float = 1e-12
    buckets: tuple[BucketDefinition, ...] = (
        BucketDefinition("low", 0, 1),
        BucketDefinition("medium", 2, 4),
        BucketDefinition("high", 5, None),
    )

    def bucket_for(self, degree: int) -> str:
        for bucket in self.buckets:
            if bucket.contains(degree):
                return bucket.name
        raise ValueError(f"degree {degree} is outside the declared bucket ranges")


@dataclass(frozen=True)
class PrecisionSettings:
    mode: str = "full"
    fraction_bits: int = 12
    accumulator_limit: float | tuple[float, ...] | None = 64.0
    compensated_sum: bool = True
    empty_neighborhood_contribution: tuple[float, ...] | None = None

    @property
    def quantum(self) -> float:
        return 2.0 ** (-self.fraction_bits)

    def limits_for(self, feature_dim: int) -> np.ndarray:
        if self.accumulator_limit is None:
            return np.full(feature_dim, np.inf, dtype=np.float64)
        if isinstance(self.accumulator_limit, tuple):
            if len(self.accumulator_limit) != feature_dim:
                raise ValueError("precision.accumulator_limit vector length must match features")
            values = np.asarray(self.accumulator_limit, dtype=np.float64)
        else:
            values = np.full(feature_dim, float(self.accumulator_limit), dtype=np.float64)
        if np.any(values <= 0) or not np.all(np.isfinite(values)):
            raise ValueError("precision.accumulator_limit must be finite and positive")
        return values


@dataclass
class AdjacencyEntry:
    neighbor_id: ScalarId
    edge_id: ScalarId
    adjacency_index: int
    raw: dict[str, Any]


@dataclass
class NodeRecord:
    node_id: ScalarId
    features: np.ndarray
    degree: int
    adjacency: list[AdjacencyEntry] = field(default_factory=list)

    def sorted_adjacency(self) -> list[AdjacencyEntry]:
        return sorted(
            self.adjacency,
            key=lambda entry: (
                stable_id_key(entry.neighbor_id),
                stable_id_key(entry.edge_id),
                entry.adjacency_index,
            ),
        )


@dataclass
class EdgeRecord:
    edge_id: ScalarId
    source: ScalarId
    target: ScalarId
    features: np.ndarray
    weight: float


@dataclass
class GraphRecord:
    graph_id: str
    name: str
    nodes: dict[ScalarId, NodeRecord]
    edges: dict[ScalarId, EdgeRecord]
    feature_dim: int
    settings: AggregationSettings
    precision: PrecisionSettings
    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    duplicate_findings: list[dict[str, Any]] = field(default_factory=list)

    @property
    def valid(self) -> bool:
        return not self.errors

    def sorted_node_ids(self) -> list[ScalarId]:
        return sorted(self.nodes, key=stable_id_key)


@dataclass
class Catalog:
    path: Path
    settings: AggregationSettings
    precision: PrecisionSettings
    graphs: list[GraphRecord]
    errors: list[dict[str, Any]] = field(default_factory=list)
    update_pairs: list[dict[str, Any]] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)

    def graph_by_id(self, graph_id: str) -> GraphRecord:
        for graph in self.graphs:
            if graph.graph_id == graph_id:
                return graph
        raise KeyError(graph_id)


def _parse_buckets(raw: Any) -> tuple[BucketDefinition, ...]:
    if raw is None:
        return AggregationSettings().buckets
    if not isinstance(raw, list) or not raw:
        raise ValueError("aggregation.buckets must be a non-empty list")
    buckets: list[BucketDefinition] = []
    names: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("each bucket must be an object")
        name = item.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("bucket.name must be a non-empty string")
        if name in names:
            raise ValueError(f"duplicate bucket name {name!r}")
        names.add(name)
        minimum = int(item["min_degree"])
        maximum = item.get("max_degree")
        maximum = None if maximum is None else int(maximum)
        if minimum < 0 or (maximum is not None and maximum < minimum):
            raise ValueError(f"invalid degree range for bucket {name!r}")
        buckets.append(BucketDefinition(name, minimum, maximum))
    for left, right in zip(buckets, buckets[1:]):
        if left.max_degree is None or right.min_degree != left.max_degree + 1:
            raise ValueError("bucket degree ranges must be contiguous and ordered")
    if buckets[0].min_degree != 0 or buckets[-1].max_degree is not None:
        raise ValueError("bucket ranges must cover all non-negative degrees")
    return tuple(buckets)


def _parse_settings(raw: dict[str, Any] | None) -> AggregationSettings:
    raw = raw or {}
    policy = str(raw.get("duplicate_policy", "error")).lower()
    if policy == "keep":
        policy = "dedupe"
    if policy not in {"error", "dedupe", "merge"}:
        raise ValueError("duplicate_policy must be error, dedupe, or merge")
    tolerance = float(raw.get("tolerance", 1e-12))
    if tolerance < 0 or not math.isfinite(tolerance):
        raise ValueError("tolerance must be finite and non-negative")
    neighbor_scale = float(raw.get("neighbor_feature_scale", 0.0))
    self_loop_coefficient = float(raw.get("self_loop_coefficient", 1.0))
    if not math.isfinite(neighbor_scale):
        raise ValueError("neighbor_feature_scale must be finite")
    if not math.isfinite(self_loop_coefficient):
        raise ValueError("self_loop_coefficient must be finite")
    return AggregationSettings(
        neighbor_feature_scale=neighbor_scale,
        self_loop_coefficient=self_loop_coefficient,
        duplicate_policy=policy,
        tolerance=tolerance,
        buckets=_parse_buckets(raw.get("buckets")),
    )


def _parse_precision(raw: dict[str, Any] | None) -> PrecisionSettings:
    raw = raw or {}
    mode = str(raw.get("mode", "full")).lower()
    if mode not in {"full", "low"}:
        raise ValueError("precision.mode must be full or low")
    fraction_bits = int(raw.get("fraction_bits", 12))
    if fraction_bits < 0 or fraction_bits > 52:
        raise ValueError("precision.fraction_bits must be between 0 and 52")
    limit_raw = raw.get("accumulator_limit", 64.0)
    if isinstance(limit_raw, list):
        limit: float | tuple[float, ...] | None = tuple(float(item) for item in limit_raw)
    elif limit_raw is None:
        limit = None
    else:
        limit = float(limit_raw)
    empty_raw = raw.get("empty_neighborhood_contribution")
    if empty_raw is None:
        empty = None
    else:
        if not isinstance(empty_raw, list) or not empty_raw:
            raise ValueError("precision.empty_neighborhood_contribution must be a non-empty list")
        empty = tuple(float(item) for item in empty_raw)
        if not all(math.isfinite(item) for item in empty):
            raise ValueError("precision.empty_neighborhood_contribution must be finite")
    return PrecisionSettings(
        mode=mode,
        fraction_bits=fraction_bits,
        accumulator_limit=limit,
        compensated_sum=bool(raw.get("compensated_sum", True)),
        empty_neighborhood_contribution=empty,
    )


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _adjacency_items(graph_raw: dict[str, Any]) -> dict[ScalarId, list[dict[str, Any]]]:
    """Read node-local adjacency, while accepting a graph-level CSR-like list."""
    result: dict[ScalarId, list[dict[str, Any]]] = {}
    top_adjacency = graph_raw.get("adjacency")
    if isinstance(top_adjacency, list):
        for block in top_adjacency:
            if not isinstance(block, dict) or "node" not in block:
                continue
            try:
                node_id = _as_scalar_id(block["node"])
            except ValueError:
                continue
            result[node_id] = list(block.get("neighbors", []))
    elif isinstance(top_adjacency, dict):
        for node_raw, neighbors in top_adjacency.items():
            try:
                node_id = _as_scalar_id(node_raw if not isinstance(node_raw, str) else node_raw)
            except ValueError:
                continue
            result[node_id] = list(neighbors)
    return result


def _normalize_adjacency_entry(
    raw: Any,
    *,
    graph_id: str,
    node_id: ScalarId,
    index: int,
    neighbors: Iterable[ScalarId],
    edges: dict[ScalarId, EdgeRecord],
    errors: list[dict[str, Any]],
) -> AdjacencyEntry | None:
    if not isinstance(raw, dict):
        errors.append(
            error_object(
                "INVALID_ADJACENCY_ENTRY",
                "adjacency entry must be an object",
                molecule_id=graph_id,
                node_id=node_id,
                adjacency_index=index,
            )
        )
        return None
    neighbor_raw = raw.get("neighbor", raw.get("node"))
    edge_raw = raw.get("edge")
    if neighbor_raw is None or edge_raw is None:
        errors.append(
            error_object(
                "INVALID_ADJACENCY_ENTRY",
                "adjacency entry requires neighbor and edge fields",
                molecule_id=graph_id,
                node_id=node_id,
                adjacency_index=index,
            )
        )
        return None
    try:
        neighbor_id = _as_scalar_id(neighbor_raw)
        edge_id = _as_scalar_id(edge_raw)
    except ValueError as exc:
        errors.append(
            error_object(
                "INVALID_ADJACENCY_ID",
                str(exc),
                molecule_id=graph_id,
                node_id=node_id,
                adjacency_index=index,
            )
        )
        return None
    edge = edges.get(edge_id)
    if edge is None:
        errors.append(
            error_object(
                "DANGLING_EDGE_ID",
                "adjacency references an edge id that is not in the edge table",
                molecule_id=graph_id,
                node_id=node_id,
                adjacency_index=index,
                edge_id=edge_id,
                neighbor_id=neighbor_id,
            )
        )
    if neighbor_id not in neighbors:
        errors.append(
            error_object(
                "NEIGHBOR_OUT_OF_RANGE",
                "adjacency references a node id that is not in the node table",
                molecule_id=graph_id,
                node_id=node_id,
                adjacency_index=index,
                edge_id=edge_id,
                neighbor_id=neighbor_id,
            )
        )
    if edge is not None:
        endpoint_ok = (edge.source == node_id and edge.target == neighbor_id) or (
            edge.target == node_id and edge.source == neighbor_id
        )
        if not endpoint_ok:
            errors.append(
                error_object(
                    "EDGE_ENDPOINT_MISMATCH",
                    "edge endpoints do not match the adjacency entry",
                    molecule_id=graph_id,
                    node_id=node_id,
                    adjacency_index=index,
                    edge_id=edge_id,
                    neighbor_id=neighbor_id,
                    edge_source=edge.source,
                    edge_target=edge.target,
                )
            )
    return AdjacencyEntry(
        neighbor_id=neighbor_id,
        edge_id=edge_id,
        adjacency_index=index,
        raw=raw,
    )


def _detect_duplicate_edges(graph: GraphRecord) -> None:
    for node_id in graph.sorted_node_ids():
        node = graph.nodes[node_id]
        grouped: dict[ScalarId, list[AdjacencyEntry]] = {}
        for entry in node.sorted_adjacency():
            grouped.setdefault(entry.neighbor_id, []).append(entry)
        for neighbor_id in sorted(grouped, key=stable_id_key):
            entries = grouped[neighbor_id]
            if len(entries) < 2:
                continue
            finding = error_object(
                "DUPLICATE_EDGE",
                "multiple adjacency entries connect the same node pair",
                molecule_id=graph.graph_id,
                node_id=node_id,
                neighbor_id=neighbor_id,
                adjacency_indices=[entry.adjacency_index for entry in entries],
                edge_ids=[entry.edge_id for entry in entries],
                is_self_loop=neighbor_id == node_id,
                policy=graph.settings.duplicate_policy,
            )
            if graph.settings.duplicate_policy == "error":
                finding["severity"] = "error"
                graph.errors.append(finding)
            else:
                finding["severity"] = "warning"
                finding["resolution"] = (
                    "kept the lowest edge-id contribution"
                    if graph.settings.duplicate_policy == "dedupe"
                    else "merged all edge contributions once for this node pair"
                )
                graph.warnings.append(finding)
            graph.duplicate_findings.append(finding)


def _parse_graph(
    graph_raw: dict[str, Any],
    *,
    index: int,
    base_settings: AggregationSettings,
    base_precision: PrecisionSettings,
) -> GraphRecord:
    graph_id_raw = graph_raw.get("id", graph_raw.get("molecule_id", f"graph_{index}"))
    graph_id = str(graph_id_raw)
    name = str(graph_raw.get("name", graph_id))
    override = graph_raw.get("config", {})
    if not isinstance(override, dict):
        raise ValueError(f"graph {graph_id}: config must be an object")
    merged_override = _deep_merge(
        {"aggregation": {}, "precision": {}},
        override,
    )
    if not isinstance(merged_override.get("aggregation", {}), dict):
        raise ValueError(f"graph {graph_id}: config.aggregation must be an object")
    if not isinstance(merged_override.get("precision", {}), dict):
        raise ValueError(f"graph {graph_id}: config.precision must be an object")
    settings = _parse_settings(
        _deep_merge(
            {
                "neighbor_feature_scale": base_settings.neighbor_feature_scale,
                "self_loop_coefficient": base_settings.self_loop_coefficient,
                "duplicate_policy": base_settings.duplicate_policy,
                "tolerance": base_settings.tolerance,
                "buckets": [
                    {"name": bucket.name, "min_degree": bucket.min_degree, "max_degree": bucket.max_degree}
                    for bucket in base_settings.buckets
                ],
            },
            merged_override.get("aggregation", {}),
        )
    )
    precision = _parse_precision(
        _deep_merge(
            {
                "mode": base_precision.mode,
                "fraction_bits": base_precision.fraction_bits,
                "accumulator_limit": (
                    None
                    if base_precision.accumulator_limit is None
                    else list(base_precision.accumulator_limit)
                    if isinstance(base_precision.accumulator_limit, tuple)
                    else base_precision.accumulator_limit
                ),
                "compensated_sum": base_precision.compensated_sum,
                "empty_neighborhood_contribution": (
                    None
                    if base_precision.empty_neighborhood_contribution is None
                    else list(base_precision.empty_neighborhood_contribution)
                ),
            },
            merged_override.get("precision", {}),
        )
    )
    errors: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    nodes: dict[ScalarId, NodeRecord] = {}
    edges: dict[ScalarId, EdgeRecord] = {}
    pending_adjacency: dict[ScalarId, list[Any]] = {}
    feature_dim: int | None = None
    top_adjacency = _adjacency_items(graph_raw)

    raw_nodes = graph_raw.get("nodes")
    if not isinstance(raw_nodes, list):
        raise ValueError(f"graph {graph_id}: nodes must be a list")
    for node_index, node_raw in enumerate(raw_nodes):
        if not isinstance(node_raw, dict):
            errors.append(
                error_object(
                    "INVALID_NODE",
                    "node must be an object",
                    molecule_id=graph_id,
                    node_id=f"nodes[{node_index}]",
                )
            )
            continue
        try:
            node_id = _as_scalar_id(node_raw.get("id"))
        except ValueError as exc:
            errors.append(
                error_object(
                    "INVALID_NODE_ID",
                    str(exc),
                    molecule_id=graph_id,
                    node_id=f"nodes[{node_index}]",
                )
            )
            continue
        if node_id in nodes:
            errors.append(
                error_object(
                    "DUPLICATE_NODE_ID",
                    "node id appears more than once",
                    molecule_id=graph_id,
                    node_id=node_id,
                )
            )
            continue
        features = _as_float_vector(
            node_raw.get("features"),
            where=f"{graph_id}:node:{node_id}",
            errors=errors,
        )
        if features.size:
            if feature_dim is None:
                feature_dim = int(features.size)
            elif features.size != feature_dim:
                errors.append(
                    error_object(
                        "FEATURE_DIM_MISMATCH",
                        f"node feature dimension {features.size} differs from graph dimension {feature_dim}",
                        molecule_id=graph_id,
                        node_id=node_id,
                    )
                )
        degree_raw = node_raw.get("degree")
        if isinstance(degree_raw, bool) or not isinstance(degree_raw, int) or degree_raw < 0:
            errors.append(
                error_object(
                    "INVALID_DEGREE",
                    "node degree must be a non-negative integer",
                    molecule_id=graph_id,
                    node_id=node_id,
                )
            )
            degree = 0
        else:
            degree = degree_raw
        adjacency_raw = node_raw.get("adjacency", top_adjacency.get(node_id, []))
        if not isinstance(adjacency_raw, list):
            errors.append(
                error_object(
                    "INVALID_ADJACENCY",
                    "node adjacency must be a list",
                    molecule_id=graph_id,
                    node_id=node_id,
                )
            )
            adjacency_raw = []
        nodes[node_id] = NodeRecord(
            node_id=node_id,
            features=features,
            degree=degree,
            adjacency=[],
        )
        pending_adjacency[node_id] = adjacency_raw
        if degree != len(adjacency_raw):
            errors.append(
                error_object(
                    "DEGREE_MISMATCH",
                    f"declared degree {degree} does not match {len(adjacency_raw)} adjacency items",
                    molecule_id=graph_id,
                    node_id=node_id,
                    declared_degree=degree,
                    adjacency_count=len(adjacency_raw),
                )
            )

    raw_edges = graph_raw.get("edges")
    if not isinstance(raw_edges, list):
        raise ValueError(f"graph {graph_id}: edges must be a list")
    for edge_index, edge_raw in enumerate(raw_edges):
        if not isinstance(edge_raw, dict):
            errors.append(
                error_object(
                    "INVALID_EDGE",
                    "edge must be an object",
                    molecule_id=graph_id,
                    edge_id=f"edges[{edge_index}]",
                )
            )
            continue
        try:
            edge_id = _as_scalar_id(edge_raw.get("id"))
            source = _as_scalar_id(edge_raw.get("source"))
            target = _as_scalar_id(edge_raw.get("target"))
        except ValueError as exc:
            errors.append(
                error_object(
                    "INVALID_EDGE_ID",
                    str(exc),
                    molecule_id=graph_id,
                    edge_id=f"edges[{edge_index}]",
                )
            )
            continue
        if edge_id in edges:
            errors.append(
                error_object(
                    "DUPLICATE_EDGE_ID",
                    "edge id appears more than once",
                    molecule_id=graph_id,
                    edge_id=edge_id,
                )
            )
            continue
        features = _as_float_vector(
            edge_raw.get("features"),
            where=f"{graph_id}:edge:{edge_id}",
            errors=errors,
        )
        if features.size:
            if feature_dim is None:
                feature_dim = int(features.size)
            elif features.size != feature_dim:
                errors.append(
                    error_object(
                        "FEATURE_DIM_MISMATCH",
                        f"edge feature dimension {features.size} differs from graph dimension {feature_dim}",
                        molecule_id=graph_id,
                        edge_id=edge_id,
                    )
                )
        weight_raw = edge_raw.get("weight", 1.0)
        try:
            weight = float(weight_raw)
        except (TypeError, ValueError):
            weight = math.nan
        if not math.isfinite(weight):
            errors.append(
                error_object(
                    "INVALID_EDGE_WEIGHT",
                    "edge weight must be finite",
                    molecule_id=graph_id,
                    edge_id=edge_id,
                )
            )
            weight = 0.0
        for endpoint_name, endpoint in (("source", source), ("target", target)):
            if endpoint not in nodes:
                errors.append(
                    error_object(
                        "EDGE_ENDPOINT_OUT_OF_RANGE",
                        f"edge {endpoint_name} is not a node in this molecule",
                        molecule_id=graph_id,
                        edge_id=edge_id,
                    )
                )
        edges[edge_id] = EdgeRecord(
            edge_id=edge_id,
            source=source,
            target=target,
            features=features,
            weight=weight,
        )

    for node_id in sorted(pending_adjacency, key=stable_id_key):
        nodes[node_id].adjacency = [
            entry
            for entry_index, entry_raw in enumerate(pending_adjacency[node_id])
            if (
                entry := _normalize_adjacency_entry(
                    entry_raw,
                    graph_id=graph_id,
                    node_id=node_id,
                    index=entry_index,
                    neighbors=nodes,
                    edges=edges,
                    errors=errors,
                )
            )
            is not None
        ]

    if feature_dim is None:
        feature_dim = 1
        errors.append(
            error_object(
                "EMPTY_MOLECULE",
                "molecule must contain at least one node and edge feature dimension",
                molecule_id=graph_id,
            )
        )
    if precision.empty_neighborhood_contribution is None:
        empty = tuple(0.0 for _ in range(feature_dim))
    else:
        empty = precision.empty_neighborhood_contribution
        if len(empty) != feature_dim:
            errors.append(
                error_object(
                    "EMPTY_CONTRIBUTION_DIM_MISMATCH",
                    "empty-neighborhood contribution dimension must match node features",
                    molecule_id=graph_id,
                )
            )
        precision = PrecisionSettings(
            mode=precision.mode,
            fraction_bits=precision.fraction_bits,
            accumulator_limit=precision.accumulator_limit,
            compensated_sum=precision.compensated_sum,
            empty_neighborhood_contribution=empty,
        )

    referenced_edges: set[ScalarId] = set()
    for node in nodes.values():
        referenced_edges.update(entry.edge_id for entry in node.adjacency)
    for edge_id in sorted(edges, key=stable_id_key):
        if edge_id not in referenced_edges:
            warnings.append(
                error_object(
                    "UNREFERENCED_EDGE",
                    "edge exists in the edge table but no adjacency entry references it",
                    molecule_id=graph_id,
                    edge_id=edge_id,
                    severity="warning",
                )
            )

    graph = GraphRecord(
        graph_id=graph_id,
        name=name,
        nodes=nodes,
        edges=edges,
        feature_dim=feature_dim,
        settings=settings,
        precision=precision,
        errors=errors,
        warnings=warnings,
    )
    _detect_duplicate_edges(graph)
    graph.errors.sort(
        key=lambda item: (
            stable_id_key(item.get("node_id", "")),
            item.get("adjacency_index", -1),
            item["code"],
        )
    )
    graph.warnings.sort(
        key=lambda item: (
            stable_id_key(item.get("node_id", "")),
            item.get("adjacency_index", -1),
            stable_id_key(item.get("edge_id", "")),
            item["code"],
        )
    )
    return graph


def load_catalog(path: str | Path) -> Catalog:
    catalog_path = Path(path)
    with catalog_path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if not isinstance(raw, dict):
        raise ValueError("catalog root must be an object")
    settings = _parse_settings(raw.get("aggregation"))
    precision = _parse_precision(raw.get("precision"))
    raw_graphs = raw.get("graphs")
    if not isinstance(raw_graphs, list) or not raw_graphs:
        raise ValueError("catalog.graphs must be a non-empty list")
    graphs: list[GraphRecord] = []
    seen_graph_ids: set[str] = set()
    catalog_errors: list[dict[str, Any]] = []
    for index, graph_raw in enumerate(raw_graphs):
        if not isinstance(graph_raw, dict):
            raise ValueError(f"graphs[{index}] must be an object")
        graph = _parse_graph(
            graph_raw,
            index=index,
            base_settings=settings,
            base_precision=precision,
        )
        if graph.graph_id in seen_graph_ids:
            catalog_errors.append(
                error_object(
                    "DUPLICATE_GRAPH_ID",
                    "graph id appears more than once in the catalog",
                    molecule_id=graph.graph_id,
                )
            )
            continue
        seen_graph_ids.add(graph.graph_id)
        graphs.append(graph)
    update_pairs = raw.get("update_pairs", [])
    if not isinstance(update_pairs, list):
        raise ValueError("catalog.update_pairs must be a list")
    return Catalog(
        path=catalog_path,
        settings=settings,
        precision=precision,
        graphs=graphs,
        errors=catalog_errors,
        update_pairs=update_pairs,
        raw=raw,
    )
