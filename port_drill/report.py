"""Artifact writing and the human-readable dispatch brief (summary.md)."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

from .config import write_json


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json_outputs(output_dir: Path, artifacts: dict[str, Any]) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    written = []
    for filename, payload in artifacts.items():
        written.append(write_json(output_dir / filename, payload))
    return written


def _fmt_interval(boundary: dict[str, Any]) -> str:
    first = boundary["first_affected"]
    last = boundary["last_recovered"]
    span = boundary["span_ticks"]
    last_text = "开放" if last is None else str(last)
    span_text = "?" if span is None else str(span)
    return f"[{first} → {last_text}]（跨度 {span_text}）"


def render_summary_markdown(ctx: dict[str, Any]) -> str:
    plan = ctx["plan"]
    validation = ctx["validation"]
    diagnostics = ctx["diagnostics"]
    main_result = ctx["main_result"]
    verification = ctx["verification"]
    boundary = ctx["boundary"]
    impact = ctx["impact"]
    score_results = ctx["score_results"]
    drill_results = ctx["drill_results"]
    comparison = ctx["comparison"]
    actions = ctx["actions"]
    input_hashes = ctx["input_hashes"]

    lines: list[str] = []
    lines.append("# 港口夜间缆绳报警 · 跨区作业演练编排报告")
    lines.append("")
    lines.append(f"- 固定种子：`{plan.seed}`；逻辑时刻步长：`{plan.logical_step}`；时间单位：逻辑时刻 tick")
    lines.append(
        f"- 依赖图：{validation['counts']['services']} 个服务、"
        f"{validation['counts']['edges']} 条边、{validation['counts']['berths']} 个泊位、"
        f"{validation['counts']['operation_states']} 类作业状态"
    )
    lines.append(
        f"- 参考核对：{'✅ 主流程与独立参考推进器逐事件、逐时刻、逐服务完全一致' if verification['match'] else '❌ 存在不一致，见 verification_report.json'}"
        f"（核对事件 {verification['checked_event_count']} 个、时刻 {verification.get('checked_moment_count', 0)} 个、"
        f"服务 {verification['checked_service_count']} 个；时刻差异 {verification.get('moment_set_difference_count', 0)}）"
    )
    lines.append(f"- 输入文件 SHA256：`{input_hashes['dependency_registry'][:16]}…` / `{input_hashes['cable_events'][:16]}…` / `{input_hashes['window_constraints'][:16]}…`")
    lines.append("")

    lines.append("## 1. 输入校验与可识别性诊断")
    lines.append("")
    if validation["rejections"]:
        lines.append("拒绝清单（被拒绝记录不进入推演）：")
        for rejection in validation["rejections"]:
            lines.append(
                f"- `{rejection['code']}` 目标 `{rejection['target']}`"
                f"（服务标识 `{rejection.get('service_id')}`）：{rejection['reason']}"
            )
    else:
        lines.append("依赖登记表与窗口约束全部通过校验：引用服务均存在、窗口非零长且起止有序，拒绝清单为空。")
    lines.append("")
    if diagnostics["diagnostics"]:
        lines.append("不可识别引用诊断（仅中止对应事件，其余事件照常推进）：")
        lines.append("")
        lines.append("| 事件标识 | 时刻 | 不可识别引用 | 处置 |")
        lines.append("| --- | --- | --- | --- |")
        for diag in diagnostics["diagnostics"]:
            refs = "；".join(f"{item['reference']}={item['value']}" for item in diag["missing_references"])
            lines.append(f"| `{diag['event_id']}` | {diag['time']} | {refs} | {diag['action']} |")
    else:
        lines.append("未发现不可识别的泊位/作业状态引用。")
    lines.append("")

    lines.append("## 2. 各时刻受影响服务集合与不可用服务链")
    lines.append("")
    lines.append("事件处理顺序：同一时刻先 `state_switch` 后 `recovery`，同类型按事件标识字典序。")
    lines.append("")
    lines.append("| 序 | 事件 | 时刻 | 类型 | 受影响服务数 | 受影响集合 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for snap in main_result["event_snapshots"]:
        affected = "、".join(snap["affected_services"]) or "（无）"
        lines.append(
            f"| {snap['sequence_index']} | `{snap['event_id']}` | {snap['time']} | "
            f"{snap.get('event_kind', '')} | {snap['affected_count']} | {affected} |"
        )
    lines.append("")
    lines.append("关键不可用服务链（以直接失能服务为根的活跃依赖链）：")
    lines.append("")
    for snap in main_result["event_snapshots"]:
        if not snap["chains"]:
            continue
        chain_texts = [" → ".join(chain["services"]) for chain in snap["chains"][:6]]
        lines.append(f"- `{snap['event_id']}` @t={snap['time']}：" + "；".join(f"`{text}`" for text in chain_texts))
    lines.append("")

    lines.append("## 3. 失能区间合并表")
    lines.append("")
    lines.append(f"受影响区间合并后的总跨度（停摆时长原始量）：**{main_result['total_downtime_ticks']} 个逻辑时刻**。")
    lines.append("")
    lines.append("| 服务 | 区域 | 等级 | 合并区间（首次波及 → 末次恢复） | 区间总跨度 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for sid in ctx["graph"].service_order:
        row = main_result["interval_table"][sid]
        intervals = "；".join(_fmt_interval(item) for item in row["intervals"]) or "（未波及）"
        lines.append(
            f"| {row['name']}（`{sid}`） | {row['region']} | P{row['grade']} | "
            f"{intervals} | {row['total_span_ticks']} |"
        )
    lines.append("")

    lines.append("## 4. 边界样本判定")
    lines.append("")
    lines.append(f"边界策略：`{plan.raw.get('window_policy', {}).get('boundary', 'closed_inclusive')}`——窗口为闭区间，恰好落在开始/结束时刻不算越窗。")
    lines.append("")
    lines.append("| 判定编号 | 来源 | 服务 | 时刻 | 位置 | 结论 | 理由 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for item in boundary["adjudications"]:
        lines.append(
            f"| `{item['case_id']}` | {item['source']} | `{item['service']}` | {item['time']} | "
            f"{item['boundary_position']} | {item['verdict']} | {item['reason']} |"
        )
    lines.append("")

    lines.append("## 5. 演练步骤时间线（窗口约束求解后）")
    lines.append("")
    for drill in drill_results:
        lines.append(f"### 候选组 {drill['group_id']} · {drill['group_label']}")
        lines.append("")
        lines.append(
            f"求解可行性：{'✅ 可行，求解后四类冲突残余为 0' if drill['feasible'] else '⚠️ 存在不可行项'}；"
            f"窗口中心命中 {drill['center_hits']}/{drill['step_count']}；"
            f"相对候选请求时刻调整 {len(drill['adjustments'])} 步。"
        )
        lines.append("")
        lines.append("| 时序 | 建议序 | 步骤# | 步骤标识 | 服务 | 相位 | 请求时刻 | 求解时刻 | 窗口 | 中心 | 命中中心 | 窗口标注 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
        for entry in drill["timeline"]:
            window_text = f"[{entry['window'][0]},{entry['window'][1]}]" if entry["window"] else "无"
            hit = "是" if entry["center_hit"] else "否"
            lines.append(
                f"| {entry['chronological_index']} | {entry['solve_order_index']} | {entry['step_no']} | "
                f"`{entry['step_id']}` | {entry['service_name']} | {entry['phase']} | "
                f"{entry['requested_time']} | **{entry['scheduled_time']}** | {window_text} | "
                f"{entry['window_center']} | {hit} | {entry['boundary_position']} |"
            )
        lines.append("")
        order_text = " → ".join(f"#{item['step_no']}({item['service']})" for item in drill["suggested_order"])
        lines.append(f"建议先后顺序（拓扑求解）：{order_text}")
        lines.append("")

    lines.append("## 6. 冲突清单与调整建议（原始候选序列）")
    lines.append("")
    for drill in drill_results:
        lines.append(f"### 候选组 {drill['group_id']}（{len(drill['raw_conflicts'])} 项冲突）")
        lines.append("")
        if not drill["raw_conflicts"]:
            lines.append("无冲突。")
        else:
            lines.append("| 冲突编号 | 类型 | 步骤 | 涉及服务 | 越界/重叠量(tick) | 说明 | 建议 |")
            lines.append("| --- | --- | --- | --- | --- | --- | --- |")
            for conflict in drill["raw_conflicts"]:
                steps_text = "、".join(f"#{no}" for no in conflict["step_nos"])
                services_text = "、".join(conflict["services"])
                lines.append(
                    f"| `{conflict['conflict_id']}` | {conflict['type_label']} | {steps_text} | "
                    f"{services_text} | {conflict['magnitude_ticks']} | {conflict['detail']} | {conflict['suggestion']} |"
                )
        lines.append("")
        if drill["adjustments"]:
            lines.append("求解器实际挪动：")
            for adj in drill["adjustments"]:
                lines.append(
                    f"- 步骤#{adj['step_no']} `{adj['step_id']}`（{adj['service']}）："
                    f"{adj['requested_time']} → {adj['scheduled_time']}（Δ={adj['delta_ticks']:+d}，{adj['placement_reason']}）"
                )
        lines.append("")

    lines.append("## 7. 方案评分与区域动作优先级")
    lines.append("")
    lines.append(
        f"影响范围原始指标：受影响服务 {impact['affected_service_count']}/{impact['total_service_count']}，"
        f"服务覆盖率 {impact['service_coverage_ratio']}，加权依赖边下游波及率 "
        f"{impact['weighted_edge_reach_ratio']}（可达边：{ '、'.join(impact['reachable_edges']) }）。"
    )
    lines.append("")
    lines.append("| 候选组 | 停摆得分(权重0.35) | 影响范围得分(权重0.35) | 切换成功率(权重0.30) | 总分 | 原始冲突 | 求解后残余 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for score in score_results:
        lines.append(
            f"| {score['group_id']}（{score['group_label']}） | "
            f"{score['components']['downtime']['component_score']:.4f} | "
            f"{score['components']['coverage']['component_score']:.4f} | "
            f"{score['components']['switch_success']['component_score']:.4f} | "
            f"**{score['total_score']:.4f}** | {score['raw_conflict_count']} | "
            f"{score['residual_conflict_count']} |"
        )
    lines.append("")
    lines.append("各区域可执行动作优先级（评分相同按业务等级升序、服务标识升序稳定决出）：")
    lines.append("")
    lines.append("| 优先级 | 动作 | 区域 | 服务 | 等级 | 合并停摆跨度 | 下游边数 | 优先级分 | 计划切换时刻 | 窗口 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for action in actions:
        lines.append(
            f"| {action['priority_rank']} | `{action['action_id']}` {action['action']} | "
            f"{action['region_name']} | {action['service_name']}（`{action['service']}`） | "
            f"P{action['business_grade']} | {action['merged_outage_span_ticks']} | "
            f"{action['downstream_edge_count']} | {action['priority_score']} | "
            f"t={action['planned_switch_time']} | [{action['window'][0]},{action['window'][1]}] |"
        )
    lines.append("")

    lines.append("## 8. 两组候选选型（三项构成差值）")
    lines.append("")
    for detail in comparison["difference_details"]:
        lines.append(f"- **{detail['component']}**：Alpha={detail['alpha_value']}，Beta={detail['beta_value']}，Δ(Alpha-Beta)={detail['delta_alpha_minus_beta']:+.4f}；{detail['explanation']}")
    lines.append("")
    lines.append(f"**推荐执行：`{comparison['recommended_group']}`**")
    lines.append("")
    lines.append(comparison["recommendation_reason"])
    lines.append("")
    lines.append("## 9. 输出文件")
    lines.append("")
    for name in ctx["output_files"]:
        lines.append(f"- `output/{name}`")
    lines.append("")
    return "\n".join(lines) + "\n"
