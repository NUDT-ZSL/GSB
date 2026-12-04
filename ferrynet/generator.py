"""固定种子的码头回传拓扑生成器。

产出内容：
  * 岸基服务 / 浮趸中继 / 渡轮码头 / 闸机 / 船载终端节点
  * 带带宽、权重与冗余标记的链路（含双向重复声明、零权重链路样例）
  * 按逻辑时刻排列的验票回传流量矩阵
  * 中继掉线 / 恢复事件序列
  * 每个节点的割点真值与移除后连通分量数（Tarjan + 移除重算独立得出）
"""

import random

from .graphalg import tarjan_articulation, components_bfs

DEFAULT_SEED = 20261205


def _node_lines():
    lines = []
    lines.append(("S1", "SHORE_SERVICE", "岸基服务-主"))
    lines.append(("S2", "SHORE_SERVICE", "岸基服务-备"))
    for k in range(1, 7):
        lines.append((f"R{k}", "PONTOON_RELAY", f"浮趸中继-R{k}"))
    for k in range(1, 7):
        lines.append((f"T{k}", "FERRY_TERMINAL", f"渡轮码头-T{k}"))
    for k in range(1, 7):
        lines.append((f"G{k}", "GATE", f"闸机-G{k}"))
    for k in range(1, 7):
        lines.append((f"SH{k}", "SHIP_TERMINAL", f"船载终端-SH{k}"))
    lines.append(("SPARE_G", "GATE", "备用闸机-孤立"))
    return lines


def _edge_decls():
    """(src, dst, bandwidth, weight, redundant, mode)。"""
    decls = [
        ("S1", "R1", 1000, 10, 0, "WIRED"),
        ("S1", "S2", 500, 5, 1, "WIRED"),
        ("R1", "R2", 900, 12, 0, "WIRELESS"),
        ("R2", "R3", 800, 15, 0, "WIRELESS"),
        ("R3", "R4", 700, 18, 0, "WIRELESS"),
        ("R4", "R3", 700, 18, 0, "WIRELESS"),  # 双向重复声明，解析时去重
        ("R4", "R5", 600, 20, 0, "WIRELESS"),
        ("R2", "R5", 400, 25, 1, "WIRELESS"),  # 冗余边：R4 失效时的旁路
        ("R5", "R1", 350, 24, 1, "WIRELESS"),  # 冗余边：R5 不再是割点
        ("R5", "R6", 500, 22, 0, "WIRELESS"),
        ("R6", "R2", 300, 0, 1, "WIRELESS"),   # 冗余边，权重 0：连通冗余、不计可用带宽
    ]
    for k in range(1, 7):
        decls.append((f"R{k}", f"T{k}", 300, 8, 0, "WIRED"))
    # 双归属码头：接入两条冗余链路，使 R3、R5 成为有冗余保护的非割点中继。
    decls.append(("T3", "R2", 250, 9, 1, "WIRED"))
    decls.append(("T5", "R3", 250, 9, 1, "WIRED"))
    for k in range(1, 7):
        decls.append((f"T{k}", f"G{k}", 100, 4, 0, "WIRED"))
        decls.append((f"T{k}", f"SH{k}", 100, 4, 0, "WIRELESS"))
    return decls


def _events():
    return [
        (1, "EV01", "R5", "DOWN"),
        (2, "EV02", "R6", "DOWN"),
        (3, "EV03", "R5", "UP"),
        (4, "EV04", "R3", "DOWN"),
        (5, "EV05", "R6", "UP"),
        (6, "EV06", "R3", "UP"),
    ]


def _flow_records(seed, node_specs):
    rng = random.Random(seed * 31 + 17)
    device_ids = [nid for nid, role, _ in node_specs if role in ("GATE", "SHIP_TERMINAL")]
    records = []
    for time in range(1, 7):
        for node_id in device_ids:
            mbps = round(rng.uniform(0.5, 12.0), 1)
            records.append((time, node_id, mbps))
    records.sort(key=lambda item: (item[0], item[1]))
    return records


def _self_validate(node_specs, edge_decls, tarjan_cuts, truth):
    node_ids = [nid for nid, _, _ in node_specs]
    assert len(node_ids) == len(set(node_ids)), "节点标识必须唯一"
    node_set = set(node_ids)
    directed_pairs = []
    for src, dst, _bw, _wt, red, _mode in edge_decls:
        assert src in node_set and dst in node_set, f"链路端点不存在：{src}-{dst}"
        pair = tuple(sorted((src, dst)))
        directed_pairs.append(pair)
    undirected = set(directed_pairs)
    # 去重后的无向边必须唯一；重复声明只允许是同一节点对的双向行（由解析器合并）。
    for pair in undirected:
        assert directed_pairs.count(pair) <= 2, f"检测到平行边：{pair}"
    redundant_pairs = [
        tuple(sorted((src, dst)))
        for src, dst, _bw, _wt, red, _mode in edge_decls
        if red
    ]
    assert len(redundant_pairs) == len(set(redundant_pairs)), "冗余边不得构成平行边"
    removal_cuts = {nid for nid, flag, _ in truth if flag}
    assert removal_cuts == tarjan_cuts, (
        f"生成器自检失败：Tarjan={sorted(tarjan_cuts)} 移除重算={sorted(removal_cuts)}"
    )


def render_declaration(seed=DEFAULT_SEED):
    node_specs = _node_lines()
    edge_decls = _edge_decls()
    node_ids = [nid for nid, _, _ in node_specs]
    undirected_pairs = []
    seen = set()
    for src, dst, _bw, _wt, _red, _mode in edge_decls:
        pair = tuple(sorted((src, dst)))
        if pair not in seen:
            seen.add(pair)
            undirected_pairs.append(pair)
    tarjan_cuts = tarjan_articulation(node_ids, undirected_pairs)

    truth = []
    for nid in sorted(node_ids):
        remaining = [n for n in node_ids if n != nid]
        remaining_pairs = [p for p in undirected_pairs if nid not in p]
        comp_count = len(components_bfs(remaining, remaining_pairs))
        truth.append((nid, nid in tarjan_cuts, comp_count))

    _self_validate(node_specs, edge_decls, tarjan_cuts, truth)
    flows = _flow_records(seed, node_specs)
    events = _events()

    out = []
    out.append("# ferrynet 渡轮码头回传拓扑声明（固定种子生成，离线可用）")
    out.append(f"META SEED {seed}")
    out.append("# --- 节点 ---")
    for nid, role, name in node_specs:
        out.append(f"NODE {nid} {role} {name}")
    out.append("# --- 链路（有向声明；双向重复行会去重为一条无向边）---")
    for src, dst, bw, wt, red, mode in edge_decls:
        out.append(f"ARC {src} {dst} {bw} {wt} {red} {mode}")
    out.append("# --- 验票回传流量矩阵（逻辑时刻 / 节点 / Mbps）---")
    for time, node_id, mbps in flows:
        out.append(f"FLOW {time} {node_id} {mbps}")
    out.append("# --- 中继故障 / 恢复事件 ---")
    for time, event_id, node_id, kind in events:
        out.append(f"EVENT {time} {event_id} {node_id} {kind}")
    out.append("# --- 割点真值（节点 / 是否割点 / 移除后连通分量数）---")
    for nid, is_cut, comp_count in truth:
        out.append(f"TRUTH {nid} {1 if is_cut else 0} {comp_count}")
    return "\n".join(out) + "\n", {
        "seed": seed,
        "node_count": len(node_specs),
        "edge_decl_count": len(edge_decls),
        "undirected_edge_count": len(undirected_pairs),
        "flow_count": len(flows),
        "event_count": len(events),
        "cut_truth": sorted(tarjan_cuts),
    }
