"""拓扑声明的数据模型。"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Node:
    node_id: str
    role: str
    name: str
    source_line: int


@dataclass(frozen=True)
class Edge:
    edge_id: str
    u: str
    v: str
    bandwidth: float
    weight: float
    redundant: bool
    source_lines: tuple

    def ends(self):
        return self.u, self.v


@dataclass(frozen=True)
class FlowRecord:
    time: int
    node_id: str
    mbps: float
    source_line: int


@dataclass(frozen=True)
class FaultEvent:
    time: int
    event_id: str
    node_id: str
    kind: str  # DOWN / UP
    source_line: int


@dataclass(frozen=True)
class TruthRecord:
    node_id: str
    is_cut: bool
    components_after_removal: int


@dataclass
class Topology:
    decl_version: int
    seed: int
    source_path: str | None
    nodes: dict = field(default_factory=dict)
    edges: list = field(default_factory=list)
    flows: list = field(default_factory=list)
    events: list = field(default_factory=list)
    truth: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    def node_ids(self, role=None):
        if role is None:
            return sorted(self.nodes)
        return sorted(nid for nid, n in self.nodes.items() if n.role == role)

    def edge_index(self):
        return {e.edge_id: e for e in self.edges}

    def adjacency(self, active_nodes=None, active_edges=None):
        """返回无向邻接表 node -> [(neighbor, edge)]。"""
        nodes = set(self.nodes) if active_nodes is None else set(active_nodes)
        edges = self.edges if active_edges is None else list(active_edges)
        adj = {nid: [] for nid in nodes}
        for edge in edges:
            if edge.u in nodes and edge.v in nodes:
                adj[edge.u].append((edge.v, edge))
                adj[edge.v].append((edge.u, edge))
        for nid in adj:
            adj[nid].sort(key=lambda item: item[0])
        return adj

    def incident_edges(self, node_id):
        return [e for e in self.edges if node_id in (e.u, e.v)]
