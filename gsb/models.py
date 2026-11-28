from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Terminal:
    terminal_id: str
    vehicle_type: str
    plate: str
    home_access_point_id: str
    serving_access_point_ids: tuple[str, ...]


@dataclass(frozen=True)
class Link:
    link_id: str
    node_a: str
    node_b: str
    kind: str
    base_delay_us: float
    capacity_mbps: float


@dataclass(frozen=True)
class Route:
    path_nodes: tuple[str, ...]
    link_ids: tuple[str, ...]
    baseline_us: float
    access_point_id: str


@dataclass(frozen=True)
class Topology:
    nodes: tuple[str, ...]
    links: dict[str, Link]
    platform_node: str

    def route_for(self, terminal_id: str, access_point_id: str) -> Route:
        if access_point_id not in self.nodes:
            raise KeyError(f"unregistered access point {access_point_id}")
        if terminal_id not in self.nodes:
            raise KeyError(f"unregistered terminal {terminal_id}")
        wireless_candidates = [
            link
            for link in self.links.values()
            if link.kind == "wireless"
            and {link.node_a, link.node_b} == {terminal_id, access_point_id}
        ]
        if not wireless_candidates:
            raise KeyError(f"terminal {terminal_id} has no wireless link to {access_point_id}")

        distances: dict[str, float] = {node: float("inf") for node in self.nodes}
        previous: dict[str, tuple[str, str]] = {}
        distances[access_point_id] = 0.0
        unvisited = set(self.nodes)
        adjacency: dict[str, list[Link]] = {node: [] for node in self.nodes}
        for link in self.links.values():
            adjacency[link.node_a].append(link)
            adjacency[link.node_b].append(link)

        while unvisited:
            current = min(unvisited, key=lambda node: distances[node])
            if distances[current] == float("inf"):
                break
            if current == self.platform_node:
                break
            unvisited.remove(current)
            for link in adjacency[current]:
                neighbor = link.node_b if link.node_a == current else link.node_a
                if neighbor not in unvisited:
                    continue
                candidate = distances[current] + link.base_delay_us
                if candidate < distances[neighbor]:
                    distances[neighbor] = candidate
                    previous[neighbor] = (current, link.link_id)

        if self.platform_node not in previous and self.platform_node != access_point_id:
            raise KeyError(
                f"no route from {terminal_id} via {access_point_id} to {self.platform_node}"
            )

        backhaul_links: list[str] = []
        backhaul_nodes: list[str] = []
        cursor = self.platform_node
        while cursor != access_point_id:
            prior, link_id = previous[cursor]
            backhaul_links.append(link_id)
            backhaul_nodes.append(cursor)
            cursor = prior
        backhaul_links.reverse()
        backhaul_nodes.reverse()

        wireless = wireless_candidates[0]
        path_nodes = (terminal_id, access_point_id, *backhaul_nodes)
        link_ids = (wireless.link_id, *backhaul_links)
        baseline = sum(self.links[link_id].base_delay_us for link_id in link_ids)
        return Route(tuple(path_nodes), tuple(link_ids), float(baseline), access_point_id)


@dataclass(frozen=True)
class Event:
    event_id: str
    event_type: str
    terminal_id: str
    time_us: int
    from_access_point_id: str
    to_access_point_id: str
    affected_link_ids: tuple[str, ...] = ()
    reason: str = ""
    source: str = "project"


@dataclass(frozen=True)
class RawMeasurement:
    message_id: str
    terminal_id: str
    access_point_id: str
    t1_terminal_tx_us: int
    t2_platform_rx_us: int
    t3_platform_tx_us: int
    t4_terminal_rx_us: int
    input_line: int
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PreparedMeasurement:
    raw: RawMeasurement
    platform_time_us: int
    rtt_us: float
    bias_observation_us: float
    one_way_observation_us: float
    rtt_cap_us: float
    route: Route
    sequence_no: int = 0


@dataclass(frozen=True)
class StructuralError:
    message_id: str
    terminal_id: str
    input_line: int
    error_code: str
    detail: str
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class GroundTruthSample:
    message_id: str
    terminal_id: str
    platform_time_us: int
    true_bias_us: float
    true_one_way_us: float
    path_baseline_us: float
    route_link_ids: tuple[str, ...]
    injected_outlier: bool
    outlier_kind: str
    clock_event_id: str
    transient_kind: str


@dataclass(frozen=True)
class LinkAnomalyTruth:
    link_id: str
    start_us: int
    end_us: int
    extra_delay_us: float
    cause: str


@dataclass
class ProjectDataset:
    project_dir: str
    manifest: dict[str, Any]
    terminals: list[Terminal]
    topology: Topology
    events: list[Event]
    prepared_by_terminal: dict[str, list[PreparedMeasurement]]
    structural_errors: list[StructuralError]
    ground_truth: list[GroundTruthSample]
    ground_truth_anomalies: list[LinkAnomalyTruth]
    fingerprint: str

    @property
    def all_prepared(self) -> list[PreparedMeasurement]:
        return [
            item
            for terminal_id in sorted(self.prepared_by_terminal)
            for item in self.prepared_by_terminal[terminal_id]
        ]

    def terminal_map(self) -> dict[str, Terminal]:
        return {terminal.terminal_id: terminal for terminal in self.terminals}
