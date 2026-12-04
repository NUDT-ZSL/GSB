"""把实体与组件归一为组件依赖有向图，并做结构缺陷检测。

边方向约定：``src -> dst`` 表示 ``src`` 是 ``dst`` 的前置组件
（``dst.depends_on`` 中声明了 ``src``），即 ``src`` 必须先于 ``dst`` 启用。
"""

import sys
from collections import defaultdict

from .model import RC_CYCLE, RC_MISSING_PREREQ, SCHEMA_GRAPH

sys.setrecursionlimit(10000)


def auth_gate_of(comp, entity_by_id):
    """组件授权条件对应的登船口实体 id。"""
    explicit = comp.get("auth_gate")
    if explicit:
        return explicit
    owner = entity_by_id[comp["entity_id"]]
    if owner["type"] == "gate":
        return comp["entity_id"]
    return owner.get("serves_gate")


def _reachable(start_nodes, out_adj):
    """沿依赖边方向（前置 -> 后继）求可达集合。"""
    seen = set(start_nodes)
    stack = list(start_nodes)
    while stack:
        node = stack.pop()
        for nxt in out_adj.get(node, ()):
            if nxt not in seen:
                seen.add(nxt)
                stack.append(nxt)
    return seen


def build_graph(sample):
    """构建图诊断结果。返回字典，既包含可序列化产物，也包含调度器复用的邻接表。"""
    components = sample["components"]
    entities = sample["entities"]
    comp_by_id = {c["cid"]: c for c in components}
    entity_by_id = {e["id"]: e for e in entities}

    if len(comp_by_id) != len(components):
        raise ValueError("样本中存在重复组件 cid")

    # 1) 实体 -> 组件装配映射
    assembly = []
    for entity in entities:
        owned = sorted(
            (c for c in components if c["entity_id"] == entity["id"]),
            key=lambda c: c["cid"],
        )
        assembly.append({
            "entity_id": entity["id"],
            "entity_type": entity["type"],
            "name": entity["name"],
            "serves_gate": entity.get("serves_gate"),
            "component_ids": [c["cid"] for c in owned],
            "components": owned,
        })

    # 2) 依赖边清单（按 dst、src 排序后分配稳定 edge_id）
    raw_edges = []
    for comp in components:
        for prereq in comp.get("depends_on", []):
            raw_edges.append({
                "src": prereq,
                "dst": comp["cid"],
                "declared_by": comp["cid"],
            })
    raw_edges.sort(key=lambda e: (e["dst"], e["src"]))

    edges = []
    for index, raw in enumerate(raw_edges, start=1):
        src_known = raw["src"] in comp_by_id
        dst_known = raw["dst"] in comp_by_id
        status = "valid" if src_known and dst_known else "missing_prerequisite"
        edges.append({
            "edge_id": f"DEP-{index:04d}",
            "src": raw["src"],
            "dst": raw["dst"],
            "src_entity": comp_by_id[raw["src"]]["entity_id"] if src_known else None,
            "dst_entity": comp_by_id[raw["dst"]]["entity_id"] if dst_known else None,
            "declared_by": raw["declared_by"],
            "status": status,
        })

    missing_edges = [e for e in edges if e["status"] == "missing_prerequisite"]

    # 3) 仅在两端都存在的边上建邻接表（断裂边不参与环检测与拓扑排序）
    out_adj = defaultdict(list)
    in_adj = defaultdict(list)
    for edge in edges:
        if edge["status"] == "valid":
            out_adj[edge["src"]].append(edge["dst"])
            in_adj[edge["dst"]].append(edge["src"])
    for key in out_adj:
        out_adj[key].sort()
    for key in in_adj:
        in_adj[key].sort()

    # 4) Tarjan SCC 检测循环依赖
    index_of = {}
    low_of = {}
    tarjan_stack = []
    on_stack = set()
    counter = 0
    sccs = []

    def strong_connect(node):
        nonlocal counter
        index_of[node] = counter
        low_of[node] = counter
        counter += 1
        tarjan_stack.append(node)
        on_stack.add(node)
        for nxt in out_adj.get(node, ()):
            if nxt not in index_of:
                strong_connect(nxt)
                low_of[node] = min(low_of[node], low_of[nxt])
            elif nxt in on_stack:
                low_of[node] = min(low_of[node], index_of[nxt])
        if low_of[node] == index_of[node]:
            scc = []
            while True:
                member = tarjan_stack.pop()
                on_stack.discard(member)
                scc.append(member)
                if member == node:
                    break
            sccs.append(scc)

    for cid in sorted(comp_by_id):
        if cid not in index_of:
            strong_connect(cid)

    cycle_sccs = []
    for scc in sccs:
        nodes = sorted(scc)
        is_cycle = len(nodes) > 1 or (
            len(nodes) == 1 and nodes[0] in out_adj.get(nodes[0], ())
        )
        if is_cycle:
            cycle_sccs.append(nodes)
    cycle_sccs.sort(key=lambda nodes: nodes[0])

    cycles = []
    structural_defects = defaultdict(list)
    for cycle_index, nodes in enumerate(cycle_sccs, start=1):
        cycle_id = f"CYC-{cycle_index:02d}"
        node_set = set(nodes)
        cycle_edge_ids = sorted(
            e["edge_id"] for e in edges
            if e["status"] == "valid" and e["src"] in node_set and e["dst"] in node_set
        )
        cycle_edge_records = [
            {"edge_id": e["edge_id"], "src": e["src"], "dst": e["dst"]}
            for e in edges
            if e["edge_id"] in set(cycle_edge_ids)
        ]
        involved_entities = sorted({comp_by_id[n]["entity_id"] for n in nodes})
        reachable = _reachable(nodes, out_adj)
        downstream = sorted(n for n in reachable if n not in node_set)
        affected_entities = sorted(
            {comp_by_id[n]["entity_id"] for n in reachable if n in comp_by_id}
        )
        blocking_gates = sorted(
            eid for eid in affected_entities if entity_by_id[eid]["type"] == "gate"
        )
        cycle_record = {
            "cycle_id": cycle_id,
            "code": RC_CYCLE,
            "nodes": nodes,
            "edge_ids": cycle_edge_ids,
            "cycle_edges": cycle_edge_records,
            "involved_entities": involved_entities,
            "downstream_components": downstream,
            "affected_entities": affected_entities,
            "blocking_gates": blocking_gates,
            "downgrade_action": "DISABLED",
            "basis": "环上组件互为前置，拓扑序无法建立，环内组件整体降级禁用",
        }
        cycles.append(cycle_record)
        for node in nodes:
            structural_defects[node].append({
                "defect": RC_CYCLE,
                "ref": cycle_id,
                "edge_ids": cycle_edge_ids,
                "basis": cycle_record["basis"],
            })

    # 5) 缺失前置归因 + 下游影响闭包
    missing_records = []
    for edge in missing_edges:
        root = edge["dst"]
        reachable = _reachable([root], out_adj)
        downstream = sorted(n for n in reachable if n != root)
        affected_entities = sorted(
            {comp_by_id[n]["entity_id"] for n in reachable if n in comp_by_id}
        )
        blocking_gates = sorted(
            eid for eid in affected_entities if entity_by_id[eid]["type"] == "gate"
        )
        record = {
            "code": RC_MISSING_PREREQ,
            "edge_id": edge["edge_id"],
            "broken_edge": {"src": edge["src"], "dst": edge["dst"]},
            "missing_prerequisite": edge["src"],
            "affected_component": root,
            "affected_entity": edge["dst_entity"],
            "involved_entities": sorted({
                e["dst_entity"] for e in [edge] if e["dst_entity"]
            } | ({edge["src_entity"]} if edge["src_entity"] else set())),
            "downstream_components": downstream,
            "affected_entities": affected_entities,
            "blocking_gates": blocking_gates,
            "downgrade_action": "DISABLED",
            "basis": f"组件 {root} 声明的前置 {edge['src']} 未在实体组件清单中挂载",
        }
        missing_records.append(record)
        structural_defects[root].append({
            "defect": RC_MISSING_PREREQ,
            "ref": edge["edge_id"],
            "edge_id": edge["edge_id"],
            "missing_cid": edge["src"],
            "basis": record["basis"],
        })

    graph_diagnosis = {
        "schema": SCHEMA_GRAPH,
        "seed": sample["seed"],
        "entity_count": len(entities),
        "component_count": len(components),
        "edge_count": len(edges),
        "valid_edge_count": len(edges) - len(missing_edges),
        "missing_prerequisite_count": len(missing_records),
        "cycle_count": len(cycles),
        "assembly": assembly,
        "edges": edges,
        "missing_prerequisites": missing_records,
        "cycles": cycles,
        "structural_defects": dict(structural_defects),
    }

    return {
        "diagnosis": graph_diagnosis,
        "comp_by_id": comp_by_id,
        "entity_by_id": entity_by_id,
        "out_adj": dict(out_adj),
        "in_adj": dict(in_adj),
        "structural_defects": dict(structural_defects),
    }
