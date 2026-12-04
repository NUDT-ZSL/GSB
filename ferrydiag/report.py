"""把快照与归因渲染为调度员可读的 Markdown 诊断视图。"""

from .model import (
    REASON_LABELS,
    STATE_LABELS,
    TIDE_LABELS,
    E_CONFLICT,
)


def _table(headers, rows):
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        cells = ["" if cell is None else str(cell).replace("\n", " ") for cell in row]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _state_tag(state):
    return f"{state}（{STATE_LABELS.get(state, state)}）"


def render_main_report(sample, graph, full_ticks, attribution, compare,
                       version_diff, round_info):
    diagnosis = graph["diagnosis"]
    seed = sample["seed"]
    lines = []
    lines.append("# 渡轮靠泊组件启用顺序与断裂诊断报告")
    lines.append("")
    lines.append(f"- 固定种子：`{seed}`（相同种子重复运行结果完全一致）")
    lines.append(f"- 本轮版本：`{round_info['round_id']}`，内容指纹 `{round_info['content_sha256'][:12]}`")
    lines.append(
        f"- 实体 {diagnosis['entity_count']} 个 / 组件 {diagnosis['component_count']} 个 / "
        f"依赖边 {diagnosis['edge_count']} 条（有效 {diagnosis['valid_edge_count']}，"
        f"断裂 {diagnosis['missing_prerequisite_count']}）"
    )
    lines.append(
        f"- 循环依赖 {diagnosis['cycle_count']} 组；"
        f"E_CONFLICT 裁决记录 "
        f"{sum(1 for a in attribution['mutex_arbitrations'] if a['outcome'] == E_CONFLICT)} 条；"
        f"悬空来源链 {len(attribution['dangling_sources'])} 条"
    )
    lines.append(
        f"- 增量重算 vs 全量重算：**{'一致 ✅' if compare['consistent'] else '不一致 ❌'}**"
        f"（比对 {compare['checked_entity_tick_pairs']} 个实体-时刻对，"
        f"序列差异 {compare['sequence_mismatch_count']} 处）"
    )
    if version_diff.get("status") == "no_previous":
        lines.append("- 版本比对：本轮为首个持久化轮次，无上一轮基准")
    else:
        lines.append(
            f"- 版本比对：上一轮 `{version_diff['previous_round']}` → 本轮 "
            f"`{version_diff['current_round']}`，序列发生变化的实体 "
            f"{version_diff['changed_entity_count']} 个"
        )
    lines.append("")
    lines.append("> 排序规则：拓扑约束优先；每一步在前置均已启用的候选中按启用代价 `cost` 升序，")
    lines.append("> 代价相同按组件 `cid` 字典序；实体内序列为实体内部依赖的稳定拓扑序。")
    lines.append("")

    # ---- 1. 装配映射 ----
    lines.append("## 1. 实体 → 组件装配映射")
    lines.append("")
    rows = []
    for assembly in diagnosis["assembly"]:
        rows.append([
            assembly["entity_id"],
            "舱室" if assembly["entity_type"] == "cabin" else "登船口",
            assembly["name"],
            assembly.get("serves_gate") or "-",
            ", ".join(assembly["component_ids"]),
        ])
    lines.append(_table(["实体", "类型", "名称", "服务/归属登船口", "挂载组件 cid"], rows))
    lines.append("")

    # ---- 2. 依赖边清单 ----
    lines.append("## 2. 组件依赖有向图边清单（src 前置 → dst 后继）")
    lines.append("")
    rows = []
    for edge in diagnosis["edges"]:
        rows.append([
            edge["edge_id"],
            f"{edge['src']}" + (f"（{edge['src_entity']}）" if edge["src_entity"] else "（未挂载）"),
            f"{edge['dst']}（{edge['dst_entity']}）",
            "有效" if edge["status"] == "valid" else "缺失前置断裂",
        ])
    lines.append(_table(["边编号", "前置 src", "后继 dst", "状态"], rows))
    lines.append("")

    # ---- 3. 断裂归因与悬空来源 ----
    lines.append("## 3. 依赖断裂归因与悬空表现来源")
    lines.append("")
    if not attribution["break_attributions"]:
        lines.append("未检测到循环依赖或缺失前置。")
        lines.append("")
    for record in attribution["break_attributions"]:
        if record["code"] == "MISSING_PREREQUISITE":
            lines.append(f"### 断裂归因 {record['edge_id']}：缺失前置 `{record['missing_prerequisite']}`")
            lines.append("")
            lines.append(f"- 断裂边：`{record['broken_edge']['src']}` → `{record['broken_edge']['dst']}`"
                         f"（边 `{record['edge_id']}`）")
            lines.append(f"- 受影响组件（降级禁用）：`{record['affected_component']}`"
                         f"（实体 `{record['affected_entity']}`）")
            lines.append(f"- 涉及实体：{', '.join(record['involved_entities'])}")
            lines.append(f"- 下游受影响组件：{', '.join(record['downstream_components']) or '无'}")
            lines.append(f"- 受影响实体集合：{', '.join(record['affected_entities'])}")
            lines.append(f"- **阻挡登船口：{', '.join(record['blocking_gates']) or '无'}**")
            lines.append(f"- 降级依据：{record['basis']}")
        else:
            lines.append(f"### 断裂归因 {record['cycle_id']}：循环依赖")
            lines.append("")
            lines.append(f"- 环上组件：{', '.join(f'`{n}`' for n in record['nodes'])}")
            edge_desc = "；".join(f"{e['edge_id']} `{e['src']}`→`{e['dst']}`"
                                  for e in record["cycle_edges"])
            lines.append(f"- 环内边：{edge_desc}")
            lines.append(f"- 涉及实体：{', '.join(record['involved_entities'])}")
            lines.append(f"- 下游受影响组件：{', '.join(record['downstream_components']) or '无'}")
            lines.append(f"- 受影响实体集合：{', '.join(record['affected_entities'])}")
            lines.append(f"- **阻挡登船口：{', '.join(record['blocking_gates']) or '无'}**")
            lines.append(f"- 降级依据：{record['basis']}")
        lines.append("")

    lines.append("### 悬空表现来源链（舱门未开 / 授权不足却试图放桥的定位依据）")
    lines.append("")
    if not attribution["dangling_sources"]:
        lines.append("所有应表现的接桥组件均已按序启用，未发现悬空来源。")
        lines.append("")
    else:
        for idx, source in enumerate(attribution["dangling_sources"], start=1):
            tick_ref = (f"事件#{source['event_seq']}" if source["event_seq"] is not None
                        else "基线")
            chain_text = " → ".join(
                f"{node['cid']}[{node['state']}"
                + (f"/{node['reason_code']}" if node.get("reason_code") else "")
                + "]"
                + (f"({node['edge_id']})" if node.get("edge_id") else "")
                for node in source["chain"]
            )
            lines.append(
                f"{idx}. [{tick_ref} t{source['tick_index']}] 登船口 `{source['gate_entity']}`"
                f" 的 `{source['component']}`（{source['component_name']}）状态="
                f"`{source['final_state']}`；链路：{chain_text}"
            )
            lines.append(f"    - 结论：{source['conclusion']}")
        lines.append("")

    # ---- 4. 互斥裁决 ----
    lines.append("## 4. 互斥规则裁决结果")
    lines.append("")
    rows = []
    for arb in attribution["mutex_arbitrations"]:
        if arb["outcome"] == "IDLE":
            continue
        cand_text = ", ".join(
            f"{r['cid']}(P{r['priority']},cost{r['cost']},"
            f"{'候选' if r['eligible'] and not r['structural_defects'] else ('不满足:' + str(r['ineligible_reason']) if not r['eligible'] else '结构缺陷')})"
            for r in arb["candidates"]
        )
        if arb["outcome"] == E_CONFLICT:
            verdict = f"**{E_CONFLICT}** 冲突: {', '.join(arb['conflicting_components'])}"
        elif arb["outcome"] == "SINGLE_CANDIDATE":
            verdict = f"单一候选 → 启用 `{arb['winner']}`"
        else:
            verdict = f"优先级裁决 → 胜出 `{arb['winner']}`"
        tick_ref = f"#{arb['event_seq']}" if arb["event_seq"] is not None else "基线"
        rows.append([
            f"t{arb['tick_index']}/{tick_ref}",
            arb["group_id"],
            arb["entity_id"],
            arb["rule"],
            cand_text,
            verdict,
        ])
    lines.append(_table(["时刻", "互斥组", "实体", "规则", "候选（优先级/代价/资格）", "裁决"], rows))
    lines.append("")

    # ---- 5. 逐时刻逐实体序列 ----
    lines.append("## 5. 逐时刻实体组件启用序列快照")
    lines.append("")
    for tick in full_ticks:
        ctx = tick["context"]
        event_ref = f"事件序号 {tick['event_seq']}" if tick["event_seq"] is not None else "初始基线"
        lines.append(f"### t{tick['tick_index']}（{event_ref}）{tick['title']}")
        lines.append("")
        lines.append(
            f"当前上下文：潮位 {TIDE_LABELS.get(ctx['tide'], ctx['tide'])}"
            f"（{ctx['tide_cm']}cm）；授权 "
            + ", ".join(f"{g}={'是' if v else '否'}" for g, v in sorted(ctx["auth"].items()))
            + "；切换 "
            + ", ".join(f"{e}={'开' if v else '关'}" for e, v in sorted(ctx["switch"].items()))
        )
        lines.append("")
        lines.append(f"全局启用顺序（跨实体拓扑+代价）：`{' → '.join(tick['global_enable_order'])}`")
        lines.append("")
        for entity_id in sorted(tick["entities"]):
            entity = tick["entities"][entity_id]
            e_meta = graph["entity_by_id"][entity_id]
            seq = entity["sequence"]
            seq_text = " → ".join(
                f"{cid}(cost{entity['states'][cid]['cost']})" for cid in seq
            ) or "（本时刻无启用组件）"
            lines.append(f"- **{entity_id} {e_meta['name']}** 启用序列：{seq_text}")
            non_enabled = [
                st for cid, st in sorted(entity["states"].items())
                if st["state"] != "enabled"
            ]
            if non_enabled:
                rows = []
                for st in non_enabled:
                    basis = st.get("basis") or {}
                    basis_text = st.get("reason_label", "")
                    if basis.get("edge_id"):
                        basis_text += f"；边 {basis['edge_id']}"
                    if basis.get("src") and basis.get("dst"):
                        basis_text += f"（{basis['src']}→{basis['dst']}）"
                    if basis.get("group_id"):
                        basis_text += f"；互斥组 {basis['group_id']}"
                    if basis.get("winner"):
                        basis_text += f"；胜出 {basis['winner']}"
                    rows.append([st["cid"], _state_tag(st["state"]),
                                 st.get("reason_code") or "-", basis_text])
                lines.append("")
                lines.append(_table(["组件", "状态", "原因码", "降级/阻挡依据"], rows))
        lines.append("")

    # ---- 6. 增量比对 ----
    lines.append("## 6. 依赖闭包增量重算与全量比对")
    lines.append("")
    lines.append(
        f"比对结论：**{'完全一致' if compare['consistent'] else '存在差异'}**；"
        f"首个差异：`{compare['first_mismatch']}`"
    )
    lines.append("")
    rows = []
    for event_report in compare.get("events", []):
        rows.append([
            event_report["event_seq"],
            event_report["title"],
            ", ".join(event_report["affected_entities"]),
            event_report["recomputed_entity_count"],
            len(event_report["carried_entities"]),
            event_report["closure_component_count"],
        ])
    lines.append(_table(
        ["事件序号", "事件", "闭包受影响实体（重算）", "重算实体数", "沿用实体数", "闭包组件数"],
        rows,
    ))
    lines.append("")

    # ---- 7. 版本变化 ----
    lines.append("## 7. 持久化轮次与版本变化")
    lines.append("")
    if version_diff.get("status") == "no_previous":
        lines.append("本轮为首轮，快照与归因已写入 `snapshots/rounds/round_0001/`，"
                     "下一轮将以本轮为基准比对实体序列变化。")
    else:
        lines.append(f"- 上一轮：`{version_diff['previous_round']}`；本轮：`{version_diff['current_round']}`")
        lines.append(f"- 内容指纹变化：`{version_diff.get('previous_sha256','')[:12]}` → "
                     f"`{version_diff.get('current_sha256','')[:12]}`")
        if version_diff["changed_entity_count"] == 0:
            lines.append("- 重复运行同一固定种子：**所有实体在所有时刻的启用序列均未改变**。")
        else:
            rows = []
            for item in version_diff["changed_entities"]:
                rows.append([
                    item["entity_id"],
                    ", ".join(str(s) for s in item["changed_tick_indexes"]),
                    ", ".join(str(s) for s in item["changed_event_seqs"]),
                ])
            lines.append(_table(["发生变化的实体", "变化时刻 tick_index", "变化事件序号"], rows))
    lines.append("")
    lines.append("## 8. 输出文件")
    lines.append("")
    lines.append("- `data/sample_seed_{seed}.json`：固定种子生成的输入样本。")
    lines.append("- `snapshots/rounds/<轮次>/`：每轮的装配映射、边清单、图诊断、快照、归因、增量比对、版本差异与报告。")
    lines.append("- `diagnostics/diagnostic_report.md`：本报告最新版；`diagnostics/by_entity/<实体>.md`：逐实体诊断视图。")
    lines.append("- `python3 run.py verify`：两次隔离运行哈希比对 + 验收测试。")
    lines.append("")
    return "\n".join(lines)


def render_entity_view(entity_id, sample, graph, full_ticks, attribution):
    diagnosis = graph["diagnosis"]
    entity = graph["entity_by_id"][entity_id]
    assembly = next(a for a in diagnosis["assembly"] if a["entity_id"] == entity_id)
    lines = [
        f"# 实体诊断视图：`{entity_id}` {entity['name']}",
        "",
        f"- 类型：{'舱室' if entity['type'] == 'cabin' else '登船口'}"
        + (f"；服务登船口 `{entity['serves_gate']}`" if entity.get("serves_gate") else ""),
        f"- 组件数：{len(assembly['component_ids'])}",
        "",
        "## 组件声明与装配",
        "",
    ]
    rows = []
    for comp in assembly["components"]:
        deps = ", ".join(comp.get("depends_on", [])) or "-"
        tide = ", ".join(comp["tide_in"]) if comp.get("tide_in") else "不限"
        auth = "是" if comp.get("auth_required") else "否"
        mutex = comp.get("mutex_group", "-")
        priority = comp.get("priority", "-") if comp.get("mutex_group") else "-"
        switch = "需切换" if comp.get("switch_required", True) else "常驻"
        rows.append([comp["cid"], comp["kind"], comp["name"], comp["cost"],
                     deps, tide, auth, switch, f"{mutex}(P{priority})" if comp.get("mutex_group") else "-"])
    lines.append(_table(
        ["组件 cid", "类型", "名称", "代价", "依赖前置", "潮位适用", "需授权", "切换", "互斥组/优先级"],
        rows,
    ))
    lines.append("")

    own_defects = []
    for cid, defects in diagnosis["structural_defects"].items():
        if graph["comp_by_id"][cid]["entity_id"] == entity_id:
            for defect in defects:
                own_defects.append((cid, defect))
    lines.append("## 结构缺陷与降级依据")
    lines.append("")
    if not own_defects:
        lines.append("该实体挂载的组件未直接命中循环依赖或缺失前置。")
    else:
        for cid, defect in own_defects:
            lines.append(f"- `{cid}`：`{defect['defect']}`（依据 `{defect.get('ref')}`）—— {defect['basis']}")
    lines.append("")

    rules = [r for r in sample["mutex_rules"] if r["entity_id"] == entity_id]
    if rules:
        lines.append("## 互斥规则")
        lines.append("")
        for rule in rules:
            lines.append(f"- 组 `{rule['group_id']}`：{rule['name']}；裁决规则 `{rule['rule']}`，"
                         f"平局策略 `{rule['tie_policy']}`；成员：{', '.join(rule['components'])}")
        lines.append("")

    lines.append("## 逐时刻启用序列与组件状态")
    lines.append("")
    for tick in full_ticks:
        entity_tick = tick["entities"][entity_id]
        ctx = tick["context"]
        event_ref = f"事件#{tick['event_seq']}" if tick["event_seq"] is not None else "基线"
        seq = entity_tick["sequence"]
        lines.append(f"### t{tick['tick_index']} {event_ref} · {tick['title']}")
        lines.append("")
        lines.append(
            f"上下文：潮位 {TIDE_LABELS.get(ctx['tide'], ctx['tide'])}；"
            f"本实体切换={'开' if ctx['switch'].get(entity_id) else '关'}"
            + (f"；登船口授权 {('是' if ctx['auth'].get(entity_id) else '否')}"
               if entity["type"] == "gate"
               else (f"；服务登船口 {entity['serves_gate']} 授权 "
                     f"{('是' if ctx['auth'].get(entity['serves_gate']) else '否')}"
                     if entity.get("serves_gate") else ""))
        )
        lines.append("")
        if seq:
            lines.append("启用序列：" + " → ".join(f"`{cid}`" for cid in seq))
        else:
            lines.append("启用序列：（空）")
        lines.append("")
        rows = []
        for cid in sorted(entity_tick["states"]):
            st = entity_tick["states"][cid]
            if st["state"] == "enabled":
                continue
            basis = st.get("basis") or {}
            detail = st.get("reason_label", "")
            if basis.get("edge_id"):
                detail += f"；断裂/依赖边 {basis['edge_id']}"
            if basis.get("src") and basis.get("dst"):
                detail += f"（`{basis['src']}`→`{basis['dst']}`）"
            if basis.get("prerequisite_reason"):
                detail += f"；前置状态={basis['prerequisite_state']}/" \
                          f"{REASON_LABELS.get(basis['prerequisite_reason'], basis['prerequisite_reason'])}"
            if basis.get("group_id"):
                detail += f"；互斥组 {basis['group_id']}"
            rows.append([cid, _state_tag(st["state"]), st.get("reason_code") or "-", detail])
        if rows:
            lines.append(_table(["被禁用/未启用组件", "状态", "原因码", "对应依赖边与降级依据"], rows))
        else:
            lines.append("本时刻全部组件均已启用（无降级/阻挡）。")
        lines.append("")

    lines.append("## 关联悬空来源链")
    lines.append("")
    related = [s for s in attribution["dangling_sources"] if s["gate_entity"] == entity_id
               or any(node["cid"].startswith(entity_id + ".") for node in s["chain"])]
    if not related:
        lines.append("无关联悬空表现记录。")
    else:
        for source in related:
            chain_text = " → ".join(
                f"{node['cid']}[{node['reason_code'] or node['state']}]"
                + (f"({node['edge_id']})" if node.get("edge_id") else "")
                for node in source["chain"]
            )
            tick_ref = f"事件#{source['event_seq']}" if source["event_seq"] is not None else "基线"
            lines.append(f"- t{source['tick_index']} {tick_ref} `{source['component']}`：{chain_text}")
            lines.append(f"  - {source['conclusion']}")
    lines.append("")
    return "\n".join(lines)
