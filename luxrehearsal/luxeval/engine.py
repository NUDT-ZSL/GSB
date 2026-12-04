"""评估内核编排：装载校验后的 data → 确定性报告 dict。"""

from __future__ import annotations

import os
from typing import Any

from . import __version__, REPORT_SCHEMA
from .graph import analyze_impact
from .history import build_watch_list, compute_history_stats, evaluate_approval
from .jsonio import sha256_file
from .risk import evaluate_risk
from .rollback import simulate_rollback
from .states import evaluate_terminal_states, terminal_state_summary
from .validate import INPUT_FILES, topology_indexes


def run_evaluation(data: dict[str, Any], input_dir: str | None = None) -> dict[str, Any]:
    idx = topology_indexes(data)
    impact = analyze_impact(data)
    state_rows = evaluate_terminal_states(data, impact, idx)
    risk_rows = evaluate_risk(data, impact, state_rows, idx)
    history_stats = compute_history_stats(data, impact)
    rollback = simulate_rollback(data, impact)
    watch_list = build_watch_list(
        data, state_rows, risk_rows, history_stats,
        rollback.get("terminal_flags"), rollback["comparison"]["exhibits"],
    )
    approval = evaluate_approval(
        data, state_rows, risk_rows, history_stats, watch_list, rollback["summary"],
    )
    state_summary = terminal_state_summary(state_rows)
    risk_counts = {"high": 0, "medium": 0, "low": 0}
    for row in risk_rows:
        risk_counts[row["risk_level"]] = risk_counts.get(row["risk_level"], 0) + 1

    dossiers = _build_dossiers(data, impact, state_rows, risk_rows, rollback, approval, watch_list)

    input_hashes: list[dict[str, str]] = []
    if input_dir:
        for key, filename in INPUT_FILES.items():
            path = os.path.join(input_dir, filename)
            if os.path.exists(path):
                input_hashes.append({"file": filename, "sha256": sha256_file(path)})

    comparison = rollback["comparison"]
    report = {
        "report_schema": REPORT_SCHEMA,
        "kernel": {"name": "luxeval", "version": __version__, "stdlib_only": True, "offline": True},
        "determinism": {
            "seed": data["change"].get("seed"),
            "no_wall_clock": True,
            "canonical_json": "indent=2 ensure_ascii=False + trailing newline; lists explicitly ordered",
            "input_file_sha256": input_hashes,
        },
        "change": {
            "change_id": data["change"]["change_id"],
            "title": data["change"]["title"],
            "change_type": data["change"]["change_type"],
            "issued_at_tick": data["change"]["issued_at_tick"],
            "policy": data["change"]["policy"],
        },
        "summary": {
            "terminal_total": len(state_rows),
            "affected_terminal_count": len(impact["reached_terminal_ids"]),
            "direct_terminal_count": len([t for t in impact["terminal_impacts"] if t["impact_class"] == "direct"]),
            "indirect_terminal_count": len([t for t in impact["terminal_impacts"] if t["impact_class"] == "indirect"]),
            "exhibit_total": len(risk_rows),
            "affected_exhibit_count": len([e for e in impact["exhibit_impacts"] if e["affected"]]),
            "terminal_state_counts": state_summary["state_counts"],
            "terminal_reason_counts": state_summary["reason_counts"],
            "risk_counts": risk_counts,
            "high_risk_exhibit_ids": [r["exhibit_id"] for r in risk_rows if r["risk_level"] == "high"],
            "approval_decision": approval["decision"],
            "approval_label": approval["decision_label"],
            "watch_list_ids": [w["terminal_id"] for w in watch_list],
            "rollback": {
                "step_count": rollback["summary"]["step_count"],
                "failed_step_ids": rollback["summary"]["failed_step_ids"],
                "tolerable_diff_count": rollback["summary"]["tolerable_count"],
                "intolerable_diff_count": rollback["summary"]["intolerable_count"],
                "first_difference_exhibit": (comparison["first_difference"] or {}).get("exhibit_id"),
                "first_intolerable_exhibit": (comparison["first_intolerable"] or {}).get("exhibit_id"),
            },
        },
        "impact": impact,
        "terminal_states": state_rows,
        "risk": {"policy": data["change"]["policy"]["risk"], "exhibits": risk_rows},
        "history": history_stats,
        "approval": approval,
        "watch_list": watch_list,
        "rollback": rollback,
        "baseline_comparison": comparison,
        "exhibit_dossiers": dossiers,
    }
    return report


def _build_dossiers(data, impact, state_rows, risk_rows, rollback, approval, watch_list) -> dict[str, Any]:
    state_by_id = {r["terminal_id"]: r for r in state_rows}
    risk_by_id = {r["exhibit_id"]: r for r in risk_rows}
    impact_by_id = {e["exhibit_id"]: e for e in impact["exhibit_impacts"]}
    comp_by_id = {r["exhibit_id"]: r for r in rollback["comparison"]["exhibits"]}
    watch_by_terminal = {w["terminal_id"]: w for w in watch_list}
    step_checks_by_exhibit: dict[str, list[dict[str, Any]]] = {}
    for step in rollback["steps"]:
        for check in step["exhibit_illuminance_checks"]:
            step_checks_by_exhibit.setdefault(check["exhibit_id"], []).append({
                "execution_order": step["execution_order"],
                "step_id": step["step_id"],
                "at_tick": step["at_tick"],
                "predicted_lux": check["predicted_lux"],
                "rel_deviation_vs_design": check["rel_deviation_vs_design"],
                "illuminance_status": check["illuminance_status"],
            })

    dossiers: dict[str, Any] = {}
    for exhibit in data["exhibits"]["exhibits"]:
        eid = exhibit["exhibit_id"]
        risk = risk_by_id[eid]
        imp = impact_by_id[eid]
        comp = comp_by_id[eid]
        chain_terminals = []
        for binding in imp["affected_bindings"]:
            tid = binding["terminal_id"]
            row = state_by_id.get(tid, {})
            chain_terminals.append({
                "terminal_id": tid,
                "channel_id": binding["channel_id"],
                "weight": binding["weight"],
                "state": row.get("state"),
                "reason_code": row.get("reason_code"),
                "reason_text": row.get("reason_text"),
                "decision_tick": row.get("decision_tick"),
                "on_watch_list": tid in watch_by_terminal,
            })
        chain: list[str] = []
        chain.append(
            f"[{eid} {exhibit.get('name', eid)}] 设计照度 {exhibit['design_lux']} lux；"
            f"影响分类 {imp['impact_class']}，传播路径 {len(imp['propagation_paths'])} 条。")
        for path in imp["propagation_paths"]:
            chain.append(f"传播路径：{path['path_text']}")
        chain.append(f"风险判定：{risk['risk_level_label']}（得分 {risk['risk_score']}）。{risk['basis_text']}")
        for term in risk["attribution"]:
            if abs(term["attributed_rel_deviation"]) > 1e-9:
                chain.append(
                    f"归因：{term['terminal_id']}/{term['channel_id']} 权重 {term['weight']:.2f}，"
                    f"目标比例 {term['intended_ratio']}、实际比例 {term['effective_ratio']}，"
                    f"贡献相对设计偏差 {term['attributed_rel_deviation']:+.4f}。")
        for note in risk["timing_notes"]:
            chain.append(f"采样时刻：{note}")
        diff = comp
        chain.append(
            f"回滚后基准比对：post={diff['post_rollback_lux']} vs baseline={diff['baseline_lux']}，"
            f"diff_ratio={diff['diff_ratio']:+.4f} → {diff['tolerance_status']}")
        if diff.get("root_terminal_id"):
            chain.append(f"差异定位终端：{diff['root_terminal_id']}/{diff.get('root_channel_id')}")
        related_watch = [w["terminal_id"] for t in chain_terminals if t["on_watch_list"]
                         for w in [watch_by_terminal[t["terminal_id"]]]]
        if related_watch:
            chain.append(f"关联重点监控终端：{', '.join(dict.fromkeys(related_watch))}")
        if risk["risk_level"] == "high" or approval["decision"] == "block":
            chain.append(f"审批上下文：总体建议 {approval['decision_label']}（{approval['decision']}）。")

        dossiers[eid] = {
            "exhibit_id": eid,
            "name": exhibit.get("name", eid),
            "zone": exhibit["zone"],
            "design_lux": exhibit["design_lux"],
            "impact_class": imp["impact_class"],
            "propagation_paths": imp["propagation_paths"],
            "terminal_chain": chain_terminals,
            "risk": {
                "risk_level": risk["risk_level"],
                "risk_level_label": risk["risk_level_label"],
                "risk_score": risk["risk_score"],
                "basis_text": risk["basis_text"],
                "inputs": {
                    "max_abs_rel_deviation": risk["max_abs_rel_deviation"],
                    "max_deviation_tick": risk["max_deviation_tick"],
                    "breach_ratio_threshold": risk["breach_ratio_threshold"],
                    "breach_sample_count": risk["breach_sample_count"],
                    "breach_duration_ticks": risk["breach_duration_ticks"],
                    "amplitude_points": risk["amplitude_points"],
                    "duration_points": risk["duration_points"],
                    "sample_count": risk["sample_count"],
                    "measurement_window": risk["measurement_window"],
                },
                "attribution": risk["attribution"],
                "timing_notes": risk["timing_notes"],
                "root_cause_terminals": risk["root_cause_terminals"],
                "attribution_residual": risk["attribution_residual"],
            },
            "rollback_step_checks": step_checks_by_exhibit.get(eid, []),
            "baseline_diff": comp,
            "related_watch_terminals": sorted({t["terminal_id"] for t in chain_terminals if t["on_watch_list"]}),
            "reasoning_chain": chain,
        }
    return dossiers
