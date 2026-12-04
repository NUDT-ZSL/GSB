"""把结构化报告渲染为可回看的确定性 Markdown（与 JSON 同次运行产出）。"""

from __future__ import annotations

import json
from typing import Any

from .rules import APPROVAL_LABELS, LEVEL_LABELS, STATE_LABELS


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_markdown(report: dict[str, Any]) -> str:
    lines: list[str] = []
    change = report["change"]
    summary = report["summary"]
    approval = report["approval"]

    lines.append(f"# 展厅调光变更风险排演报告 {change['change_id']}")
    lines.append("")
    lines.append(f"- 变更类型：`{change['change_type']}`；下发时刻（逻辑刻）：`t={change['issued_at_tick']}`")
    lines.append(f"- 固定种子：`{report['determinism']['seed']}`；内核：`luxeval {report['kernel']['version']}`（仅标准库、离线）")
    lines.append(f"- 审批结论：**{approval['decision_label']}**（`{approval['decision']}`）")
    lines.append("")
    lines.append("## 审批建议")
    lines.append("")
    lines.append(approval["rationale"])
    lines.append("")
    lines.append("判定规则轨迹（多指标，非单一定论）：")
    lines.append("")
    trace_rows = []
    for item in approval["rule_trace"]:
        evidence = item["evidence"]
        evidence_text = _short_evidence(evidence)
        trace_rows.append([item["rule_id"], "命中" if item["fired"] else "未命中",
                           item["severity"] if item["fired"] else "-", item["description"], evidence_text])
    lines.append(_table(["规则", "结果", "严重度", "说明", "证据"], trace_rows))
    lines.append("")
    lines.append("处置条件 / 动作：")
    for cond in approval["conditions"]:
        lines.append(f"- {cond}")
    lines.append("")

    lines.append("## 总体概览")
    lines.append("")
    sc = summary["terminal_state_counts"]
    rc = summary["risk_counts"]
    rb = summary["rollback"]
    lines.append(
        f"- 终端 {summary['terminal_total']} 台：直接影响 {summary['direct_terminal_count']}、"
        f"间接影响 {summary['indirect_terminal_count']}；"
        f"已确认 {sc.get('confirmed', 0)}、未确认 {sc.get('unconfirmed', 0)}、"
        f"状态过期 {sc.get('stale', 0)}、传播失败 {sc.get('propagation_failed', 0)}。")
    lines.append(
        f"- 展项 {summary['exhibit_total']} 个（受影响 {summary['affected_exhibit_count']}）："
        f"高风险 {rc.get('high', 0)}、中风险 {rc.get('medium', 0)}、低风险 {rc.get('low', 0)}；"
        f"高风险展项：{', '.join(summary['high_risk_exhibit_ids']) or '无'}。")
    lines.append(
        f"- 回滚 {rb['step_count']} 步，失败步骤 {len(rb['failed_step_ids'])}（{', '.join(rb['failed_step_ids']) or '无'}）；"
        f"基准比对可容忍差异 {rb['tolerable_diff_count']}、不可容忍 {rb['intolerable_diff_count']}；"
        f"首个差异展项 {rb['first_difference_exhibit']}，首个不可容忍展项 {rb['first_intolerable_exhibit']}。")
    lines.append("")

    lines.append("## 逐终端传播状态")
    lines.append("")
    rows = []
    for t in report["terminal_states"]:
        state_label = STATE_LABELS.get(t["state"], t["state"])
        rows.append([t["terminal_id"], t["zone"], t["role"], t["report_period_ticks"],
                     state_label, t["reason_code"], t["decision_tick"],
                     t.get("confirmation_tick") or "-"])
    lines.append(_table(["终端", "展区", "角色", "上报周期", "最终状态", "原因分类", "判定时刻", "确认时刻"], rows))
    lines.append("")

    lines.append("## 逐展项照度风险")
    lines.append("")
    rows = []
    for r in report["risk"]["exhibits"]:
        rows.append([r["exhibit_id"], r["zone"], r["design_lux"], r["sample_count"],
                     r["max_abs_rel_deviation"], r["breach_sample_count"],
                     r["breach_duration_ticks"], r["amplitude_points"], r["duration_points"],
                     r["risk_score"], f"{r['risk_level_label']}({r['risk_level']})"])
    lines.append(_table(["展项", "展区", "设计lux", "样本数", "最大|偏差|", "超阈样本",
                        "偏离窗tick", "幅度分", "时长分", "风险分", "等级"], rows))
    lines.append("")
    for r in report["risk"]["exhibits"]:
        lines.append(f"### {r['exhibit_id']} {r['name']} — {r['risk_level_label']}（{r['risk_score']}）")
        lines.append("")
        lines.append(r["basis_text"])
        if r["timing_notes"]:
            for note in r["timing_notes"]:
                lines.append(f"- 采样错位：{note}")
        attr_rows = []
        for a in r["attribution"]:
            attr_rows.append([a["terminal_id"], a["channel_id"], a["weight"],
                              a["intended_ratio"], a["effective_ratio"],
                              f"{a['attributed_rel_deviation']:+.6f}"])
        lines.append("")
        lines.append(_table(["归因终端", "通道", "权重", "目标比例", "实际比例", "归因相对偏差"], attr_rows))
        lines.append("")
        lines.append(f"模型稳态偏差合计 {r['model_steady_rel_deviation']:+.6f}；"
                     f"末次观测偏差 {r['observed_last_rel_deviation']:+.6f}；"
                     f"残差（噪声/采样）{r['attribution_residual']:+.6f}。")
        lines.append("")

    lines.append("## 历史同类变更统计")
    lines.append("")
    h = report["history"]
    p = h["pooled"]
    lines.append(
        f"筛选：{h['filter']['match_rule']}；命中记录 {h['matched_record_count']} 条 "
        f"（{', '.join(h['matched_record_ids'])}）。")
    lines.append(
        f"汇总：终端 {p['terminal_total']} 台，未确认率（含失败）{p['unconfirmed_rate']:.2%}，"
        f"失败率 {p['failed_rate']:.2%}；受影响展项 {p['affected_exhibit_total']} 个，"
        f"照度偏离率 {p['illuminance_deviation_rate']:.2%}。")
    lines.append("")
    zone_rows = [[z["zone"], z["record_count"], z["terminal_total"],
                  f"{z['unconfirmed_including_failed_rate']:.2%}", f"{z['failed_rate']:.2%}",
                  f"{z['illuminance_deviation_rate']:.2%}", ", ".join(z["matched_record_ids"])]
                 for z in h["per_zone"]]
    lines.append(_table(["展区", "记录数", "终端数", "未确认率", "失败率", "照度偏离率", "命中记录"], zone_rows))
    lines.append("")

    lines.append("## 重点监控终端清单")
    lines.append("")
    watch_rows = []
    for w in report["watch_list"]:
        watch_rows.append([w["rank"], w["terminal_id"], w["zone"], w["state"], w["reason_code"], w["watch_score"],
                           "；".join(w["reasons"])])
    lines.append(_table(["序", "终端", "展区", "状态", "原因", "监控分", "入选理由"], watch_rows))
    lines.append("")

    lines.append("## 回滚步骤序列")
    lines.append("")
    for step in report["rollback"]["steps"]:
        lines.append(
            f"### 步骤 {step['execution_order']} / step_no {step['step_no']} `{step['step_id']}` "
            f"@t={step['at_tick']}，依赖 {', '.join(step['depends_on']) or '无'} — {step['title']}")
        lines.append("")
        pr_rows = []
        for pr in step["propagation_results"]:
            pr_rows.append([pr["terminal_id"], pr["channel_id"] or "-", pr["before_version"],
                            pr["restore_version"], pr["after_version"], pr["propagation_result"],
                            pr["reason_code"], pr["decision_tick"], pr.get("confirmation_tick") or "-"])
        lines.append(_table(["终端", "通道", "回滚前版本", "恢复版本", "回滚后版本", "传播结果",
                             "原因", "判定时刻", "确认时刻"], pr_rows))
        lines.append("")
        check_rows = []
        for c in step["exhibit_illuminance_checks"]:
            check_rows.append([c["exhibit_id"], c["predicted_lux"], c["design_lux"],
                               f"{c['rel_deviation_vs_design']:+.4f}",
                               f"{c['rel_deviation_vs_baseline']:+.4f}", c["illuminance_status"]])
        lines.append(_table(["展项", "模拟照度", "设计照度", "对设计偏差", "对基准偏差", "核对状态"], check_rows))
        lines.append("")

    lines.append("## 回滚后照度与变更前基准比对")
    lines.append("")
    cmp_rows = []
    for c in report["baseline_comparison"]["exhibits"]:
        cmp_rows.append([c["exhibit_id"], c["baseline_lux"], c["post_rollback_lux"], c["diff_lux"],
                          f"{c['diff_ratio']:+.6f}", c["tolerance_status"],
                          c.get("root_terminal_id") or "-", c.get("root_channel_id") or "-"])
    lines.append(_table(["展项", "基准lux", "回滚后lux", "差值lux", "相对差", "容忍判定",
                          "定位终端", "定位通道"], cmp_rows))
    lines.append("")
    fd = report["baseline_comparison"]["first_difference"]
    fi = report["baseline_comparison"]["first_intolerable"]
    if fd:
        lines.append(f"- 首个差异展项：**{fd['exhibit_id']}**，diff_ratio={fd['diff_ratio']:+.4f}，"
                     f"判定 {fd['tolerance_status']}，根因终端 {fd.get('root_terminal_id')}；路径：")
        for path in fd.get("propagation_paths", []):
            lines.append(f"  - {path['path_text']}")
    if fi:
        lines.append(f"- 首个不可容忍差异展项：**{fi['exhibit_id']}**，diff_ratio={fi['diff_ratio']:+.4f}，"
                     f"根因终端 {fi.get('root_terminal_id')}；路径：")
        for path in fi.get("propagation_paths", []):
            lines.append(f"  - {path['path_text']}")
    lines.append("")

    lines.append("## 展项推理链回查（以展项为主键）")
    lines.append("")
    for eid, dossier in report["exhibit_dossiers"].items():
        lines.append(f"### {eid} {dossier['name']}")
        lines.append("")
        for item in dossier["reasoning_chain"]:
            lines.append(f"- {item}")
        lines.append("")

    lines.append("---")
    lines.append("本报告由 luxeval 离线内核依据固定种子输入确定性生成；重复执行同一输入逐字节一致。")
    lines.append("")
    return "\n".join(lines)


def _short_evidence(evidence: Any) -> str:
    if isinstance(evidence, list):
        if not evidence:
            return "—"
        parts = []
        for item in evidence[:6]:
            if isinstance(item, dict):
                parts.append(str(item.get("exhibit_id") or item.get("terminal_id")
                                  or item.get("rule_id") or item))
            else:
                parts.append(str(item))
        return ", ".join(parts)
    if isinstance(evidence, dict):
        parts = []
        for key, value in evidence.items():
            if isinstance(value, (dict, list)):
                value = json.dumps(value, ensure_ascii=False, sort_keys=True)
            parts.append(f"{key}={value}")
        return "; ".join(parts)
    return str(evidence)
