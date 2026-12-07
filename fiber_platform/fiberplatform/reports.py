"""把管线结果导出为 JSON / CSV / Markdown 报告到输出目录。"""

from __future__ import annotations

import csv
import json
import os
from typing import Any, Dict, List, Sequence


def write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_csv(path: str, rows: Sequence[dict], fieldnames: Sequence[str]) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames),
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _flatten_item(item: dict) -> dict:
    return {
        "batch_no": item.get("batch_no") if "batch_no" in item else None,
        "material_id": item["material_id"],
        "material_name": item.get("material_name"),
        "node_id": item["node_id"],
        "node_name_zh": item.get("node_name_zh"),
        "is_exploration": item["is_exploration"],
        "slot_kind": item["slot_kind"],
        "environment": item["environment"],
        "amount": item["amount"],
        "initial_score": item.get("initial_score"),
        "ucb_value": item.get("ucb_value"),
        "gap_at_pick": item.get("gap_at_pick"),
        "priority": item.get("priority"),
        "seq": item.get("seq"),
        "pick_order": item.get("pick_order"),
    }


def export_all(artifacts: Dict[str, Any], output_dir: str) -> Dict[str, str]:
    os.makedirs(output_dir, exist_ok=True)
    paths: Dict[str, str] = {}

    def p(name: str) -> str:
        path = os.path.join(output_dir, name)
        paths[name] = path
        return path

    # 1) 抽取报告
    write_json(p("extraction_report.json"), artifacts["extraction_report"])
    write_csv(p("extraction_report.csv"),
              artifacts["extraction_report"]["materials"],
              ["material_id", "material_name", "normalized", "pending_annotation",
               "path_ids", "leaf_node_id", "top_node_id", "family_id",
               "grade_codes", "hit_terms", "form_modifiers", "unmatched_terms",
               "truth_node_match", "truth_family_match"])

    # 2) 初检分报告
    write_json(p("score_report.json"), artifacts["score_report"])
    score_rows = []
    for s in artifacts["score_report"]["scores"]:
        row = {k: s.get(k) for k in (
            "material_id", "query_id", "weighted_distance", "similarity",
            "similarity_component", "family_id", "prior_node",
            "family_sample_count", "prior_scope", "prior_value",
            "prior_component", "initial_score")}
        score_rows.append(row)
    write_csv(p("scores.csv"), score_rows, list(score_rows[0].keys()) if score_rows else [])

    matrix = artifacts.get("query_similarity_matrix", [])
    if matrix:
        write_csv(p("query_similarity_matrix.csv"), matrix, list(matrix[0].keys()))

    # 3) 批次清单
    write_json(p("batch_lists.json"), artifacts["batch_lists"])
    item_rows: List[dict] = []
    for scenario in artifacts["scenarios"]:
        for batch in scenario["batches"]:
            for item in batch["items"]:
                flat = _flatten_item(item)
                flat["batch_no"] = batch["batch_no"]
                flat["scenario_id"] = scenario["scenario_id"]
                flat["batch_status"] = batch["status"]
                item_rows.append(flat)
    write_csv(p("ledger_entries.csv"), item_rows,
              ["scenario_id", "batch_no", "seq", "pick_order", "material_id",
               "material_name", "node_id", "node_name_zh", "is_exploration",
               "slot_kind", "environment", "amount", "initial_score",
               "ucb_value", "gap_at_pick", "priority", "batch_status"])

    # 4) 预算账目
    write_json(p("budget_ledger.json"), artifacts["budget_ledger"])
    ledger_rows = []
    for scenario in artifacts["scenarios"]:
        for batch in scenario["batches"]:
            ledger_rows.append({
                "scenario_id": scenario["scenario_id"],
                "batch_no": batch["batch_no"],
                "batch_seq": batch["batch_seq"],
                "status": batch["status"],
                "reject_code": batch.get("reject_code"),
                "budget_total": batch.get("budget_total"),
                "display_slots": batch.get("display_slots"),
                "budget_consumed": batch.get("budget_consumed"),
                "budget_remaining": batch.get("budget_remaining"),
                "exploration_count": batch.get("exploration_count"),
                "exploitation_count": batch.get("exploitation_count"),
                "item_count": batch.get("item_count"),
                "exception_count": batch.get("exception_count"),
            })
    write_csv(p("budget_ledger.csv"), ledger_rows, list(ledger_rows[0].keys()))

    # 5) 覆盖曲线
    write_json(p("coverage_curve.json"), artifacts["coverage_curve"])
    coverage_rows: List[dict] = []
    for series in artifacts["coverage_curve"]["series"]:
        for point in series["points"]:
            coverage_rows.append({
                "scenario_id": series["scenario_id"],
                "node_id": series["node_id"],
                "node_name_zh": series["node_name_zh"],
                "node_level": series["node_level"],
                **point,
            })
    write_csv(p("coverage_curve.csv"), coverage_rows,
              ["scenario_id", "node_id", "node_name_zh", "node_level", "batch_no",
               "batch_seq", "candidate_count", "exposed_distinct",
               "batch_exposure_count", "coverage_rate", "uncovered_streak"])

    # 6) 异常清单
    write_json(p("exceptions.json"), artifacts["exceptions"])
    write_csv(p("exceptions.csv"), artifacts["exceptions"]["records"],
              ["batch_no", "scenario_id", "seq", "material_id",
               "business_code", "message", "unmatched_terms"])

    # 7) 归因清单
    write_json(p("attribution.json"), artifacts["attribution"])
    attr_rows = artifacts["attribution"]["latest"]
    write_csv(p("attribution_latest.csv"), attr_rows,
              ["scenario_id", "batch_no", "node_id", "node_name_zh",
               "uncovered_streak", "candidate_count", "node_max_score",
               "node_mean_score", "entry_gate", "score_band", "cause_code",
               "action", "suggestion"])

    # 8) 基线对照
    write_json(p("baseline_comparison.json"), artifacts["baseline_comparison"])

    # 9) 对账
    write_json(p("reconciliation.json"), artifacts["reconciliation"])

    # 10) Markdown 运行摘要
    with open(p("run_summary.md"), "w", encoding="utf-8") as handle:
        handle.write(render_summary(artifacts))

    return paths


def render_summary(a: Dict[str, Any]) -> str:
    lines: List[str] = []
    lines.append("# 纤维检索平台离线投放运行摘要")
    lines.append("")
    lines.append(f"- 随机种子：`{a['seed']}`；台账版本：`{a.get('ledger_version')}`")
    lines.append(f"- 材料数：{a['extraction_report']['summary']['total_materials']}；"
                 f"抽取完全命中真值：{a['extraction_report']['summary']['truth_exact']}")
    lines.append(f"- 场景数：{len(a['scenarios'])}；批次总数：{a['budget_ledger']['summary']['batch_total']}；"
                 f"接受：{a['budget_ledger']['summary']['batch_accepted']}；"
                 f"拒绝：{a['budget_ledger']['summary']['batch_rejected']}")
    lines.append(f"- 异常记录：{a['exceptions']['summary']['total']} 条；"
                 f"业务码分布：{a['exceptions']['summary']['by_code']}")
    lines.append("")
    lines.append("## 预算账目对账")
    lines.append("")
    lines.append("| 批次 | 状态 | 预算 | 消耗 | 剩余 | 探索位 | 竞争位 | 条目数 | 对账 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    recon_by_batch = {r["batch_no"]: r for r in a["reconciliation"]["checks"]}
    for scenario in a["scenarios"]:
        for b in scenario["batches"]:
            rec = recon_by_batch.get(b["batch_no"], {})
            ok = "✓" if rec.get("consumed_matches_entries") and rec.get("count_matches") else "✗"
            lines.append(
                f"| {b['batch_no']} | {b['status']} | {b.get('budget_total')} | "
                f"{b.get('budget_consumed')} | {b.get('budget_remaining')} | "
                f"{b.get('exploration_count')} | {b.get('exploitation_count')} | "
                f"{b.get('item_count')} | {ok} |")
    lines.append("")
    lines.append("## 层级覆盖（各场景末端）")
    lines.append("")
    for series in a["coverage_curve"]["series"]:
        if series["node_level"] != 2:
            continue
        final = series["points"][-1] if series["points"] else None
        if not final:
            continue
        lines.append(
            f"- `{series['scenario_id']}` {series['node_name_zh']} (`{series['node_id']}`): "
            f"覆盖 {final['exposed_distinct']}/{final['candidate_count']} "
            f"（覆盖率 {final['coverage_rate']:.2f}），连续未覆盖 {final['uncovered_streak']} 批")
    lines.append("")
    lines.append("## 未覆盖层级归因（末端清单）")
    lines.append("")
    latest = a["attribution"]["latest"]
    if not latest:
        lines.append("所有达到阈值的层级均已覆盖，无需归因。")
    for row in latest:
        lines.append(
            f"- [{row['scenario_id']}] {row['node_name_zh']} (`{row['node_id']}`) "
            f"连续 {row['uncovered_streak']} 批未覆盖，最高初检分 {row['node_max_score']} "
            f"-> `{row['cause_code']}`；建议动作 `{row['action']}`")
        lines.append(f"  - {row['suggestion']}")
    lines.append("")
    bc = a.get("baseline_comparison", {})
    if bc:
        lines.append("## 对照：纯初检分基线 vs UCB+覆盖缺口")
        lines.append("")
        for cmp_row in bc.get("node_coverage_final", []):
            lines.append(
                f"- {cmp_row['node_id']}: 基线覆盖 {cmp_row['baseline_covered']} 个材料 / "
                f"新策略覆盖 {cmp_row['ucb_gap_covered']} 个材料")
        lines.append("")
    return "\n".join(lines)
