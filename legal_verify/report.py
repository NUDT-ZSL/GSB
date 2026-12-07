"""Write JSON artifacts and the human-readable Markdown review report."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_artifacts(out_dir: Path, result: dict[str, Any], truth_report: dict[str, Any]) -> dict[str, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {
        "timeline": out_dir / "version_timeline.json",
        "unconnectable": out_dir / "unconnectable_relations.json",
        "chain_hops": out_dir / "chain_hops.json",
        "verdicts": out_dir / "citation_verdicts.json",
        "suggestions": out_dir / "revision_suggestions.json",
        "gaps": out_dir / "gap_diagnostics.json",
        "truth": out_dir / "truth_report.json",
        "full": out_dir / "verification_result.json",
        "summary_md": out_dir / "verification_summary.md",
    }
    write_json(paths["timeline"], {"schema": result["schema"], "timeline": result["timeline"]})
    write_json(paths["unconnectable"], {
        "schema": "legal-verify/unconnectable-relations/v1",
        "count": len(result["unconnectable_relations"]),
        "records": result["unconnectable_relations"],
    })
    write_json(paths["chain_hops"], {
        "schema": "legal-verify/chain-hops/v1",
        "chains": result["chain_hops"],
    })
    write_json(paths["verdicts"], {
        "schema": "legal-verify/citation-verdicts/v1",
        "citations": result["citation_verdicts"],
    })
    write_json(paths["suggestions"], {
        "schema": "legal-verify/revision-suggestions/v1",
        "count": len(result["revision_suggestions"]),
        "suggestions": result["revision_suggestions"],
    })
    write_json(paths["gaps"], {"schema": "legal-verify/gap-diagnostics/v1", **result["gap_diagnostics"]})
    write_json(paths["truth"], truth_report)
    write_json(paths["full"], result)
    paths["summary_md"].write_text(render_markdown(result, truth_report), encoding="utf-8")
    return paths


def _md_table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        cells = []
        for cell in row:
            text = "" if cell is None else str(cell)
            text = text.replace("|", "\\|").replace("\n", " ")
            if len(text) > 120:
                text = text[:117] + "…"
            cells.append(text)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def format_interval(start: Any, end: Any) -> str:
    return f"{start or '?'} ~ {end or '∞（开放）'}"


def format_suggestion_interval(suggestion: dict[str, Any]) -> str:
    if suggestion.get("target_version"):
        return format_interval(suggestion.get("interval_start"), suggestion.get("interval_end"))
    return "无选定版本（缺口/链路处置建议，版本依据见命中依据）"


def render_markdown(result: dict[str, Any], truth_report: dict[str, Any]) -> str:
    counts = result["summary_counts"]
    gap = result["gap_diagnostics"]
    lines: list[str] = []
    lines.append("# 法律文献检索核验报告（本机离线）")
    lines.append("")
    lines.append(f"生成时间（UTC）：{result['generated_at']}　样本目录：`{result['samples_dir']}`")
    lines.append("")
    lines.append("## 一、总览")
    lines.append("")
    lines.append(
        f"- 引证总数 {counts['citations_total']}：成功裁定 {counts['ruled']}，缺口未裁定 {counts['gaps']}。"
    )
    lines.append(
        f"- 版本一致性：一致 {counts['consistency_一致']} 条，错版 {counts['consistency_错版']} 条。"
    )
    lines.append(
        f"- 精确字符覆盖：支持 {counts['support_支持']}，部分支持 {counts['support_部分支持']}，"
        f"不支持 {counts['support_不支持']}（含越界/空正文/缺口）。"
    )
    lines.append(
        f"- 链跳异常 {counts['anomaly_hops']} 跳；时间不可衔接引用关系 {counts['unconnectable_relations']} 条；"
        f"修订/处置建议 {counts['suggestions']} 条。"
    )
    truth_flag = "全部通过" if truth_report.get("all_passed") else "存在不一致"
    lines.append(
        f"- 内嵌真值核对：{truth_report['citations_passed']}/{truth_report['citations_total']} 条引证逐字段通过"
        f"（{truth_flag}）。"
    )
    lines.append("")
    lines.append("两种判断分别留痕：版本区间匹配裁定“应采用哪一版”；精确字符覆盖裁定“该版文字是否支撑主张”。")
    lines.append("")

    lines.append("## 二、规范化版本时间线（按文献编号排序）")
    lines.append("")
    timeline_rows = [
        [row["doc_id"], row["doc_type"], row["version_no"], row["effective_from"],
         row["effective_to"] or "∞（开放）", row["clause_count"], row["version_label"]]
        for row in result["timeline"]
    ]
    lines.append(_md_table(["文献编号", "类型", "版本", "生效", "失效", "条款数", "版本说明"], timeline_rows))
    lines.append("")

    lines.append("## 三、无法在时间上衔接的引用关系")
    lines.append("")
    if result["unconnectable_relations"]:
        conflict_rows = []
        for item in result["unconnectable_relations"]:
            conflict_rows.append([
                item["rel_id"], item["citing_doc_id"], item["cited_doc_id"], item["citation_time"],
                item["citing_interval"], f"{item['conflict_start']} ~ {item['conflict_end']}",
                item["failure_reason"],
            ])
        lines.append(_md_table(
            ["记录编号", "引用方", "被引方", "引用时刻", "引用方区间", "冲突区间端点", "说明"],
            conflict_rows,
        ))
        for item in result["unconnectable_relations"]:
            candidates_text = "；".join(
                f"{candidate['cited_version']} {candidate['interval']}"
                f"（与引用方相交={candidate['overlaps_citing_interval']}）"
                for candidate in item["cited_candidate_intervals"]
            )
            gap_days = item["conflict"].get("gap_days") if item.get("conflict") else None
            lines.append(
                f"- {item['rel_id']}：引用方 {item['citing_doc_id']} 区间 `{item['citing_interval']}`；"
                f"被引方 {item['cited_doc_id']} 候选版本区间：{candidates_text}；"
                f"冲突区间端点 `{item['conflict_start']} ~ {item['conflict_end']}`"
                + (f"（最近缺口 {gap_days} 天）" if gap_days is not None else "")
            )
    else:
        lines.append("无。")
    lines.append("")

    lines.append("## 四、引用链逐跳裁定")
    lines.append("")
    for chain in result["chain_hops"]:
        lines.append(f"### 引证 {chain['citation_id']}：{chain['target_doc_id']} → {chain['doc_id']}")
        lines.append("")
        if not chain["hops"]:
            lines.append("- 无可用跳迹（链不存在或文献缺失）。")
            lines.append("")
            continue
        hop_rows = []
        for hop in chain["hops"]:
            hop_rows.append([
                hop["hop_order"], hop["rel_id"], f"{hop['from_doc_id']}→{hop['to_doc_id']}",
                hop["relation_time"], hop["matched_version"] or "—",
                hop["matched_interval"] or "—", hop["anomaly_flag"],
                (hop["hit_basis"] or hop["anomaly_reason"])[:160],
            ])
        lines.append(_md_table(
            ["跳序", "关系编号", "边", "引用时刻", "裁定版本", "版本区间", "异常", "命中依据/异常缘由"],
            hop_rows,
        ))
        anomalies = [hop for hop in chain["hops"] if hop["anomaly_flag"] != "none"]
        for hop in anomalies:
            lines.append(f"- 异常跳 {hop['rel_id']}（第 {hop['hop_order']} 跳，{hop['anomaly_flag']}）：{hop['anomaly_reason']}")
        if chain["hard_breaks"]:
            lines.append(
                f"- 首个硬断点：{chain['hard_breaks'][0]['rel_id']}；后续跳已继续输出，未静默跳过。"
            )
        lines.append("")

    lines.append("## 五、引证一致性与精确覆盖结论")
    lines.append("")
    verdict_rows = []
    for verdict in result["citation_verdicts"]:
        support = verdict.get("support") or {}
        verdict_rows.append([
            verdict["citation_id"], verdict["doc_id"], verdict["answer_version"],
            verdict["adjudicated_version"] or "—", verdict["consistency"],
            verdict["interval_unconnectable"], support.get("support_label") or "—",
            support.get("coverage_ratio"), (verdict.get("suggestion") or {}).get("kind") or "—",
        ])
    lines.append(_md_table(
        ["引证", "条文", "回答版本", "裁定版本", "一致性", "区间不可衔接", "支持档位", "覆盖率", "建议类型"],
        verdict_rows,
    ))
    lines.append("")
    for verdict in result["citation_verdicts"]:
        lines.append(f"### {verdict['citation_id']}（{verdict['doc_id']} 回答标 {verdict['answer_version']}）")
        if verdict["mismatch_reason"]:
            lines.append(f"- 错版说明：{verdict['mismatch_reason']}")
        elif verdict["consistency"] == "一致":
            lines.append(f"- 版本一致性：回答版本与链上/时刻裁定版本 {verdict['adjudicated_version']} 一致。")
        else:
            lines.append(f"- 裁定状态：{verdict['gap_cause_label']}；首断点记录 {verdict['first_break_record_id']}。")
        support = verdict.get("support") or {}
        lines.append(f"- 覆盖判定：**{support.get('support_label')}**（字符覆盖率 {support.get('coverage_ratio')}）；{support.get('support_reason')}")
        if support.get("coverage_evidence"):
            lines.append(f"- 覆盖证据片段：{support['coverage_evidence']}")
        if verdict.get("classification_priority_note"):
            lines.append(f"- 优先级留痕：{verdict['classification_priority_note']}")
        suggestion = verdict.get("suggestion")
        if suggestion:
            lines.append(
                f"- 修订建议（{suggestion['kind']}）：{suggestion['action']}　"
                f"所选版本区间：{format_suggestion_interval(suggestion)}；"
                f"命中依据：{suggestion.get('hit_basis')}"
            )
        lines.append("")

    lines.append("## 六、召回覆盖缺口诊断")
    lines.append("")
    gap_rows = []
    for cause, info in gap["first_break"].items():
        gap_rows.append([
            cause, gap["counts"].get(cause, 0), info["first_break_record_id"],
            info.get("first_break_rel_id") or "—", info.get("citation_id"),
        ])
    lines.append(_md_table(
        ["成因", "计数", "首个断点记录编号", "断点关系编号", "引证编号"],
        gap_rows,
    ))
    lines.append("")
    lines.append("| 引证 | 成因 | 首断点记录 | 说明 |")
    lines.append("| --- | --- | --- | --- |")
    for item in gap["items"]:
        detail = item["detail"].replace("|", "\\|").replace("\n", " ")
        if len(detail) > 150:
            detail = detail[:147] + "…"
        lines.append(
            f"| {item['citation_id']} | {item['cause_label']}（{item['cause']}） | "
            f"{item['first_break_record_id']} | {detail} |"
        )
    lines.append("")

    lines.append("## 七、样本场景覆盖与真值核对")
    lines.append("")
    for tag, info in result["scenario_coverage"].items():
        if tag == "other_tags":
            continue
        lines.append(
            f"- {tag}：{'已覆盖' if info['covered'] else '缺失'}（{info['description']}）；"
            f"引证：{', '.join(info['citation_ids']) or '—'}"
        )
    lines.append("")
    lines.append("逐引证真值明细见 `truth_report.json`；SQLite 账目见 `legal_verify.sqlite3`，"
                 "可用 `python3 -m legal_verify query legal_verify.sqlite3 --citation C01` "
                 "或 `--article ART-LIAB` 回看裁决路径。")
    lines.append("")
    return "\n".join(lines)
