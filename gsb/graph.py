"""按作业对象归并逻辑节点，构建里程碑级跨班组偏序图并检测环。

流程：解析后的事件先按 ``(航班, 规范作业对象, 相位)`` 归并为里程碑
（重复登记取稳健代表时刻、拆分登记按相位策略聚合），再以目录中的生命周期
约束与跨班组 SOP 约束（含航班级约束声明）为边。顶点是“归并后的里程碑”，
因此需求 7 中的“可比事件对”即里程碑传递闭包对；有环时只输出环外诱导
子图中的可比对。
"""

from __future__ import annotations
from collections import defaultdict
from typing import Any, Dict, List, Optional, Set, Tuple

from .catalog import PHASE_REP_POLICY
from .io_utils import stable_id

WORK_OBJECTS = {"STAND", "FUEL", "CATER", "CLEAN", "TOW"}


def _rep_time(members: List[Dict[str, Any]], policy: str):
    usable = [m for m in members if m.get("normalized_ms") is not None]
    if not usable:
        return None, None
    if policy == "min":
        chosen = min(usable, key=lambda m: (m["normalized_ms"], m["event_uid"]))
    elif policy == "max":
        chosen = max(usable, key=lambda m: (m["normalized_ms"], m["event_uid"]))
    else:
        values = sorted(m["normalized_ms"] for m in usable)
        n = len(values)
        median = values[n // 2] if n % 2 == 1 else (values[n // 2 - 1] + values[n // 2]) // 2
        chosen = min(usable, key=lambda m: (abs(m["normalized_ms"] - median),
                                            m["normalized_ms"], m["event_uid"]))
    return int(chosen["normalized_ms"]), chosen["event_uid"]


def build_graph(events: List[Dict[str, Any]], decls: List[Dict[str, Any]],
                catalog: Dict[str, Any]) -> Dict[str, Any]:
    milestone_map: Dict[Tuple[str, str, str], Dict[str, Any]] = {}
    node_map: Dict[Tuple[str, str], Dict[str, Any]] = {}

    for event in events:
        if event.get("is_anchor") or event.get("is_meta"):
            continue
        obj = event.get("object_key")
        phase = event.get("phase")
        flight = event.get("flight_no")
        node_type = event.get("node_type")
        if not flight or not obj or not phase or obj not in WORK_OBJECTS:
            continue
        if node_type and node_type not in WORK_OBJECTS:
            node_type = obj
        key = (flight, obj, phase)
        milestone = milestone_map.get(key)
        if milestone is None:
            milestone = {
                "mid": f"M-{flight}-{obj}-{phase}",
                "flight_no": flight,
                "object_key": obj,
                "node_type": obj,
                "phase": phase,
                "members": [],
                "rep_ms": None,
                "rep_event_uid": None,
            }
            milestone_map[key] = milestone
        milestone["members"].append({
            "event_uid": event["uid"],
            "record_id": event["record_id"],
            "source_id": event.get("source_id"),
            "source_label": event.get("source_label"),
            "raw_ms": event.get("raw_time_ms"),
            "offset_applied_ms": event.get("offset_applied_ms"),
            "normalized_ms": event.get("normalized_ms"),
            "source_file": event["source_file"],
            "line": event["line"],
            "code": event.get("canonical_code") or event.get("code_raw"),
            "code_via_alias": event.get("code_via_alias", False),
            "placeholder": event.get("placeholder", False),
        })

    for milestone in milestone_map.values():
        policy = PHASE_REP_POLICY.get(milestone["phase"], "median")
        milestone["rep_policy"] = policy
        milestone["rep_ms"], milestone["rep_event_uid"] = _rep_time(
            milestone["members"], policy)
        sources = sorted({m["source_id"] for m in milestone["members"] if m["source_id"]})
        milestone["source_ids"] = sources

    for (flight, obj) in sorted({(f, o) for (f, o, _p) in milestone_map}):
        node_milestones = [m for m in milestone_map.values()
                           if m["flight_no"] == flight and m["object_key"] == obj]
        mids = sorted(m["mid"] for m in node_milestones)
        sources = sorted({s for m in node_milestones for s in m["source_ids"]})
        node_map[(flight, obj)] = {
            "node_id": f"N-{flight}-{obj}",
            "flight_no": flight,
            "object_key": obj,
            "node_type": obj,
            "milestone_ids": mids,
            "source_ids": sources,
        }

    edges: List[Dict[str, Any]] = []
    edge_keys: Set[Tuple[str, str, str]] = set()

    def add_edge(kind: str, constraint_id: str, flight: str,
                 from_obj: str, from_phase: str, to_obj: str, to_phase: str,
                 desc: str, source: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        fkey = (flight, from_obj, from_phase)
        tkey = (flight, to_obj, to_phase)
        if fkey not in milestone_map or tkey not in milestone_map:
            return None
        fm = milestone_map[fkey]
        tm = milestone_map[tkey]
        dedup_key = (fm["mid"], tm["mid"], constraint_id)
        if dedup_key in edge_keys:
            return None
        edge_keys.add(dedup_key)
        edge = {
            "edge_id": stable_id("EDGE", kind, flight, fm["mid"], tm["mid"], constraint_id),
            "kind": kind,
            "constraint_id": constraint_id,
            "flight_no": flight,
            "from_mid": fm["mid"], "to_mid": tm["mid"],
            "from_object": from_obj, "from_phase": from_phase,
            "to_object": to_obj, "to_phase": to_phase,
            "desc": desc,
            "source": source,
            "from_rep_ms": fm["rep_ms"], "to_rep_ms": tm["rep_ms"],
            "from_rep_event_uid": fm["rep_event_uid"],
            "to_rep_event_uid": tm["rep_event_uid"],
        }
        edges.append(edge)
        return edge

    flights = sorted({m["flight_no"] for m in milestone_map.values()})
    catalog_source = {"type": "catalog", "source_file": "data/catalog.json", "line": None,
                      "record_id": None}
    for flight in flights:
        for lc in catalog.get("lifecycle_constraints", []):
            add_edge("LIFECYCLE", lc["id"], flight, lc["node"], lc["from_phase"],
                     lc["node"], lc["to_phase"], lc["desc"], dict(catalog_source))
        for k in catalog.get("sop_constraints", []):
            add_edge("SOP", k["id"], flight, k["from_node"], k["from_phase"],
                     k["to_node"], k["to_phase"], k["desc"], dict(catalog_source))

    for decl in decls:
        flight = decl.get("flight_no")
        if not flight:
            continue
        source = {"type": "record", "source_file": decl["source_file"], "line": decl["line"],
                  "record_id": decl["record_id"]}
        add_edge("FLIGHT_DECL", decl["decl_id"], flight,
                 decl["from_node"], decl["from_phase"],
                 decl["to_node"], decl["to_phase"], decl.get("desc", "航班级约束声明"), source)

    cycles, cyclic_mids = detect_cycles(edges)
    causal_pairs = build_causal_pairs(milestone_map, edges, cyclic_mids)

    return {
        "milestones": [milestone_map[k] for k in sorted(milestone_map)],
        "nodes": [node_map[k] for k in sorted(node_map)],
        "edges": sorted(edges, key=lambda e: (e["flight_no"], e["edge_id"])),
        "cycles": cycles,
        "cyclic_milestones": sorted(cyclic_mids),
        "causal_pairs": causal_pairs,
        "flights": flights,
    }


def _phase_of(milestone_map: Dict[Tuple[str, str, str], Dict[str, Any]], mid: str) -> str:
    for key, milestone in milestone_map.items():
        if milestone["mid"] == mid:
            return key[2]
    return ""


def detect_cycles(edges: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], Set[str]]:
    adj: Dict[str, List[str]] = defaultdict(list)
    edge_between: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    vertices: Set[str] = set()
    for edge in edges:
        adj[edge["from_mid"]].append(edge["to_mid"])
        edge_between[(edge["from_mid"], edge["to_mid"])].append(edge)
        vertices.add(edge["from_mid"])
        vertices.add(edge["to_mid"])

    # Tarjan SCC
    index: Dict[str, int] = {}
    low: Dict[str, int] = {}
    on_stack: Set[str] = set()
    stack: List[str] = []
    sccs: List[List[str]] = []
    counter = 0

    def strongconnect(v: str) -> None:
        nonlocal counter
        index[v] = counter
        low[v] = counter
        counter += 1
        stack.append(v)
        on_stack.add(v)
        for w in adj.get(v, []):
            if w not in index:
                strongconnect(w)
                low[v] = min(low[v], low[w])
            elif w in on_stack:
                low[v] = min(low[v], index[w])
        if low[v] == index[v]:
            comp = []
            while True:
                w = stack.pop()
                on_stack.discard(w)
                comp.append(w)
                if w == v:
                    break
            sccs.append(comp)

    for v in sorted(vertices):
        if v not in index:
            strongconnect(v)

    cycles: List[Dict[str, Any]] = []
    cyclic_mids: Set[str] = set()
    for comp in sccs:
        if len(comp) == 1:
            v = comp[0]
            if v in adj and v in adj[v]:
                cyclic_mids.add(v)
                cycle_edges = edge_between[(v, v)]
                cycles.append({
                    "cycle_id": stable_id("CYC", v),
                    "milestone_ids": [v],
                    "edge_ids": [e["edge_id"] for e in cycle_edges],
                    "flight_no": v.split("-")[1] if v.count("-") >= 2 else None,
                })
            continue
        cyclic_mids.update(comp)
        comp_set = set(comp)
        internal_edges = [e for e in edges
                          if e["from_mid"] in comp_set and e["to_mid"] in comp_set]
        cycle_path = _extract_cycle(comp, adj, edge_between)
        cycles.append({
            "cycle_id": stable_id("CYC", *sorted(comp)),
            "milestone_ids": cycle_path or sorted(comp),
            "scc_milestone_ids": sorted(comp),
            "edge_ids": [e["edge_id"] for e in internal_edges],
            "flight_no": _flight_of_mid(comp[0]),
        })
    cycles.sort(key=lambda c: c["cycle_id"])
    return cycles, cyclic_mids


def _flight_of_mid(mid: str) -> Optional[str]:
    parts = mid.split("-")
    return parts[1] if len(parts) >= 3 else None


def _extract_cycle(comp: List[str], adj: Dict[str, List[str]],
                   edge_between: Dict[Tuple[str, str], List[Dict[str, Any]]]) -> List[str]:
    """在 SCC 内做一次 DFS，返回一条简单环的顶点序列（首尾同点不重复）。"""
    comp_set = set(comp)
    start = comp[0]
    path: List[str] = []
    visited: Set[str] = set()

    def dfs(v: str) -> Optional[List[str]]:
        path.append(v)
        visited.add(v)
        for w in adj.get(v, []):
            if w == start and len(path) >= 2:
                return list(path)
            if w in comp_set and w not in visited:
                found = dfs(w)
                if found:
                    return found
        path.pop()
        visited.discard(v)
        return None

    return dfs(start) or []


def build_causal_pairs(milestone_map: Dict[Tuple[str, str, str], Dict[str, Any]],
                       edges: List[Dict[str, Any]], cyclic_mids: Set[str]) -> List[Dict[str, Any]]:
    """无环时输出全传递闭包可比对；有环时仅输出环外诱导子图中的可比对。"""
    outside = [m["mid"] for m in milestone_map.values() if m["mid"] not in cyclic_mids]
    outside_set = set(outside)
    adj: Dict[str, List[str]] = defaultdict(list)
    edge_by_pair: Dict[Tuple[str, str], List[Dict[str, Any]]] = defaultdict(list)
    for edge in edges:
        if edge["from_mid"] in outside_set and edge["to_mid"] in outside_set:
            adj[edge["from_mid"]].append(edge["to_mid"])
            edge_by_pair[(edge["from_mid"], edge["to_mid"])].append(edge)

    pairs: List[Dict[str, Any]] = []
    for source in sorted(outside):
        # BFS 求可达与最短路径
        parent: Dict[str, Optional[str]] = {source: None}
        queue = [source]
        for cur in queue:
            for nxt in sorted(adj.get(cur, [])):
                if nxt not in parent:
                    parent[nxt] = cur
                    queue.append(nxt)
        for target in sorted(parent):
            if target == source:
                continue
            path = []
            cur: Optional[str] = target
            while cur is not None:
                path.append(cur)
                cur = parent[cur]
            path.reverse()
            path_edges: List[Dict[str, Any]] = []
            for a, b in zip(path, path[1:]):
                path_edges.extend(edge_by_pair[(a, b)])
            direct = (source, target) in edge_by_pair
            src_m = _milestone_by_mid(milestone_map, source)
            tgt_m = _milestone_by_mid(milestone_map, target)
            pairs.append({
                "pair_id": stable_id("PAIR", source, target),
                "flight_no": src_m["flight_no"],
                "before_milestone": source,
                "after_milestone": target,
                "before_object": src_m["object_key"],
                "before_phase": src_m["phase"],
                "after_object": tgt_m["object_key"],
                "after_phase": tgt_m["phase"],
                "relation": "DIRECT" if direct else "TRANSITIVE",
                "path_milestones": path,
                "edge_ids": [e["edge_id"] for e in path_edges],
                "constraint_ids": sorted({e["constraint_id"] for e in path_edges}),
                "cross_team": src_m["object_key"] != tgt_m["object_key"],
                "scope": "WITHIN_OBJECT" if src_m["object_key"] == tgt_m["object_key"]
                         else "CROSS_TEAM",
            })
    pairs.sort(key=lambda p: (p["flight_no"], p["before_milestone"], p["after_milestone"]))
    return pairs


def _milestone_by_mid(milestone_map: Dict[Tuple[str, str, str], Dict[str, Any]],
                      mid: str) -> Dict[str, Any]:
    for milestone in milestone_map.values():
        if milestone["mid"] == mid:
            return milestone
    raise KeyError(mid)


def topological_order(edges: List[Dict[str, Any]]) -> Optional[List[str]]:
    """Kahn 拓扑排序；存在环时返回 None。"""
    adj: Dict[str, Set[str]] = defaultdict(set)
    indegree: Dict[str, int] = defaultdict(int)
    vertices: Set[str] = set()
    for edge in edges:
        vertices.add(edge["from_mid"])
        vertices.add(edge["to_mid"])
        if edge["to_mid"] not in adj[edge["from_mid"]]:
            adj[edge["from_mid"]].add(edge["to_mid"])
            indegree[edge["to_mid"]] += 1
        indegree.setdefault(edge["from_mid"], indegree.get(edge["from_mid"], 0))
    queue = sorted(v for v in vertices if indegree.get(v, 0) == 0)
    order: List[str] = []
    while queue:
        v = queue.pop(0)
        order.append(v)
        for w in sorted(adj.get(v, ())):
            indegree[w] -= 1
            if indegree[w] == 0:
                queue.append(w)
                queue.sort()
    return order if len(order) == len(vertices) else None
