"""拓扑声明解析器：把行式声明构建为带权无向图。"""

from .model import Topology, Node, Edge, FlowRecord, FaultEvent, TruthRecord
from . import DECL_VERSION


class DeclarationError(ValueError):
    def __init__(self, line_no, message):
        super().__init__(f"声明第 {line_no} 行错误：{message}")
        self.line_no = line_no


def _tokens(line):
    return line.strip().split()


def _as_float(line_no, raw, field):
    try:
        return float(raw)
    except ValueError as exc:
        raise DeclarationError(line_no, f"{field} 不是合法数值：{raw}") from exc


def parse_declaration(text, source_path=None):
    topo = Topology(
        decl_version=DECL_VERSION,
        seed=-1,
        source_path=source_path,
    )
    seen_pairs = {}
    edge_seq = 0

    for idx, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        parts = _tokens(line)
        keyword = parts[0]

        if keyword == "META":
            topo.seed = int(parts[2])
        elif keyword == "NODE":
            _expect(parts, 4, idx)
            _, node_id, role, name = parts
            if node_id in topo.nodes:
                raise DeclarationError(idx, f"节点标识重复：{node_id}")
            topo.nodes[node_id] = Node(node_id, role, name, idx)
        elif keyword == "ARC":
            _expect(parts, 7, idx)
            _, src, dst, bw, wt, red, _mode = parts
            _require_node(topo, src, idx)
            _require_node(topo, dst, idx)
            if src == dst:
                raise DeclarationError(idx, f"链路两端不能相同：{src}")
            bandwidth = _as_float(idx, bw, "带宽")
            weight = _as_float(idx, wt, "权重")
            if bandwidth < 0 or weight < 0:
                raise DeclarationError(idx, "带宽与权重均不得为负")
            if red not in ("1", "0"):
                raise DeclarationError(idx, "冗余标记必须为 0 或 1")
            redundant = red == "1"
            pair = tuple(sorted((src, dst)))
            if pair in seen_pairs:
                prior = seen_pairs[pair]
                prior_edge = topo.edges[prior]
                merged = Edge(
                    edge_id=prior_edge.edge_id,
                    u=prior_edge.u,
                    v=prior_edge.v,
                    bandwidth=min(prior_edge.bandwidth, bandwidth),
                    weight=min(prior_edge.weight, weight),
                    redundant=prior_edge.redundant or redundant,
                    source_lines=prior_edge.source_lines + (idx,),
                )
                topo.edges[prior] = merged
                continue
            edge_seq += 1
            edge_id = f"E{edge_seq:03d}"
            seen_pairs[pair] = edge_seq - 1
            topo.edges.append(
                Edge(edge_id, pair[0], pair[1], bandwidth, weight, redundant, (idx,))
            )
        elif keyword == "FLOW":
            _expect(parts, 4, idx)
            _, time_raw, node_id, mbps_raw = parts
            _require_node(topo, node_id, idx)
            mbps = _as_float(idx, mbps_raw, "流量")
            if mbps < 0:
                raise DeclarationError(idx, "流量不得为负")
            topo.flows.append(FlowRecord(int(time_raw), node_id, mbps, idx))
        elif keyword == "EVENT":
            _expect(parts, 5, idx)
            _, time_raw, event_id, node_id, kind = parts
            _require_node(topo, node_id, idx)
            if kind not in ("DOWN", "UP"):
                raise DeclarationError(idx, f"未知事件类型：{kind}")
            topo.events.append(FaultEvent(int(time_raw), event_id, node_id, kind, idx))
        elif keyword == "TRUTH":
            _expect(parts, 4, idx)
            _, node_id, flag, comp_raw = parts
            _require_node(topo, node_id, idx)
            if flag not in ("1", "0"):
                raise DeclarationError(idx, "真值标记必须为 0 或 1")
            topo.truth[node_id] = TruthRecord(
                node_id, flag == "1", int(comp_raw)
            )
        else:
            raise DeclarationError(idx, f"无法识别的声明关键字：{keyword}")

    topo.edges.sort(key=lambda e: (e.u, e.v))
    topo.flows.sort(key=lambda f: (f.time, f.node_id))
    topo.events.sort(key=lambda e: (e.time, e.event_id))
    _check_endpoints(topo)
    _check_redundant_parallel(topo)
    _check_truth_complete(topo)
    _isolated_warnings(topo)
    return topo


def _expect(parts, count, line_no):
    if len(parts) != count:
        raise DeclarationError(line_no, f"字段数量应为 {count}，实际 {len(parts)}")


def _require_node(topo, node_id, line_no):
    if node_id not in topo.nodes:
        raise DeclarationError(line_no, f"引用了不存在的节点：{node_id}")


def _check_endpoints(topo):
    for edge in topo.edges:
        if edge.u not in topo.nodes or edge.v not in topo.nodes:
            raise DeclarationError(0, f"链路 {edge.edge_id} 端点缺失")


def _check_redundant_parallel(topo):
    """冗余边不允许构成平行边（同一节点对只允许一条无向边）。"""
    pairs = {}
    for edge in topo.edges:
        pair = tuple(sorted((edge.u, edge.v)))
        if pair in pairs:
            raise DeclarationError(0, f"发现平行边：{edge.u}-{edge.v}")
        pairs[pair] = edge.edge_id


def _check_truth_complete(topo):
    missing = sorted(set(topo.nodes) - set(topo.truth))
    if missing:
        raise DeclarationError(0, f"以下节点缺少 TRUTH 真值：{', '.join(missing)}")


def _isolated_warnings(topo):
    linked = set()
    for edge in topo.edges:
        linked.add(edge.u)
        linked.add(edge.v)
    for node_id in sorted(topo.nodes):
        if node_id not in linked:
            node = topo.nodes[node_id]
            topo.warnings.append(
                {
                    "type": "ISOLATED_NODE",
                    "node": node_id,
                    "role": node.role,
                    "message": f"节点 {node_id}（{node.name}）无任何链路，列为孤立节点告警",
                }
            )
