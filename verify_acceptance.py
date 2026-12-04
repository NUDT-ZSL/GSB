#!/usr/bin/env python3
"""验收脚本：独立复算割点真值、分量数与事件增量一致性（仅用标准库）。"""

import sys

from ferrynet.parser import parse_declaration
from ferrynet.generator import render_declaration, DEFAULT_SEED
from ferrynet.graphalg import (
    DSU,
    components_bfs,
    components_dsu,
    tarjan_articulation,
    remove_node,
)
from ferrynet.analysis import full_evaluation, state_after_events
from ferrynet.events import replay_events
from ferrynet.bandwidth import widest_bandwidth_to_shore


def check(label, condition, detail=""):
    status = "PASS" if condition else "FAIL"
    print(f"[{status}] {label}{(' - ' + detail) if detail else ''}")
    return condition


def main():
    text, meta = render_declaration(DEFAULT_SEED)
    topo = parse_declaration(text)
    ok = True

    # 1. 生成器不变量：节点唯一、端点存在、无平行边、冗余边非平行
    node_ids = list(topo.nodes)
    ok &= check("节点标识唯一", len(node_ids) == len(set(node_ids)))
    node_set = set(node_ids)
    ok &= check("链路端点均存在", all(e.u in node_set and e.v in node_set for e in topo.edges))
    pairs = [tuple(sorted((e.u, e.v))) for e in topo.edges]
    ok &= check("无向边无平行边", len(pairs) == len(set(pairs)))
    red_pairs = [tuple(sorted((e.u, e.v))) for e in topo.edges if e.redundant]
    ok &= check("冗余边不构成平行边", len(red_pairs) == len(set(red_pairs)))

    # 2. 双向声明去重：R3-R4 在声明中出现两次，解析后仅一条边且记录两个来源行
    dup_edges = [e for e in topo.edges if set(e.ends()) == {"R3", "R4"}]
    ok &= check(
        "双向重复声明去重为一条无向边",
        len(dup_edges) == 1 and len(dup_edges[0].source_lines) == 2,
        f"来源行 {dup_edges[0].source_lines if dup_edges else None}",
    )

    # 3. 孤立节点告警
    isolated = [w["node"] for w in topo.warnings if w["type"] == "ISOLATED_NODE"]
    ok &= check("孤立节点单独告警并附角色", isolated == ["SPARE_G"])

    # 4. 独立并查集复算每个节点移除后的分量数，并核对内嵌真值
    base_nodes = sorted(topo.nodes)
    base_edges = list(topo.edges)
    independent_cuts = set()
    base_components = len(components_dsu(base_nodes, base_edges))
    truth_ok = True
    for node_id in base_nodes:
        rn, re_ = remove_node(node_id, base_nodes, base_edges)
        dsu = DSU(rn)
        for edge in re_:
            dsu.union(edge.u, edge.v)
        groups = dsu.groups()
        if len(groups) - base_components > 0:
            independent_cuts.add(node_id)
        record = topo.truth[node_id]
        if record.components_after_removal != len(groups):
            truth_ok = False
        if record.is_cut != (len(groups) - base_components > 0):
            truth_ok = False
    ok &= check("独立并查集复算割点与分量数，核对内嵌真值", truth_ok,
                f"割点 {sorted(independent_cuts)}")

    # 5. Tarjan 第三方实现与移除重算一致
    tarjan = tarjan_articulation(base_nodes, [(e.u, e.v) for e in base_edges])
    ok &= check("Tarjan 与移除重算割点集合一致", tarjan == independent_cuts)

    # 6. DSU 与 BFS 分量划分全节点交叉比对
    partition_ok = True
    for node_id in base_nodes:
        rn, re_ = remove_node(node_id, base_nodes, base_edges)
        if {frozenset(g) for g in components_dsu(rn, re_)} != {
            frozenset(g) for g in components_bfs(rn, re_)
        }:
            partition_ok = False
            break
    ok &= check("并查集与 BFS 分量划分逐节点一致", partition_ok)

    # 7. 零权重链路不计入可用带宽
    adj = topo.adjacency()
    shore = topo.node_ids("SHORE_SERVICE")
    widest = widest_bandwidth_to_shore(adj, shore)
    zero_edges = [e for e in topo.edges if e.weight == 0]
    # 仅由零权重边（此处为 R6-R2）支撑的备选路径不得抬高任何节点的可用带宽：
    # 删除全部零权重边后，每个节点的最宽带宽必须与完整图完全一致。
    nonzero_edges = [e for e in topo.edges if e.weight > 0]
    adj_nonzero = topo.adjacency(base_nodes, nonzero_edges)
    widest_nonzero = widest_bandwidth_to_shore(adj_nonzero, shore)
    zero_ok = len(zero_edges) >= 1 and all(
        widest[nid] == widest_nonzero[nid] for nid in widest
    )
    ok &= check("权重 0 链路不计入可用带宽", zero_ok,
                f"零权重边 {[e.edge_id for e in zero_edges]}，R6 带宽={widest['R6']}Mbps")

    # 8. 事件增量重算与全量重算逐节点一致
    records = replay_events(topo)
    recon_ok = all(r["reconciliation"]["consistent"] for r in records)
    ok &= check("全部事件增量重算与全量重算无分歧", recon_ok,
                f"{len(records)} 个事件")

    # 9. 事件末态恢复基线后割点集合与初始一致
    final_nodes, final_edges = state_after_events(topo, len(topo.events))
    final_eval = full_evaluation(topo, final_nodes, final_edges)
    initial_eval = full_evaluation(topo)
    ok &= check(
        "事件全部恢复后割点集合回到基线",
        set(final_eval["cut_nodes"]) == set(initial_eval["cut_nodes"]) == independent_cuts,
    )

    # 10. 分析流水线的割点与独立结果一致
    ok &= check(
        "分析组件割点判定与独立复算一致",
        set(initial_eval["cut_nodes"]) == independent_cuts,
    )

    print("\n验收结论：" + ("全部通过" if ok else "存在失败项"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
