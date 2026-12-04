"""加固优先级、冗余边建议与割点影响集合重叠分析。"""

from . import ROLE_SHORE, ROLE_RELAY


def _component_without_shore(per_node_result):
    for comp in per_node_result["components"]:
        if not comp["shore_services"]:
            return comp
    return None


def recommend_edge(topo, result):
    """为单个割点给出新增冗余边的建议端点。

    选取不含岸基服务分量中的最高度节点，与含岸基服务分量中的最高度节点相连。
    """
    isolated_comp = _component_without_shore(result)
    if isolated_comp is None:
        return None
    shore_comp_members = set()
    for comp in result["components"]:
        if comp["shore_services"]:
            shore_comp_members.update(comp["members"])

    def degree(node_id):
        return len(topo.incident_edges(node_id))

    def pick(members):
        candidates = sorted(members)
        return max(
            candidates,
            key=lambda n: (
                degree(n),
                1 if topo.nodes[n].role == ROLE_RELAY else 0,
                # 排序辅助：节点标识逆序仅用于稳定选择
                tuple(-ord(ch) for ch in n),
            ),
        )

    target = pick(isolated_comp["members"])
    anchor = pick(shore_comp_members)
    existing = {
        tuple(sorted((e.u, e.v))) for e in topo.edges
    }
    pair = tuple(sorted((target, anchor)))
    return {
        "endpoints": list(pair),
        "already_exists": pair in existing,
        "reason": (
            f"移除 {result['node']} 后 {target} 所在分量无岸基服务，"
            f"新增到岸侧分量节点 {anchor} 的冗余边可恢复回传"
        ),
    }


def _risk_score(result):
    loss = sum(row["loss_mbps"] for row in result["bandwidth_impact"])
    return (
        len(result["disconnected_terminals"]),
        len(result["affected_terminals"]),
        round(loss, 2),
        len(result["affected_nodes"]),
    )


def hardening_plan(topo, evaluation):
    cut_results = [
        evaluation["per_node"][nid] for nid in evaluation["cut_nodes"]
    ]
    relay_cuts = [r for r in cut_results if topo.nodes[r["node"]].role == ROLE_RELAY]
    other_cuts = [r for r in cut_results if topo.nodes[r["node"]].role != ROLE_RELAY]
    relay_cuts.sort(key=_risk_score, reverse=True)
    other_cuts.sort(key=_risk_score, reverse=True)
    ordered = relay_cuts + other_cuts

    plan = []
    for priority, result in enumerate(ordered, start=1):
        total_loss = round(
            sum(r["loss_mbps"] for r in result["bandwidth_impact"]), 2
        )
        plan.append(
            {
                "priority": priority,
                "node": result["node"],
                "role": topo.nodes[result["node"]].role,
                "disconnected_terminals": result["disconnected_terminals"],
                "affected_terminals": result["affected_terminals"],
                "total_bandwidth_loss_mbps": total_loss,
                "risk_score": list(_risk_score(result)),
                "recommended_edge": recommend_edge(topo, result),
                "has_backup_route": any(
                    result["routes"].get(t) for t in result["affected_terminals"]
                ),
            }
        )
    overlaps = _overlap_analysis(topo, ordered)
    return {"priorities": plan, "overlaps": overlaps}


def _overlap_analysis(topo, ordered):
    rows = []
    infrastructure_cuts = [
        result
        for result in ordered
        if topo.nodes[result["node"]].role in (ROLE_RELAY, ROLE_SHORE)
    ]
    for i in range(len(infrastructure_cuts)):
        for j in range(i + 1, len(infrastructure_cuts)):
            a, b = infrastructure_cuts[i], infrastructure_cuts[j]
            set_a = set(a["affected_terminals"])
            set_b = set(b["affected_terminals"])
            common = sorted(set_a & set_b)
            if not common:
                continue
            union = sorted(set_a | set_b)
            rows.append(
                {
                    "cut_a": a["node"],
                    "cut_b": b["node"],
                    "shared_terminals": common,
                    "union_terminals": union,
                    "compound_effect": (
                        f"{a['node']} 与 {b['node']} 同时失效将共同波及 "
                        f"{len(union)} 个码头（重叠 {len(common)} 个），"
                        "叠加失效时重叠码头无任何可回传路径"
                    ),
                    "order_rationale": (
                        _rationale_text(a, b)
                    ),
                }
            )
    rows.sort(key=lambda r: (r["cut_a"], r["cut_b"]))
    return rows


def _rationale_text(a, b):
    count_a = len(a["disconnected_terminals"])
    count_b = len(b["disconnected_terminals"])
    if count_a != count_b:
        return (
            f"优先加固 {a['node']}：其单独失效断开的码头更多"
            f"（{count_a} 对 {count_b}），随后加固 {b['node']} 以消除叠加风险"
        )
    return (
        f"{a['node']} 与 {b['node']} 单独失效断开码头数相同（均为 {count_a} 个），"
        f"按风险分（受影响码头 {len(a['affected_terminals'])} 个、"
        f"受影响节点 {len(a['affected_nodes'])} 个）先加固 {a['node']}，"
        f"随后加固 {b['node']} 以消除叠加风险"
    )
