"""人读文本报告渲染。"""

from . import ROLE_LABELS


def _line(ch="=", n=72):
    return ch * n


def render_parser_section(topo):
    out = [_line(), "一、拓扑解析", _line("-")]
    out.append(f"声明版本 v{topo.decl_version}  种子 {topo.seed}  来源 {topo.source_path}")
    out.append(f"节点 {len(topo.nodes)} 个，无向链路 {len(topo.edges)} 条，"
               f"流量记录 {len(topo.flows)} 条，事件 {len(topo.events)} 条")
    out.append("节点清单：")
    for node_id in sorted(topo.nodes):
        node = topo.nodes[node_id]
        out.append(f"  - {node_id:<8} {ROLE_LABELS[node.role]:<6} {node.name}")
    out.append("链路清单（已把双向声明去重为无向边）：")
    for edge in topo.edges:
        red = "冗余" if edge.redundant else "主用"
        out.append(
            f"  - {edge.edge_id} {edge.u} <-> {edge.v}  "
            f"带宽 {edge.bandwidth:>6}Mbps 权重 {edge.weight:>3} {red}  "
            f"原始声明行 {list(edge.source_lines)}"
        )
    if topo.warnings:
        out.append("孤立节点告警：")
        for warning in topo.warnings:
            out.append(
                f"  ! {warning['node']} 角色 {ROLE_LABELS[warning['role']]}：{warning['message']}"
            )
    else:
        out.append("孤立节点告警：无")
    return out


def render_cut_section(topo, evaluation, truth_check):
    out = [_line(), "二、割点判定与连通分量交叉比对", _line("-")]
    if evaluation["cross_check_mismatches"]:
        for mismatch in evaluation["cross_check_mismatches"]:
            out.append(
                f"  ! 节点 {mismatch['node']} 分量分歧："
                f"DSU={mismatch['dsu_members']} BFS={mismatch['bfs_members']}"
            )
    else:
        out.append("并查集与 BFS 对全部节点移除后的分量划分完全一致，无分歧。")
    out.append(f"割点集合（{len(evaluation['cut_nodes'])} 个）：{', '.join(evaluation['cut_nodes'])}")
    for node_id in evaluation["cut_nodes"]:
        result = evaluation["per_node"][node_id]
        out.append(
            f"  - {node_id}（{ROLE_LABELS[topo.nodes[node_id].role]}）："
            f"移除后分量 {result['component_count_after']}，"
            f"新增 {result['added_components']} 个，"
            f"受影响节点 {result['affected_nodes']}"
        )
    out.append("种子内嵌真值核对（独立并查集复算分量数）：")
    for check in truth_check["checks"]:
        if check["status"] == "OFFLINE":
            out.append(f"  - {check['node']}: 离线，跳过基线真值核对")
            continue
        mark = "通过" if check["status"] == "PASS" else "失败"
        out.append(
            f"  - {check['node']}: {mark} 期望割点={check['expected_cut']} "
            f"实际={check['actual_cut']}；期望分量={check['expected_components']} "
            f"DSU复算={check['dsu_components']}"
        )
    out.append("真值核对总结：" + ("全部通过" if truth_check["all_pass"] else "存在失败项"))
    return out


def render_bandwidth_section(topo, evaluation):
    out = [_line(), "三、割点掉线后的码头影响与带宽损失（权重 0 链路不计带宽）", _line("-")]
    for node_id in evaluation["cut_nodes"]:
        result = evaluation["per_node"][node_id]
        out.append(
            f"[{node_id}] 仍可回传码头={sorted(r['terminal'] for r in result['bandwidth_impact'] if r['still_connected'])}"
        )
        out.append(f"  失去回传路径码头={result['disconnected_terminals']}")
        for row in result["bandwidth_impact"]:
            if row["loss_mbps"] <= 0:
                continue
            out.append(
                f"  - {row['terminal']}: 基线 {row['base_mbps']} -> 掉线后 "
                f"{row['after_mbps']} Mbps，损失 {row['loss_mbps']} "
                f"({row['loss_ratio'] * 100:.1f}%)，需求 {row['demand_mbps']} Mbps"
            )
    return out


def render_routes_section(topo, evaluation):
    out = [_line(), "四、备用路由建议（排序键：跳数、最小可用带宽、是否经过其他割点）", _line("-")]
    for node_id in evaluation["cut_nodes"]:
        result = evaluation["per_node"][node_id]
        out.append(f"[{node_id}]")
        any_route = False
        for terminal_id in result["affected_terminals"]:
            routes = result["routes"].get(terminal_id, [])
            if not routes:
                out.append(f"  - {terminal_id}: 无剩余通路，需新增冗余链路")
                continue
            any_route = True
            shown = routes[:3]
            for route in shown:
                other = ("，经过割点 " + ",".join(route["other_cut_nodes"])) if route["other_cut_nodes"] else ""
                out.append(
                    f"  - 排名 {route['rank']} {terminal_id} -> 岸基："
                    f"{' -> '.join(route['node_sequence'])} 跳数 {route['hop_count']}，"
                    f"瓶颈带宽 {route['bottleneck_mbps']}Mbps{other}，"
                    f"排序列 {route['sort_key']}"
                )
            if len(routes) > len(shown):
                out.append(f"    （其余 {len(routes) - len(shown)} 条候选见结构化 JSON）")
        if not any_route and not result["affected_terminals"]:
            out.append("  无受影响码头")
    return out


def render_hardening_section(topo, plan):
    out = [_line(), "五、加固优先级与冗余边建议", _line("-")]
    for item in plan["priorities"]:
        edge = item["recommended_edge"]
        out.append(
            f"P{item['priority']} {item['node']}（{ROLE_LABELS[item['role']]}）："
            f"断开码头 {len(item['disconnected_terminals'])} 个，"
            f"带宽损失合计 {item['total_bandwidth_loss_mbps']}Mbps，"
            f"风险分 {item['risk_score']}"
        )
        if edge:
            out.append(
                f"    建议新增冗余边：{edge['endpoints'][0]} <-> {edge['endpoints'][1]}"
                f"（{edge['reason']}）"
            )
    if plan["overlaps"]:
        out.append("割点影响集合重叠分析：")
        for overlap in plan["overlaps"]:
            out.append(
                f"  - {overlap['cut_a']} / {overlap['cut_b']}："
                f"重叠码头 {overlap['shared_terminals']}；{overlap['compound_effect']}"
            )
            out.append(f"    取舍：{overlap['order_rationale']}")
    else:
        out.append("割点影响集合无重叠。")
    return out


def render_event_section(records):
    out = [_line(), "六、故障事件增量重算与全量对账", _line("-")]
    for record in records:
        recon = record["reconciliation"]
        out.append(
            f"{record['event_id']} t={record['time']} {record['node']} {record['kind']}："
            f"重算 {len(record['recomputed_nodes'])} 个节点 {record['recomputed_nodes']}，"
            f"复用 {len(record['reused_nodes'])} 个，割点 {record['cut_nodes_after']}"
        )
        if recon["consistent"]:
            out.append("    对账：无分歧（增量与全量逐节点一致）")
        else:
            out.append(
                f"    对账分歧：首个节点 {recon['first_divergent_node']}，"
                f"分歧字段 {recon['divergent_fields']}，触发事件 {recon['event_id']}"
            )
        if record["cross_check_mismatches"]:
            out.append("    并查集/BFS 交叉比对出现分歧！")
    return out


def render_view(view):
    out = [_line(), f"七、节点移除诊断视图：{view['node']}", _line("-")]
    out.append(
        f"角色 {ROLE_LABELS[view['node_role']]}  是否割点 {view['is_cut']}  "
        f"数据版本 {view['data_version']}（声明 v{view['declaration_version']} / "
        f"种子 {view['seed']} / 已应用事件 {view['applied_events']}）"
    )
    out.append(
        f"移除前分量 {view['components_before']} -> 移除后 {view['components_after']}"
        f"（新增 {view['added_components']}）"
    )
    for idx, comp in enumerate(view["components"], start=1):
        tag = "含岸基服务" if comp["has_shore"] else "无岸基服务（失去回传）"
        out.append(f"  分量 {idx}（{tag}）成员 {comp['members']}")
        if comp["terminals"]:
            out.append(f"    码头：{comp['terminals']}")
        if comp["shore_services"]:
            out.append(f"    岸基服务：{comp['shore_services']}")
    out.append("断裂链路：")
    for edge in view["broken_edges"]:
        red = "冗余" if edge["redundant"] else "主用"
        out.append(
            f"  - {edge['edge_id']} {edge['endpoints'][0]} <-> {edge['endpoints'][1]} "
            f"{edge['bandwidth_mbps']}Mbps 权重 {edge['weight']} {red}"
        )
    out.append("可用备用通路：")
    for terminal_id, info in view["backup_paths"].items():
        if info["status"] == "NO_PATH":
            out.append(f"  - {terminal_id}: 无可用通路")
            continue
        for route in info["routes"]:
            out.append(
                f"  - {terminal_id} 排名 {route['rank']}："
                f"{' -> '.join(route['node_sequence'])}，瓶颈 {route['bottleneck_mbps']}Mbps"
            )
    if view["cross_check_mismatch"]:
        out.append(f"交叉比对分歧：{view['cross_check_mismatch']}")
    return out
