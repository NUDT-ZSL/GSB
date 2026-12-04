"""把候选、规则矩阵、裁决、偏好数据集、统计与清单按可追溯目录结构落盘，
并渲染中文质量裁决报告与人工复检清单（Markdown）。所有内容不含运行时间戳，
配合固定种子保证重跑产物字节稳定。
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Dict, List, Optional

from .config import ensure_dir
from .io_utils import write_csv, write_json, write_jsonl, sha256_file


def _bbox_str(box: List[int]) -> str:
    return f"[{box[0]},{box[1]},{box[2]},{box[3]}]"


def write_all_outputs(
    cfg: Dict[str, Any],
    out_dir: Path,
    candidates: List[Dict[str, Any]],
    diagnostics: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
    rule_result: Dict[str, Any],
    adjudications: List[Dict[str, Any]],
    pairing_result: Dict[str, Any],
    stats: Dict[str, Any],
    evaluation: Dict[str, Any],
    checklist: List[Dict[str, Any]],
    overlap_watch: Optional[List[Dict[str, Any]]] = None,
    consistency: Optional[Dict[str, Any]] = None,
) -> Dict[str, str]:
    out = ensure_dir(out_dir)
    paths: Dict[str, str] = {}

    p = ensure_dir(out / "candidates")
    paths["candidates_json"] = str(write_json(p / "candidates.json", {"seed": cfg["seed"], "candidates": candidates}))
    paths["candidates_jsonl"] = str(write_jsonl(p / "candidates.jsonl", candidates))
    paths["detection_diagnostics"] = str(write_json(p / "detection_diagnostics.json", {"images": diagnostics}))
    cand_rows = []
    adj_by_id = {a["candidate_id"]: a for a in adjudications}
    for c in candidates:
        adj = adj_by_id[c["candidate_id"]]
        cand_rows.append({
            "candidate_id": c["candidate_id"],
            "image_id": c["image_id"],
            "group_id": c.get("group_id"),
            "category": c["category"],
            "bbox_xyxy": _bbox_str(c["bbox_xyxy"]),
            "confidence": c["confidence"],
            "source_profile": c["source_profile"],
            "decision": adj["decision"],
            "primary_reason_code": adj["primary_reason_code"] or "",
        })
    paths["candidates_csv"] = str(write_csv(
        p / "candidates.csv", cand_rows,
        ["candidate_id", "image_id", "group_id", "category", "bbox_xyxy", "confidence",
         "source_profile", "decision", "primary_reason_code"],
    ))

    p = ensure_dir(out / "groups")
    paths["candidate_groups"] = str(write_json(p / "candidate_groups.json", {"seed": cfg["seed"], "groups": groups}))

    p = ensure_dir(out / "rules")
    paths["rule_matrix"] = str(write_json(p / "rule_matrix.json", {
        "seed": cfg["seed"],
        "rule_ids": [r["rule_id"] for r in cfg["rules"]],
        "matrix": rule_result["matrix"],
        "rule_summary": rule_result["rule_summary"],
    }))
    paths["rule_checks"] = str(write_json(p / "rule_checks.json", {
        "seed": cfg["seed"], "checks_by_candidate": rule_result["checks_by_candidate"],
    }))

    p = ensure_dir(out / "adjudication")
    paths["adjudications"] = str(write_json(p / "adjudications.json", {
        "seed": cfg["seed"], "adjudications": adjudications,
    }))

    p = ensure_dir(out / "dataset")
    paths["preference_pairs_json"] = str(write_json(p / "preference_pairs.json", {
        "seed": cfg["seed"], "pair_count": len(pairing_result["pairs"]), "pairs": pairing_result["pairs"],
    }))
    paths["preference_pairs_jsonl"] = str(write_jsonl(p / "preference_pairs.jsonl", pairing_result["pairs"]))
    pair_rows = []
    for pair in pairing_result["pairs"]:
        pair_rows.append({
            "pair_id": pair["pair_id"],
            "image_id": pair["image_id"],
            "group_id": pair["group_id"],
            "pair_type": pair["pair_type"],
            "chosen_candidate_id": pair["chosen_candidate_id"],
            "chosen_category": pair["chosen"]["category"],
            "chosen_bbox": _bbox_str(pair["chosen"]["bbox_xyxy"]),
            "chosen_confidence": pair["chosen"]["confidence"],
            "chosen_score": pair["chosen"]["evidence_score"],
            "loser_candidate_id": pair["loser_candidate_id"],
            "loser_category": pair["loser"]["category"],
            "loser_bbox": _bbox_str(pair["loser"]["bbox_xyxy"]),
            "loser_confidence": pair["loser"]["confidence"],
            "loser_score": pair["loser"]["evidence_score"],
            "score_margin": pair["basis"]["score_margin"],
            "pair_box_iou": pair["basis"]["pair_box_iou"],
            "category_divergence": pair["basis"]["category_divergence"],
            "rationale": pair["basis"]["rationale"],
        })
    paths["preference_pairs_csv"] = str(write_csv(
        p / "preference_pairs.csv", pair_rows,
        ["pair_id", "image_id", "group_id", "pair_type", "chosen_candidate_id", "chosen_category",
         "chosen_bbox", "chosen_confidence", "chosen_score", "loser_candidate_id", "loser_category",
         "loser_bbox", "loser_confidence", "loser_score", "score_margin", "pair_box_iou",
         "category_divergence", "rationale"],
    ))
    paths["group_rankings"] = str(write_json(p / "group_rankings.json", {"rankings": pairing_result["rankings"]}))
    paths["unpaired_groups"] = str(write_json(p / "unpaired_groups.json", {"unpaired_groups": pairing_result["unpaired_groups"]}))
    paths["unpaired_groups_jsonl"] = str(write_jsonl(p / "unpaired_groups.jsonl", pairing_result["unpaired_groups"]))
    decision_rows = []
    for adj in adjudications:
        decision_rows.append({
            "candidate_id": adj["candidate_id"],
            "image_id": adj["image_id"],
            "group_id": adj["group_id"],
            "category": adj["category"],
            "bbox_xyxy": adj["bbox_xyxy"],
            "confidence": adj["confidence"],
            "decision": adj["decision"],
            "primary_reason_code": adj["primary_reason_code"],
            "rejection_reason_codes": [r["reason_code"] for r in adj["rejection_reasons"]],
            "violated_rule_ids": adj["violated_rule_ids"],
        })
    paths["decision_records_jsonl"] = str(write_jsonl(p / "decision_records.jsonl", decision_rows))
    paths["decision_records_csv"] = str(write_csv(
        p / "candidate_decisions.csv",
        [{**row, "bbox_xyxy": _bbox_str(row["bbox_xyxy"]),
          "rejection_reason_codes": "|".join(row["rejection_reason_codes"]),
          "violated_rule_ids": "|".join(row["violated_rule_ids"])} for row in decision_rows],
        ["candidate_id", "image_id", "group_id", "category", "bbox_xyxy", "confidence",
         "decision", "primary_reason_code", "rejection_reason_codes", "violated_rule_ids"],
    ))

    p = ensure_dir(out / "reports")
    paths["quality_stats"] = str(write_json(p / "quality_stats.json", stats))
    paths["gt_evaluation"] = str(write_json(p / "gt_evaluation.json", evaluation))
    paths["review_checklist_json"] = str(write_json(p / "review_checklist.json", {"checklist": checklist}))
    if overlap_watch is not None:
        paths["overlap_watch_json"] = str(write_json(
            p / "overlap_watch_list.json", {"overlap_watch_groups": overlap_watch}))
    checklist_md = render_review_checklist_md(cfg, checklist)
    checklist_md_path = p / "review_checklist.md"
    checklist_md_path.write_text(checklist_md, encoding="utf-8")
    paths["review_checklist_md"] = str(checklist_md_path)
    gt_md = render_gt_evaluation_md(cfg, evaluation)
    gt_md_path = p / "gt_evaluation.md"
    gt_md_path.write_text(gt_md, encoding="utf-8")
    paths["gt_evaluation_md"] = str(gt_md_path)
    report_md = render_quality_report_md(cfg, stats, evaluation, pairing_result, checklist, consistency)
    report_md_path = p / "quality_adjudication_report.md"
    report_md_path.write_text(report_md, encoding="utf-8")
    paths["quality_report_md"] = str(report_md_path)

    manifest = {
        "project": cfg["project"],
        "schema_version": cfg.get("schema_version", "1.0"),
        "seed": int(cfg["seed"]),
        "config_sha256": hashlib.sha256(Path(cfg["_config_path"]).read_bytes()).hexdigest(),
        "artifact_count": len(paths),
        "artifacts": {key: {"path": str(Path(value).relative_to(out.parent if out.name == "outputs" else out)),
                            "sha256": sha256_file(value)} for key, value in paths.items()},
    }
    paths["manifest"] = str(write_json(out / "manifest.json", manifest))
    return paths


# ---------------------------------------------------------------------------
# Markdown 渲染
# ---------------------------------------------------------------------------

def _md_table(headers: List[str], rows: List[List[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_quality_report_md(cfg, stats, evaluation, pairing_result, checklist, consistency=None) -> str:
    t = stats["totals"]
    lines: List[str] = []
    lines.append("# 珠宝镶嵌件缺陷候选复检质量裁决报告")
    lines.append("")
    lines.append(f"- 项目：`{cfg['project']}`")
    lines.append(f"- 固定种子：`{cfg['seed']}`（所有合成与候选编号均由种子确定性派生）")
    lines.append(f"- 样本图像：{t['images']} 张；内嵌真值缺陷：{t['ground_truth_defects']} 个")
    lines.append(f"- 候选总数：{t['candidates']}；候选组：{t['candidate_groups']}")
    lines.append(f"- 裁决结果：接受 {t['accepted_candidates']} / 拒绝 {t['rejected_candidates']}")
    lines.append(f"- 偏好配对：{t['preference_pairs']} 对；不可配对组：{t['unpaired_groups']} 个")
    lines.append(f"- 人工复检清单：{t['manual_review_groups']} 组")
    lines.append("")
    lines.append("## 1. 各类别候选接受率")
    lines.append("")
    rows = []
    for cat, info in stats["acceptance_rate_by_candidate_category"].items():
        rate = info["acceptance_rate"]
        rows.append([f"{info['category_zh']} (`{cat}`)", info["candidates"], info["accepted"], info["rejected"],
                     f"{rate*100:.1f}%" if rate is not None else "—"])
    lines.append(_md_table(["缺陷类别", "候选数", "接受", "拒绝", "接受率"], rows))
    lines.append("")
    lines.append("## 2. 拒绝理由分布")
    lines.append("")
    rows = []
    for code, info in stats["rejection_reason_distribution"].items():
        rows.append([f"`{code}`", info["reason_zh"], info["rule_id"], info["occurrence_count"], info["primary_count"]])
    lines.append(_md_table(["理由编号", "含义", "触发规则", "违规证据出现次数", "主理由次数"], rows))
    lines.append("")
    lines.append("> 同一候选可触发多条规则，因此“违规证据出现次数”之和可能大于拒绝候选数；"
                 "“主理由次数”按配置规则顺序取第一条违反规则统计。")
    lines.append("")
    lines.append("## 3. 逐规则通过情况")
    lines.append("")
    rows = []
    for rule in stats["rule_pass_summary"]:
        rows.append([rule["rule_id"], rule["title"], rule["candidates_passed"], rule["candidates_violated"],
                     f"{rule['pass_rate']*100:.1f}%" if rule["pass_rate"] is not None else "—"])
    lines.append(_md_table(["规则编号", "规则内容", "通过候选", "违反候选", "通过率"], rows))
    lines.append("")
    lines.append("## 4. 组内一致性")
    lines.append("")
    gc = stats["group_consistency"]
    lines.append(f"- 多成员组：{gc['multi_member_groups']}；单成员组：{gc['single_member_groups']}")
    lines.append(f"- 存在类别矛盾的组：{gc['category_contradiction_groups']}；类别一致组：{gc['category_consistent_groups']}")
    lines.append(f"- 触发重叠上限违规的组：{gc['overlap_limit_violation_groups']}；高重叠观察组（IoU≥{cfg['grouping']['review_pair_iou']}）：{gc['high_overlap_watch_groups']}")
    acd = gc["accepted_count_distribution"]
    lines.append(f"- 组内接受候选数分布：0 个接受={acd['0_accepted']} 组，1 个接受={acd['1_accepted']} 组，≥2 个接受={acd['2_or_more_accepted']} 组")
    lines.append(f"- 配对类型分布：{gc['pair_type_counts']}")
    lines.append(f"- 不可配对原因分布：{gc['unpaired_reason_counts']}")
    lines.append("")
    lines.append("## 5. 内嵌真值核对（验收口径）")
    lines.append("")
    ge = stats["ground_truth_evaluation"]
    prec = ge["accepted_precision_against_gt"]
    reason_rate = ge["rejection_reason_consistency_rate"]
    lines.append(f"- 接受候选中与同类别真值框 IoU≥{cfg['evaluation']['gt_iou_match']} 的比例："
                 f"{prec*100:.2f}%" if prec is not None else "- 接受精确率：无接受候选")
    lines.append(f"- 拒绝理由与真值/规则事实一致率：{reason_rate*100:.2f}%" if reason_rate is not None else "- 理由一致率：无拒绝候选")
    lines.append(f"- 内嵌真值 PNG tEXt 完整性：{'通过' if evaluation['checks']['embedded_truth_in_png_ok'] else '失败'}")
    lines.append("")
    rows = []
    for cat, cov in evaluation["gt_coverage_by_true_category"].items():
        rate = cov["coverage_rate"]
        rows.append([cov["category_zh"], cov["gt_defects"], cov["covered_defects"],
                     f"{rate*100:.1f}%" if rate is not None else "—",
                     ", ".join(cov["uncovered_defect_ids"]) or "—"])
    lines.append(_md_table(["真值类别", "真值缺陷数", "被接受候选覆盖", "覆盖率", "未覆盖真值"], rows))
    lines.append("")
    lines.append("## 6. 人工复检清单摘要")
    lines.append("")
    mandatory_contradiction = sum(1 for item in checklist if "category_contradiction" in item["review_triggers"])
    mandatory_overlap = sum(1 for item in checklist if "overlap_limit_violation" in item["review_triggers"])
    lines.append(f"强制复检清单见 `reports/review_checklist.md` 与 `reports/review_checklist.json`，共 {len(checklist)} 组"
                 f"（类别矛盾 {mandatory_contradiction} 组、重叠上限违规 {mandatory_overlap} 组，可重叠）；"
                 f"另有 {gc['high_overlap_watch_groups']} 组达到高重叠观察阈值（IoU≥{cfg['grouping']['review_pair_iou']}），"
                 f"见 `reports/overlap_watch_list.json`。")
    lines.append("")
    rows = []
    for item in checklist[:20]:
        rows.append([item["checklist_id"], item["image_id"], item["group_id"],
                     ", ".join(item["review_triggers"]), item["member_count"],
                     "/".join(item["group_category_set"]), f"{item['group_max_pair_iou']:.2f}"])
    if rows:
        lines.append(_md_table(["清单编号", "图像", "候选组", "触发原因", "成员数", "类别集合", "最大 IoU"], rows))
    if len(checklist) > 20:
        lines.append("")
        lines.append(f"（仅展示前 20 组，其余 {len(checklist) - 20} 组见清单文件）")
    lines.append("")
    lines.append("## 7. 固定种子重跑一致性")
    lines.append("")
    if consistency is None:
        lines.append("- 一致性核对由 `python -m jewelry_review repro` 或 `run` 流程自动执行，结果见 `consistency/consistency_report.md`。")
    else:
        lines.append(f"- 两次独立全流程重跑一致性结论：**{'完全一致' if consistency['identical'] else '存在差异'}**")
        for dim in consistency["dimensions"]:
            status = "一致" if dim["match"] else "不一致"
            lines.append(f"  - {dim['dimension']}：{status}（A={dim['count_a']}，B={dim['count_b']}）")
        if consistency.get("difference_sources"):
            lines.append("- 差异来源：")
            for source in consistency["difference_sources"]:
                lines.append(f"  - {source}")
    lines.append("")
    lines.append("## 8. 产物目录与追溯")
    lines.append("")
    lines.append("- `data/images/GEM-*.png`：合成图像，PNG `tEXt` 块 `defect_truth` 内嵌真值。")
    lines.append("- `data/ground_truth/GEM-*.json`：真值（类别、xyxy 框、严重程度、退化标记）。")
    lines.append("- `data/reference/GEM-*.json`：预标注参考框目录（`ref_box_id` 供 R-CAT 证据回溯）。")
    lines.append("- `outputs/candidates/`：候选池（JSON/JSONL/CSV）与检测诊断。")
    lines.append("- `outputs/groups/candidate_groups.json`：候选组、成员、pair IoU 与类别矛盾标记。")
    lines.append("- `outputs/rules/rule_matrix.json`、`rule_checks.json`：逐候选逐规则通过矩阵与证据。")
    lines.append("- `outputs/adjudication/adjudications.json`：接受/拒绝、理由编号与证据。")
    lines.append("- `outputs/dataset/`：偏好对（JSON/JSONL/CSV）、组内排名与不可配对标记。")
    lines.append("- `outputs/reports/`：本报告、统计、GT 核对、人工复检清单。")
    lines.append("- `outputs/consistency/`：固定种子双跑一致性核对报告与两次运行工作区。")
    lines.append("")
    return "\n".join(lines) + "\n"


def render_review_checklist_md(cfg, checklist: List[Dict[str, Any]]) -> str:
    lines = ["# 人工复检清单", ""]
    lines.append(f"共 {len(checklist)} 个候选组需要人工复检（强制触发：组内类别矛盾，或候选触发 R-IOU-01 框位重叠上限违规）。")
    lines.append("高重叠但未触硬上限的观察组见 `reports/overlap_watch_list.json`。")
    lines.append("")
    for item in checklist:
        lines.append(f"## {item['checklist_id']} · {item['image_id']} · {item['group_id']}")
        lines.append("")
        lines.append(f"- 场景：`{item['scenario']}`")
        lines.append(f"- 触发原因：`{', '.join(item['review_triggers'])}`")
        lines.append(f"- 组内类别集合：`{', '.join(item['group_category_set'])}`；最大成对 IoU：`{item['group_max_pair_iou']:.3f}`")
        lines.append(f"- 回溯图像：`{item['traceability']['image_file']}`")
        lines.append(f"- 真值文件：`{item['traceability']['ground_truth_file']}`；参考文件：`{item['traceability']['reference_file']}`")
        lines.append(f"- 建议动作：{item['suggested_action']}")
        lines.append("")
        rows = []
        for m in item["members"]:
            rows.append([m["candidate_id"], m["category_zh"], _bbox_str(m["bbox_xyxy"]), f"{m['confidence']:.3f}",
                         m["source_profile"], "接受" if m["decision"] == "accept" else "拒绝",
                         m["primary_reason_code"] or "—", ", ".join(m["violated_rule_ids"]) or "—"])
        lines.append(_md_table(["候选标识", "类别", "框位 xyxy", "置信度", "来源剖面", "裁决", "主理由编号", "违反规则"], rows))
        lines.append("")
        if item["reference_boxes"]:
            ref_rows = [[r["ref_box_id"], cfg["category_catalog"][r["category"]]["zh"], _bbox_str(r["bbox_xyxy"])] for r in item["reference_boxes"]]
            lines.append("预标注参考框：")
            lines.append("")
            lines.append(_md_table(["参考框标识", "类别", "框位 xyxy"], ref_rows))
            lines.append("")
        lines.append("- [ ] 质检员确认真实类别与框位")
        lines.append("- [ ] 记录最终采信候选与处理结论")
        lines.append("")
    return "\n".join(lines)


def render_gt_evaluation_md(cfg, evaluation: Dict[str, Any]) -> str:
    lines = ["# 内嵌真值核对报告", ""]
    lines.append(f"- 种子：`{evaluation['seed']}`；匹配 IoU 阈值：`{evaluation['match_config']['gt_iou_match']}`")
    t = evaluation["totals"]
    lines.append(f"- 图像 {t['images']} 张，真值缺陷 {t['gt_defects']} 个，候选 {t['candidates']} 条")
    lines.append(f"- 接受 {t['accepted']}，其中匹配同类别真值 {t['accepted_matching_gt']}；"
                 f"接受精确率 {evaluation['accepted_precision_against_gt']}")
    lines.append(f"- 拒绝 {t['rejected']}，理由与事实一致 {t['rejection_reason_consistent']}；"
                 f"理由一致率 {evaluation['rejection_reason_consistency_rate']}")
    lines.append("")
    lines.append("## 核对结论")
    lines.append("")
    for key, ok in evaluation["checks"].items():
        lines.append(f"- {'✅ 通过' if ok else '❌ 未通过'}：`{key}`")
    lines.append("")
    lines.append("## 逐候选核对明细（节选前 60 条）")
    lines.append("")
    rows = []
    for row in evaluation["per_candidate_checks"][:60]:
        gt = row["gt_match"]
        gt_text = f"{gt['defect_id']}({gt['category']},IoU={gt['iou']})" if gt else "—"
        consist = "—" if row["reason_consistent"] is None else ("一致" if row["reason_consistent"] else "不一致")
        rows.append([row["candidate_id"], row["candidate_category"], row["decision"],
                     row["primary_reason_code"] or "—", gt_text, consist, row["consistency_note"][:48]])
    lines.append(_md_table(["候选", "候选类别", "裁决", "主理由", "同类别真值匹配", "理由核对", "说明"], rows))
    lines.append("")
    return "\n".join(lines)
