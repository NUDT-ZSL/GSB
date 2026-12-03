"""研究员可读的中文文本渲染（CLI 与交互式演示共用）。"""

from __future__ import annotations

import unicodedata


def _width(text: str) -> int:
    return sum(2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1 for ch in str(text))


def _pad(text: object, width: int) -> str:
    s = str(text)
    gap = width - _width(s)
    return s + " " * max(0, gap)


def _table(headers: list[str], rows: list[list[object]]) -> str:
    widths = [_width(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], _width(cell))
    lines = ["  ".join(_pad(h, widths[i]) for i, h in enumerate(headers))]
    lines.append("  ".join("-" * widths[i] for i in range(len(headers))))
    for row in rows:
        lines.append("  ".join(_pad(cell, widths[i]) for i, cell in enumerate(row)))
    return "\n".join(lines)


def _pct(value: float) -> str:
    return f"{value * 100:.1f}%"


def render_graph_section(graph: dict) -> list[str]:
    out = ["【1】技能依赖图与环路处理"]
    if not graph.get("cycles"):
        out.append("  未检测到依赖环，依赖图本身即为 DAG。")
    else:
        out.append(f"  检测到 {graph['cycle_count']} 个环，环路成员：")
        for idx, cycle in enumerate(graph["cycles"], start=1):
            members = " → ".join(cycle["members"] + [cycle["members"][0]])
            out.append(f"    环{idx}：{members}")
            out.append(f"      涉及边：{', '.join(cycle['edge_ids'])}")
        if graph.get("broken_edges"):
            out.append("  破环处理（产出供路径生成使用的无环 DAG）：")
            for b in graph["broken_edges"]:
                out.append(f"    - 停用边 {b['edge_id']}：{b['prerequisite']}→{b['successor']}"
                           f"（来源 {b['source']}，信任度 {b['trust']}）")
                out.append(f"      规则：{b['rule']}")
                out.append(f"      说明：{b['reason']}")
        else:
            out.append("  严格策略下环不可打破，分析已中止（见错误输出）。")
    out.append(f"  破环后 DAG 活跃依赖边数：{graph.get('dag_edge_count', '?')}")
    return out


def render_downgrade_section(matrix: dict) -> list[str]:
    out = ["【2】需求矩阵归一化与低支持降权清单"]
    out.append("  归一化口径：按职位行归集原始计数，降权边先乘折扣，再按职位行份额归一；"
               "同一技能在不同职位的权重分别保留。")
    downgrades = matrix.get("downgrade_list", [])
    if not downgrades:
        out.append("  本次快照没有触发降权的需求边。")
    else:
        rows = [[d["edge_id"], d["job"], d["skill"], d["raw_count"],
                 d["min_support"], d["discount"], f"{d['adjusted_count']:g}"]
                for d in downgrades]
        out.append(_table(["需求边", "职位", "技能", "原始计数", "最小支持数", "降权系数", "调整计数"], rows))
        for d in downgrades:
            out.append(f"  · 降权原因：{d['reason']}")
    flags = [f for f in matrix.get("support_flags", []) if not f["downweighted"]]
    if flags:
        out.append("  低于最小支持数但未降权（非孤立单次）的边：")
        for f in flags:
            out.append(f"  · {f['reason']}")
    return out


def render_gaps_section(gaps: dict) -> list[str]:
    out = [f"【3】缺口识别与严重度排序（目标职位：{gaps['job_name']} {gaps['job_id']}；"
           f"掌握阈值自评≥{gaps['mastery_level_threshold']}）"]
    covered = gaps.get("covered", [])
    if covered:
        out.append("  已覆盖（学员达到掌握阈值）：" +
                   "、".join(f"{c['skill_name']}({c['skill_id']},自评{c['self_level']})"
                             for c in covered))
    rows = []
    for g in gaps["gaps"]:
        c = g["components"]
        rows.append([
            g["rank"], g["skill_id"], g["skill_name"], f"{g['severity']:.4f}",
            f"{c['demand_weight']:.4f}", f"{c['proficiency_ceiling']:.2f}",
            c["unmet_prereq_count"], f"{c['prereq_pressure']:.2f}",
        ])
    out.append(_table(
        ["排序", "技能ID", "技能名称", "严重度", "需求权重", "自评上限", "未满足前置数", "前置压力"],
        rows))
    out.append("  严重度 = 0.50×需求权重 + 0.25×(1-自评上限/5) + 0.25×min(未满足前置数,4)/4")
    for g in gaps["gaps"]:
        c = g["components"]
        out.append(
            f"  #{g['rank']} {g['skill_id']} {g['skill_name']}："
            f"severity={g['severity']:.4f} = "
            f"0.5×{c['demand_weight']:.4f}(贡献{c['demand_contribution']:.4f}) + "
            f"0.25×{c['proficiency_gap']:.2f}(贡献{c['proficiency_contribution']:.4f},"
            f"自评上限 {c['proficiency_ceiling']:.2f}) + "
            f"0.25×{c['prereq_pressure']:.2f}(前置 {c['unmet_prereq_count']}/{c['prereq_cap']},"
            f"贡献{c['prereq_contribution']:.4f})"
        )
        if g["unmet_prereqs"]:
            detail = "、".join(
                f"{p['skill_id']}({p['skill_name']},{p['status']}"
                f"{'，非任何职位要求' if not p['required_by_any_job'] else ''})"
                for p in g["unmet_prereqs"])
            out.append(f"      未满足前置：{detail}")
        if g["downweighted"]:
            out.append("      注意：该缺口对应需求边为低支持降权边。")
    return out


def render_path_overview(path: dict) -> list[str]:
    out = [f"【4】带前置约束的学习路径（共 {path['path_length']} 项，"
           f"置信度阈值 {path['confidence_threshold']}）"]
    verify = path.get("constraint_verification", {})
    out.append("  前置约束校验：" + ("全部通过 ✔" if verify.get("all_path_constraints_satisfied")
                                    else "存在未满足项 ✘"))
    rows = []
    for item in path["items"]:
        conf = item["confidence"]
        flag = "需复核" if conf["needs_manual_review"] else "达标"
        kind = "目标缺口" if item["is_target_job_gap"] else "前置引入"
        rows.append([item["position"], item["skill_id"], item["skill_name"], kind,
                     f"{conf['confidence_score']:.3f}", flag])
    out.append(_table(["位置", "技能ID", "技能名称", "类型", "置信度", "标记"], rows))
    out.append("  路径序列：" + " → ".join(f"{it['position']}.{it['skill_id']}" for it in path["items"]))
    blocked = path.get("blocked_gaps", [])
    if blocked:
        out.append(f"  无法进入路径的缺口（{len(blocked)} 个）：")
        for b in blocked:
            out.append(f"    ✖ {b['skill_id']} {b['skill_name']}（缺口排序第 {b['gap_rank_in_severity']}）")
            out.append(f"      原因：{b['block_reason']}")
            for chain in b.get("dependency_chains", []):
                out.append(f"      依赖链：{' → '.join(chain)}")
    return out


def render_item_detail(item: dict) -> list[str]:
    pe = item["path_evidence"]
    conf = item["confidence"]
    out = [f"  ── 第 {item['position']} 位：{item['skill_id']} {item['skill_name']}"
           f"（{item['category'] or '未分类'}）──"]
    if item["is_target_job_gap"]:
        out.append(f"    身份：目标职位缺口（严重度排序第 {item['gap_rank_in_severity']}）；"
                   f"锚点严重度 {item['anchor_severity']:.4f}；服务锚点 {', '.join(item['anchor_gap_ids'])}")
    else:
        out.append(f"    身份：非目标职位直接要求，作为前置技能引入；服务锚点 {', '.join(item['anchor_gap_ids'])}")
    out.append("    前置满足情况：")
    if not pe["prerequisite_satisfaction"]:
        out.append("      无直接前置（图中为根技能），前置完整度记 1.0。")
    for p in pe["prerequisite_satisfaction"]:
        edge = f"，依赖边 {p['dependency_edge_id']}({p['dependency_edge_source']})" if p.get("dependency_edge_id") else ""
        level = f"，自评 {p['self_level']}" if p.get("self_level") is not None else ""
        out.append(f"      · {p['prerequisite_skill_id']} {p['prerequisite_skill_name']}："
                   f"{p['status_label']}{level}{edge}")
    counts = pe["prereq_counts"]
    out.append(f"      小计：直接前置 {counts['total_direct_prerequisites']} 个，"
               f"已满足 {counts['satisfied']}（已掌握 {counts['satisfied_by_mastery']}、"
               f"路径更早 {counts['satisfied_by_earlier_path']}）。")
    dem = pe["target_job_demand"]
    if dem["directly_required_by_target_job"]:
        dw = "（低支持降权边）" if dem.get("downweighted") else ""
        out.append(f"    目标职位需求强度：分值 {dem['demand_strength_score']:.4f}"
                   f"（原始计数 {dem['raw_count']}，原始份额 {dem['raw_share']:.4f}，"
                   f"强度分位 {dem['demand_percentile']:.2f}{dw}，边 {dem['edge_id']}）")
    else:
        out.append(f"    目标职位需求强度：{dem['note']}")
    hist = pe["history_cases"]
    if hist["has_history_evidence"]:
        tiers = []
        for c in hist["adopted_cases"]:
            tiers.append(f"{c['case_id']}[{c['tier_label']}]")
        out.append(f"    历史案例证据：采纳 {hist['adopted_case_count']} 个"
                   f"（同职位 {hist['same_job_case_count']}、跨职位 {hist['cross_job_case_count']}）："
                   + "、".join(tiers))
    else:
        out.append("    历史案例证据：无历史证据（adopted_case_ids=[]，该字段显式为空，"
                   "需研究员人工复核）。")
    out.append(f"    置信度：{conf['confidence_score']:.4f} / 阈值 {conf['confidence_threshold']}"
               f" → {conf['review_flag_label']}")
    for f in conf["factors"]:
        out.append(f"      因子 {f['label']}({f['name']})：值={f['value']:.4f}，"
                   f"权重={f['weight']:.2f}，加权得分={f['weighted_score']:.4f}，"
                   f"较满分拉低={f['shortfall']:.4f}")
    if conf["review_reasons"]:
        out.append("    降分/复核因子明细：")
        for reason in conf["review_reasons"]:
            out.append(f"      ! {reason}")
    return out


def render_full_report(analysis: dict, detail_positions: list[int] | None = None) -> str:
    """渲染完整分析报告；detail_positions 给定时只展开指定位置的证据。"""
    a = analysis["analysis"] if "analysis" in analysis else analysis
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append(f"职业转型学习路径内核报告  快照 {a['snapshot_id']}（{a['version_label']}）")
    stu = a["student"]
    lines.append(f"学员：{stu['student_id']} {stu.get('name', '')}；"
                 f"技能自评：{', '.join(f'{k}:{v}' for k, v in sorted(stu['skills'].items()))}")
    lines.append(f"目标职位：{a['job_id']} {a['job_name']}；置信度阈值：{a['confidence_threshold']}")
    lines.append("=" * 78)
    lines += render_graph_section(a["graph"])
    lines.append("")
    lines += render_downgrade_section(a["demand_matrix"])
    lines.append("")
    lines += render_gaps_section(a["gaps"])
    lines.append("")
    lines += render_path_overview(a["path"])
    lines.append("")
    lines.append("【5】逐技能路径证据与置信度因子")
    items = a["path"]["items"]
    if detail_positions:
        wanted = set(detail_positions)
        items = [it for it in items if it["position"] in wanted]
    for item in items:
        lines += render_item_detail(item)
        lines.append("")
    review_items = [it for it in a["path"]["items"] if it["confidence"]["needs_manual_review"]]
    lines.append("【复核提示】")
    if review_items:
        for it in review_items:
            lines.append(f"  · 第 {it['position']} 位 {it['skill_id']} {it['skill_name']} "
                         f"置信度 {it['confidence']['confidence_score']:.4f} 低于阈值，需人工复核。")
    else:
        lines.append("  全部推荐技能置信度均达到阈值。")
    blocked = a["path"].get("blocked_gaps", [])
    if blocked:
        lines.append(f"  另有 {len(blocked)} 个缺口无法进入路径，见【4】阻塞清单。")
    return "\n".join(lines)


def render_compare(diff: dict) -> str:
    c = diff["comparison"]
    lines = ["=" * 78, "版本对比视图（快照整体替换后重算）", "=" * 78]
    lines.append(f"旧版本：{c['old_snapshot']['snapshot_id']}（{c['old_snapshot']['version_label']}）")
    lines.append(f"新版本：{c['new_snapshot']['snapshot_id']}（{c['new_snapshot']['version_label']}）")
    lines.append(f"学员 {c['student_id']} → 职位 {c['job_id']} {c['job_name']}，"
                 f"阈值 {c['confidence_threshold']}")
    lines.append("")
    lines.append("【A】边变化（快照集合对比）")
    if not c["edge_changes"]:
        lines.append("  依赖边与需求边无变化。")
    for ch in c["edge_changes"]:
        lines.append(f"  {ch['change_id']} [{ch['kind']}] {ch['summary']}")
    rd = c["recommendation_diff"]
    lines.append("")
    lines.append("【B】推荐技能变化")
    lines.append("  旧路径：" + " → ".join(rd["old_sequence"]))
    lines.append("  新路径：" + " → ".join(rd["new_sequence"]))
    lines.append("")
    lines.append(f"  新增推荐技能（{len(rd['added_recommendations'])}）：")
    for e in rd["added_recommendations"]:
        lines.append(f"    + {e['skill_id']} {e['skill_name']}（新位置 {e['new_position']}，"
                     f"置信度 {e['confidence_score']}，复核标记 {e['needs_manual_review']}）")
        lines.append(f"        原因：{e['structural_cause']}")
        refs = "、".join(f"{r['change_id']}({r['kind']})" for r in e["causal_edge_changes"]) or "无单一边变化可解释"
        lines.append(f"        归因边变化：{refs}")
    lines.append(f"  退出推荐技能（{len(rd['removed_recommendations'])}）：")
    for e in rd["removed_recommendations"]:
        lines.append(f"    - {e['skill_id']} {e['skill_name']}（旧位置 {e['old_position']}，"
                     f"类型 {e['cause_type']}）")
        lines.append(f"        原因：{e['structural_cause']}")
        refs = "、".join(f"{r['change_id']}({r['kind']})" for r in e["causal_edge_changes"]) or \
               "（反事实单变回放未单独复现，属多变化交互）"
        lines.append(f"        归因边变化：{refs}")
    lines.append(f"  路径顺序变动（{len(rd['order_changes'])}）：")
    for o in rd["order_changes"]:
        lines.append(f"    ~ {o['skill_id']} {o['skill_name']}：位置 {o['old_position']} → "
                     f"{o['new_position']}（Δ{o['position_delta']:+d}）")
        refs = "、".join(f"{r['change_id']}({r['kind']})" for r in o["causal_edge_changes"]) or \
               "（由新增/退出项与严重度重排共同导致，见反事实回放）"
        lines.append(f"        归因边变化：{refs}")
    lines.append("")
    lines.append("【C】反事实单变量回放（每条边变化单独施加到旧快照）")
    for r in c["counterfactual_replays"]:
        eff = r["counterfactual_effect"]
        if "error" in eff:
            lines.append(f"  {r['change_id']} {r['summary']} → 回放异常：{eff['error']}")
            continue
        parts = []
        if eff["added"]:
            parts.append("新增 " + ",".join(eff["added"]))
        if eff["removed"]:
            parts.append("退出 " + ",".join(eff["removed"]))
        if eff["order_changed"]:
            parts.append("顺序 " + ",".join(
                f"{o['skill_id']}:{o['old_position']}→{o['new_position']}"
                for o in eff["order_changed"]))
        lines.append(f"  {r['change_id']} [{r['kind']}] → {'; '.join(parts) if parts else '推荐序列无变化'}")
    if c.get("new_blocked_gaps"):
        lines.append("")
        lines.append("【D】新版本阻塞缺口")
        for b in c["new_blocked_gaps"]:
            lines.append(f"  ✖ {b['skill_id']} {b['skill_name']}：{b['block_reason']}")
    return "\n".join(lines)
