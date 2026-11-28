"""Typed data model for monitoring events and platform topology."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable


EVENT_TYPES = {
    "startup",
    "shutdown",
    "reading_limit",
    "thermal_anomaly",
    "transport_interrupt",
    "calibration_due",
    "retransmit",
    "calibration_action",
    "recovery_confirm",
}

MARKER_TYPES = {
    "shutdown": "shutdown",
    "retransmit": "data_retransmission",
    "calibration_action": "calibration_action",
    "recovery_confirm": "recovery_confirmation",
    "calibration_due": "calibration_due",
    "transport_interrupt": "transport_interruption",
    "startup": "restart",
}

NODE_KINDS = {"lab", "gateway", "group", "instrument"}


@dataclass(frozen=True)
class Event:
    event_id: str
    node_id: str
    lab_id: str
    group_id: str
    event_type: str
    event_time: float
    arrival_seq: int
    value: float
    duration: float
    node_kind: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "node_id": self.node_id,
            "node_kind": self.node_kind,
            "lab_id": self.lab_id,
            "group_id": self.group_id,
            "event_type": self.event_type,
            "event_time": round(self.event_time, 6),
            "arrival_seq": self.arrival_seq,
            "value": round(self.value, 6),
            "duration": round(self.duration, 6),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Event":
        return cls(
            event_id=str(raw["event_id"]),
            node_id=str(raw["node_id"]),
            lab_id=str(raw.get("lab_id", "")),
            group_id=str(raw.get("group_id", "")),
            event_type=str(raw["event_type"]),
            event_time=float(raw["event_time"]),
            arrival_seq=int(raw["arrival_seq"]),
            value=float(raw.get("value", 0.0)),
            duration=float(raw.get("duration", 0.0)),
            node_kind=str(raw.get("node_kind", "")),
        )

    @property
    def canonical_key(self) -> tuple[float, int, str]:
        return (self.event_time, self.arrival_seq, self.event_id)


@dataclass(frozen=True)
class Edge:
    edge_id: str
    source: str
    target: str
    kind: str

    def to_dict(self) -> dict[str, str]:
        return {
            "edge_id": self.edge_id,
            "source": self.source,
            "target": self.target,
            "kind": self.kind,
        }

    def endpoints(self) -> tuple[str, str]:
        return (self.source, self.target)


@dataclass
class NodeRecord:
    node_id: str
    kind: str
    lab_id: str = ""
    group_id: str = ""
    gateway_id: str = ""
    instrument_id: str = ""
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class Topology:
    raw: dict[str, Any]
    nodes: dict[str, NodeRecord]
    edges: list[Edge]
    adjacency: dict[str, set[str]]
    edge_by_id: dict[str, Edge]
    window_width: float
    similarity_threshold: float
    _distance_cache: dict[tuple[str, str], float | None] = field(default_factory=dict, repr=False)

    def node_kind(self, node_id: str) -> str | None:
        node = self.nodes.get(node_id)
        return node.kind if node else None

    def distance(self, left: str, right: str) -> float | None:
        """Undirected shortest-path length, or None when disconnected."""
        if left == right:
            return 0.0
        cache_key = tuple(sorted((left, right)))
        if cache_key in self._distance_cache:
            return self._distance_cache[cache_key]
        if left not in self.nodes or right not in self.nodes:
            self._distance_cache[cache_key] = None
            return None

        seen = {left}
        frontier = [left]
        depth = 0
        found: float | None = None
        while frontier and found is None:
            depth += 1
            next_frontier: list[str] = []
            for node in frontier:
                for neighbor in self.adjacency.get(node, set()):
                    if neighbor in seen:
                        continue
                    if neighbor == right:
                        found = float(depth)
                        break
                    seen.add(neighbor)
                    next_frontier.append(neighbor)
                if found is not None:
                    break
            frontier = next_frontier
        self._distance_cache[cache_key] = found
        return found

    def gateway_of(self, node_id: str) -> str | None:
        if node_id not in self.nodes:
            return None
        node = self.nodes[node_id]
        if node.kind == "gateway":
            return node.node_id
        if node.gateway_id:
            return node.gateway_id
        if node.kind == "instrument":
            for neighbor in self.adjacency.get(node_id, set()):
                if self.nodes[neighbor].kind == "gateway":
                    return neighbor
        if node.kind == "group":
            for neighbor in self.adjacency.get(node_id, set()):
                if self.nodes[neighbor].kind == "gateway":
                    return neighbor
        return None

    def gateway_distance(self, left_event_node: str, right_event_node: str) -> float | None:
        left_gateway = self.gateway_of(left_event_node)
        right_gateway = self.gateway_of(right_event_node)
        if left_gateway is None or right_gateway is None:
            return None
        return self.distance(left_gateway, right_gateway)

    def gateway_connected(self, left_event_node: str, right_event_node: str) -> bool:
        return self.gateway_distance(left_event_node, right_event_node) is not None

    def connected_gateway_component(self, gateway_id: str) -> tuple[str, ...]:
        if gateway_id not in self.nodes or self.nodes[gateway_id].kind != "gateway":
            return tuple()
        seen = {gateway_id}
        frontier = [gateway_id]
        gateways = {gateway_id}
        while frontier:
            current = frontier.pop()
            for neighbor in self.adjacency.get(current, set()):
                if neighbor in seen:
                    continue
                seen.add(neighbor)
                if self.nodes[neighbor].kind == "gateway":
                    gateways.add(neighbor)
                frontier.append(neighbor)
        return tuple(sorted(gateways))

    def lane_component_label(self, gateway_ids: Iterable[str]) -> str:
        ids = sorted({g for g in gateway_ids if g in self.nodes})
        if not ids:
            return "NO-GATEWAY"
        component = self.connected_gateway_component(ids[0])
        if component:
            ids = sorted(set(ids) | set(component))
        return "NET:" + "|".join(ids)

    def expected_edge(self, left: str, right: str) -> str:
        return "E-" + "-".join(sorted((left, right)))

    def components(self) -> list[list[str]]:
        remaining = set(self.nodes)
        result: list[list[str]] = []
        while remaining:
            start = min(remaining)
            seen = {start}
            frontier = [start]
            while frontier:
                current = frontier.pop()
                for neighbor in self.adjacency.get(current, set()):
                    if neighbor not in seen:
                        seen.add(neighbor)
                        frontier.append(neighbor)
            remaining -= seen
            result.append(sorted(seen))
        return result


@dataclass
class WindowSeed:
    """Members produced by agglomerative clustering before the split audit."""

    window_index: int
    provisional_id: str
    members: tuple[Event, ...]


@dataclass
class Cluster:
    cluster_id: str
    window_index: int
    members: tuple[Event, ...]
    aggregate: dict[str, Any]
    propagation: dict[str, Any]
    origin_cluster_id: str = ""
    split_records: tuple[dict[str, Any], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "cluster_id": self.cluster_id,
            "window_index": self.window_index,
            "origin_cluster_id": self.origin_cluster_id or self.cluster_id,
            "members": [event.to_dict() for event in self.members],
            "member_event_ids": [event.event_id for event in self.members],
            "member_count": len(self.members),
            "aggregate": self.aggregate,
            "propagation": self.propagation,
            "split_records": list(self.split_records),
        }
