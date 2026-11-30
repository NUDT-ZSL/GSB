from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from typing import Sequence

import numpy as np

from .schema import (
    AdjacencyEntry,
    AggregationSettings,
    GraphRecord,
    NodeRecord,
    PrecisionSettings,
    ScalarId,
    stable_id_key,
)


@dataclass(frozen=True)
class NeighborhoodUnit:
    """One logical neighbor after parallel-edge handling.

    The unit contains identifiers only. Edge feature vectors are fetched and
    reduced inside the neighborhood scan; no message matrix is materialized.
    """

    neighbor_id: ScalarId
    edge_ids: tuple[ScalarId, ...]
    adjacency_indices: tuple[int, ...]
    is_self_loop: bool
    is_duplicate: bool


@dataclass
class BucketPlan:
    name: str
    min_degree: int
    max_degree: int | None
    node_ids: list[ScalarId]
    offsets: list[int]
    units: list[NeighborhoodUnit]
    stats: dict[str, object]


@dataclass
class PlanResult:
    buckets: dict[str, BucketPlan]
    bucket_order: list[str]
    elapsed_seconds: float
    node_count: int
    unit_count: int

    def ordered_buckets(self, order: Sequence[str] | None = None) -> list[BucketPlan]:
        requested = list(order) if order is not None else list(self.bucket_order)
        if len(requested) != len(self.buckets) or set(requested) != set(self.buckets):
            raise ValueError("bucket traversal order must be a permutation of all bucket names")
        return [self.buckets[name] for name in requested]


@dataclass
class NodeAggregation:
    node_id: ScalarId
    degree: int
    bucket: str
    aggregate: np.ndarray
    neighborhood_items: int
    raw_adjacency_items: int
    edge_feature_fetches: int
    empty_neighborhood: bool
    empty_contribution_applied: bool
    self_loop_present: bool
    self_loop_units: int
    self_loop_contribution: np.ndarray
    duplicate_present: bool
    duplicate_units: int
    duplicate_edge_ids: tuple[ScalarId, ...]
    quantization: dict[str, object] = field(default_factory=dict)


@dataclass
class AggregationResult:
    nodes: dict[ScalarId, NodeAggregation]
    elapsed_seconds: float
    scan_items: int
    raw_adjacency_items: int
    edge_feature_fetches: int
    accumulator_allocations: int
    saturation_events: int
    saturated_components: int
    max_abs_deviation_vs_full: float
    mode: str


def _node_units(node: NodeRecord, settings: AggregationSettings) -> list[NeighborhoodUnit]:
    grouped: dict[ScalarId, list[AdjacencyEntry]] = {}
    for entry in node.sorted_adjacency():
        grouped.setdefault(entry.neighbor_id, []).append(entry)
    units: list[NeighborhoodUnit] = []
    for neighbor_id in sorted(grouped, key=stable_id_key):
        entries = grouped[neighbor_id]
        if len(entries) > 1 and settings.duplicate_policy == "error":
            raise ValueError(
                f"graph contains duplicate edges at node {node.node_id!r} "
                "but duplicate_policy is 'error'"
            )
        if settings.duplicate_policy == "dedupe":
            selected = entries[:1]
            edge_ids = tuple(entry.edge_id for entry in selected)
        else:
            unique_edge_ids: list[ScalarId] = []
            for entry in sorted(entries, key=lambda item: stable_id_key(item.edge_id)):
                if entry.edge_id not in unique_edge_ids:
                    unique_edge_ids.append(entry.edge_id)
            edge_ids = tuple(unique_edge_ids)
        units.append(
            NeighborhoodUnit(
                neighbor_id=neighbor_id,
                edge_ids=edge_ids,
                adjacency_indices=tuple(entry.adjacency_index for entry in entries),
                is_self_loop=neighbor_id == node.node_id,
                is_duplicate=len(entries) > 1,
            )
        )
    return units


def _bucket_stats(
    name: str,
    minimum: int,
    maximum: int | None,
    node_ids: list[ScalarId],
    degrees: list[int],
    unit_count: int,
    raw_count: int,
) -> dict[str, object]:
    if not node_ids:
        return {
            "name": name,
            "declared_degree_range": {"min": minimum, "max": maximum},
            "node_count": 0,
            "neighborhood_items": 0,
            "raw_adjacency_items": 0,
            "min_observed_degree": None,
            "max_observed_degree": None,
            "max_degree_spread": 0,
            "allocated_flat_slots": 0,
            "dense_padded_slots": 0,
            "padding_saved_vs_dense": 0,
            "dense_utilization": None,
        }
    minimum_observed = min(degrees)
    maximum_observed = max(degrees)
    dense_slots = len(node_ids) * maximum_observed
    return {
        "name": name,
        "declared_degree_range": {"min": minimum, "max": maximum},
        "node_count": len(node_ids),
        "neighborhood_items": unit_count,
        "raw_adjacency_items": raw_count,
        "min_observed_degree": minimum_observed,
        "max_observed_degree": maximum_observed,
        "max_degree_spread": maximum_observed - minimum_observed,
        "allocated_flat_slots": unit_count,
        "dense_padded_slots": dense_slots,
        "padding_saved_vs_dense": dense_slots - unit_count,
        "dense_utilization": (unit_count / dense_slots) if dense_slots else None,
    }


def build_bucket_plan(graph: GraphRecord, settings: AggregationSettings | None = None) -> PlanResult:
    """Build variable-length neighborhoods grouped by declared degree."""
    started = time.perf_counter()
    settings = settings or graph.settings
    units_by_node = {node_id: _node_units(graph.nodes[node_id], settings) for node_id in graph.sorted_node_ids()}
    buckets: dict[str, BucketPlan] = {}
    for definition in settings.buckets:
        members = [
            node_id
            for node_id in graph.sorted_node_ids()
            if definition.contains(graph.nodes[node_id].degree)
        ]
        members.sort(key=lambda node_id: (graph.nodes[node_id].degree, stable_id_key(node_id)))
        offsets = [0]
        flat_units: list[NeighborhoodUnit] = []
        for node_id in members:
            flat_units.extend(units_by_node[node_id])
            offsets.append(len(flat_units))
        degrees = [graph.nodes[node_id].degree for node_id in members]
        raw_count = sum(len(graph.nodes[node_id].adjacency) for node_id in members)
        buckets[definition.name] = BucketPlan(
            name=definition.name,
            min_degree=definition.min_degree,
            max_degree=definition.max_degree,
            node_ids=members,
            offsets=offsets,
            units=flat_units,
            stats=_bucket_stats(
                definition.name,
                definition.min_degree,
                definition.max_degree,
                members,
                degrees,
                len(flat_units),
                raw_count,
            ),
        )
    covered = sum(bucket.stats["node_count"] for bucket in buckets.values())
    if covered != len(graph.nodes):
        missing = [
            str(node_id)
            for node_id in graph.sorted_node_ids()
            if not any(definition.contains(graph.nodes[node_id].degree) for definition in settings.buckets)
        ]
        raise ValueError(f"nodes outside configured degree buckets: {', '.join(missing)}")
    return PlanResult(
        buckets=buckets,
        bucket_order=[definition.name for definition in settings.buckets],
        elapsed_seconds=time.perf_counter() - started,
        node_count=len(graph.nodes),
        unit_count=sum(len(bucket.units) for bucket in buckets.values()),
    )


def quantize_fixed(values: np.ndarray, fraction_bits: int) -> np.ndarray:
    """Round to a binary fixed-point grid using deterministic ties-to-even."""
    quantum = 2.0 ** (-fraction_bits)
    scaled = np.rint(np.asarray(values, dtype=np.float64) / quantum)
    return scaled * quantum


def _contribution(
    graph: GraphRecord,
    unit: NeighborhoodUnit,
    settings: AggregationSettings,
) -> np.ndarray:
    """Fetch and reduce one logical neighbor's messages in local storage."""
    message = np.zeros(graph.feature_dim, dtype=np.float64)
    for edge_id in unit.edge_ids:
        edge = graph.edges[edge_id]
        message = message + edge.features * edge.weight
    if settings.neighbor_feature_scale != 0.0:
        message = message + graph.nodes[unit.neighbor_id].features * settings.neighbor_feature_scale
    if unit.is_self_loop:
        message = message * settings.self_loop_coefficient
    return message


def _aggregate_plan_impl(
    graph: GraphRecord,
    plan: PlanResult,
    settings: AggregationSettings,
    precision: PrecisionSettings,
    *,
    bucket_order: Sequence[str] | None,
    low_precision: bool,
    full_baseline: dict[ScalarId, np.ndarray] | None,
) -> AggregationResult:
    started = time.perf_counter()
    limits = precision.limits_for(graph.feature_dim)
    empty = np.asarray(
        precision.empty_neighborhood_contribution
        if precision.empty_neighborhood_contribution is not None
        else tuple(0.0 for _ in range(graph.feature_dim)),
        dtype=np.float64,
    )
    results: dict[ScalarId, NodeAggregation] = {}
    scan_items = 0
    raw_items = 0
    edge_fetches = 0
    allocations = 0
    saturation_events = 0
    saturated_components = 0
    max_deviation = 0.0
    quantum = precision.quantum

    for bucket in plan.ordered_buckets(bucket_order):
        for local_index, node_id in enumerate(bucket.node_ids):
            if node_id not in graph.nodes:
                continue
            node = graph.nodes[node_id]
            units = bucket.units[bucket.offsets[local_index] : bucket.offsets[local_index + 1]]
            allocated = np.array(empty if not units else np.zeros(graph.feature_dim), dtype=np.float64)
            if low_precision:
                allocated = quantize_fixed(allocated, precision.fraction_bits)
            compensation = np.zeros(graph.feature_dim, dtype=np.float64)
            allocations += 1

            self_loop_units = 0
            self_loop_contribution = np.zeros(graph.feature_dim, dtype=np.float64)
            duplicate_units = 0
            duplicate_edge_ids: list[ScalarId] = []
            node_saturation_events = 0
            node_saturated_components = 0
            node_rounding_steps = 0

            for unit in units:
                scan_items += 1
                raw_items += len(unit.adjacency_indices)
                edge_fetches += len(unit.edge_ids)
                message = _contribution(graph, unit, settings)
                if unit.is_self_loop:
                    self_loop_units += 1
                    self_loop_contribution = self_loop_contribution + message
                if unit.is_duplicate:
                    duplicate_units += 1
                    duplicate_edge_ids.extend(unit.edge_ids)

                if low_precision:
                    message = quantize_fixed(message, precision.fraction_bits)
                    node_rounding_steps += 1
                    if precision.compensated_sum:
                        corrected = message - compensation
                        tentative = allocated + corrected
                        compensation = (tentative - allocated) - corrected
                    else:
                        tentative = allocated + message
                    allocated = quantize_fixed(tentative, precision.fraction_bits)
                    over = np.abs(allocated) > limits
                    if np.any(over):
                        node_saturation_events += 1
                        node_saturated_components += int(np.count_nonzero(over))
                        allocated = np.clip(allocated, -limits, limits)
                else:
                    allocated = allocated + message

            if low_precision and not units:
                node_rounding_steps = 0
            if low_precision and full_baseline is not None:
                deviation = np.max(np.abs(allocated - full_baseline[node_id])) if graph.feature_dim else 0.0
                max_deviation = max(max_deviation, float(deviation))
                rounding_bound = (
                    0.5 * quantum if node_rounding_steps == 0 else node_rounding_steps * quantum
                )
                saturation_applicable = node_saturation_events == 0
                quantization = {
                    "fraction_bits": precision.fraction_bits,
                    "quantum": quantum,
                    "compensated_sum": precision.compensated_sum,
                    "rounding_steps": node_rounding_steps,
                    "theoretical_rounding_error_bound": rounding_bound,
                    "max_abs_deviation_vs_full_precision": float(deviation),
                    "within_rounding_bound": bool(
                        saturation_applicable and float(deviation) <= rounding_bound + 1e-15
                    ),
                    "saturation_events": node_saturation_events,
                    "saturated_components": node_saturated_components,
                    "accumulator_limit": (
                        None if not np.all(np.isfinite(limits)) else limits.tolist()
                    ),
                }
            else:
                quantization = {}
            saturation_events += node_saturation_events
            saturated_components += node_saturated_components
            results[node_id] = NodeAggregation(
                node_id=node_id,
                degree=node.degree,
                bucket=bucket.name,
                aggregate=allocated,
                neighborhood_items=len(units),
                raw_adjacency_items=sum(len(unit.adjacency_indices) for unit in units),
                edge_feature_fetches=sum(len(unit.edge_ids) for unit in units),
                empty_neighborhood=not units,
                empty_contribution_applied=not units,
                self_loop_present=self_loop_units > 0,
                self_loop_units=self_loop_units,
                self_loop_contribution=self_loop_contribution,
                duplicate_present=duplicate_units > 0,
                duplicate_units=duplicate_units,
                duplicate_edge_ids=tuple(sorted(set(duplicate_edge_ids), key=stable_id_key)),
                quantization=quantization,
            )
    return AggregationResult(
        nodes=results,
        elapsed_seconds=time.perf_counter() - started,
        scan_items=scan_items,
        raw_adjacency_items=raw_items,
        edge_feature_fetches=edge_fetches,
        accumulator_allocations=allocations,
        saturation_events=saturation_events,
        saturated_components=saturated_components,
        max_abs_deviation_vs_full=max_deviation,
        mode="low" if low_precision else "full",
    )


def aggregate_with_plan(
    graph: GraphRecord,
    plan: PlanResult,
    *,
    precision: PrecisionSettings | None = None,
    low_precision: bool = False,
    bucket_order: Sequence[str] | None = None,
    full_baseline: dict[ScalarId, np.ndarray] | None = None,
) -> AggregationResult:
    """Run the fused one-pass scan over a bucket plan.

    Every contribution is fetched from the edge table and added to the current
    node's accumulator immediately. The only per-neighborhood temporary is one
    feature-sized message vector.
    """
    if not graph.valid:
        raise ValueError(f"graph {graph.graph_id!r} did not pass validation")
    precision = precision or graph.precision
    if low_precision and full_baseline is None:
        full_result = _aggregate_plan_impl(
            graph,
            plan,
            graph.settings,
            full_precision_settings(graph),
            bucket_order=bucket_order,
            low_precision=False,
            full_baseline=None,
        )
        full_baseline = {node_id: node.aggregate for node_id, node in full_result.nodes.items()}
    return _aggregate_plan_impl(
        graph,
        plan,
        graph.settings,
        precision,
        bucket_order=bucket_order,
        low_precision=low_precision,
        full_baseline=full_baseline,
    )


def full_precision_settings(graph: GraphRecord) -> PrecisionSettings:
    return PrecisionSettings(
        mode="full",
        fraction_bits=graph.precision.fraction_bits,
        accumulator_limit=None,
        compensated_sum=False,
        empty_neighborhood_contribution=graph.precision.empty_neighborhood_contribution,
    )


def naive_reference(graph: GraphRecord) -> dict[ScalarId, np.ndarray]:
    """Independent per-neighborhood loop used as the comparison oracle.

    This routine deliberately does not consume a bucket plan. It walks each
    node's adjacency directly and uses plain Python/NumPy accumulation.
    """
    output: dict[ScalarId, np.ndarray] = {}
    empty = np.asarray(
        graph.precision.empty_neighborhood_contribution
        if graph.precision.empty_neighborhood_contribution is not None
        else tuple(0.0 for _ in range(graph.feature_dim)),
        dtype=np.float64,
    )
    for node_id in graph.sorted_node_ids():
        node = graph.nodes[node_id]
        total = empty.copy() if not node.adjacency else np.zeros(graph.feature_dim, dtype=np.float64)
        entries = sorted(
            node.adjacency,
            key=lambda item: (
                stable_id_key(item.neighbor_id),
                stable_id_key(item.edge_id),
                item.adjacency_index,
            ),
        )
        cursor = 0
        while cursor < len(entries):
            neighbor_id = entries[cursor].neighbor_id
            group: list[AdjacencyEntry] = []
            while cursor < len(entries) and entries[cursor].neighbor_id == neighbor_id:
                group.append(entries[cursor])
                cursor += 1
            if len(group) > 1 and graph.settings.duplicate_policy == "error":
                raise ValueError("naive reference received a graph with duplicate edges")
            selected = group[:1] if graph.settings.duplicate_policy == "dedupe" else group
            if graph.settings.duplicate_policy == "dedupe":
                selected = sorted(selected, key=lambda item: stable_id_key(item.edge_id))
            else:
                unique: list[AdjacencyEntry] = []
                for entry in sorted(selected, key=lambda item: stable_id_key(item.edge_id)):
                    if not any(existing.edge_id == entry.edge_id for existing in unique):
                        unique.append(entry)
                selected = unique
            local = np.zeros(graph.feature_dim, dtype=np.float64)
            for entry in selected:
                edge = graph.edges[entry.edge_id]
                local = local + edge.features * edge.weight
            if graph.settings.neighbor_feature_scale != 0.0:
                local = local + graph.nodes[neighbor_id].features * graph.settings.neighbor_feature_scale
            if neighbor_id == node_id:
                local = local * graph.settings.self_loop_coefficient
            total = total + local
        output[node_id] = total
    return output


def aggregation_fingerprint(values: dict[ScalarId, np.ndarray]) -> str:
    digest = hashlib.sha256()
    for node_id in sorted(values, key=stable_id_key):
        digest.update(repr(node_id).encode("utf-8"))
        digest.update(b"\0")
        for component in np.asarray(values[node_id], dtype=np.float64):
            digest.update(float(component).hex().encode("ascii"))
            digest.update(b",")
        digest.update(b"\n")
    return digest.hexdigest()
