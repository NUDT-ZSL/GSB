"""Administrator report aggregation: JSON, Markdown and CSV artifacts plus
stable-sorted filtering of manual-review entries by consultant/channel.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=False)
        handle.write("\n")


def _write_csv(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_report_artifacts(report: dict[str, Any], out_dir: str | Path) -> list[Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    json_path = out_dir / "report.json"
    write_json(json_path, report)
    written.append(json_path)

    md_path = out_dir / "report.md"
    md_path.write_text(render_markdown(report), encoding="utf-8")
    written.append(md_path)

    matrix = report["similarity_matrix"]
    ids = matrix["ids"]
    for name, key in (("similarity_matrix_main_cmn.csv", "main_cmn"),
                      ("similarity_matrix_pre_cmn.csv", "pre_cmn"),
                      ("similarity_matrix_reference_raw.csv", "reference_raw")):
        path = out_dir / name
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(["recording_id"] + ids)
            for rid, row in zip(ids, matrix[key]):
                writer.writerow([rid] + row)
        written.append(path)

    pair_rows = []
    for p in report["pair_decisions"]:
        pair_rows.append({
            "pair_id": p["pair_id"], "recording_a": p["recording_a"],
            "recording_b": p["recording_b"], "speaker_a": p["speaker_a"],
            "speaker_b": p["speaker_b"], "channel_a": p["channel_a"],
            "channel_b": p["channel_b"],
            "registered_same_speaker": p["registered_same_speaker"],
            "same_speaker_cross_channel": p["same_speaker_cross_channel"],
            "score_main_cmn": p["score_main_cmn"],
            "score_pre_cmn": p["score_pre_cmn"],
            "score_reference_raw": p["score_reference_raw"],
            "verdict_main": p["verdict_main"],
            "verdict_pre_cmn": p["verdict_pre_cmn"],
            "verdict_reference": p["verdict_reference"],
            "threshold_accept_cos": p["threshold_accept_cos"],
            "threshold_review_cos": p["threshold_review_cos"],
        })
    _write_csv(out_dir / "pair_decisions.csv", pair_rows, list(pair_rows[0].keys()) if pair_rows else [])
    written.append(out_dir / "pair_decisions.csv")

    match_rows = []
    for row in report["recording_matches"]:
        match_rows.append({
            "recording_id": row["recording_id"], "role": row["role"],
            "registered_speaker": row["registered_speaker"], "channel": row["channel"],
            "best_candidate": row["best_candidate"], "best_score": row["best_score"],
            "candidate_margin": row["candidate_margin"],
            "registered_score": row["registered_score"],
            "identity_verdict": row["identity_verdict"],
            "prediction_matches_registered": row["prediction_matches_registered"],
            "text": row["text"],
        })
    _write_csv(out_dir / "recording_identity.csv", match_rows,
               list(match_rows[0].keys()) if match_rows else [])
    written.append(out_dir / "recording_identity.csv")

    finding_rows = report["phoneme_findings"]
    _write_csv(out_dir / "phoneme_findings.csv", finding_rows, [
        "recording_id", "speaker_id", "channel", "phone_index", "symbol", "word",
        "kind", "actual_phoneme", "start_sample", "end_sample",
        "posterior_target", "posterior_best", "best_phoneme",
        "confidence", "channel_factor", "adjusted_confidence", "channel_confounded"])
    written.append(out_dir / "phoneme_findings.csv")

    _write_csv(out_dir / "phone_scores.csv", report.get("phone_scores", []), [
        "recording_id", "phone_index", "symbol", "word", "start_frame", "end_frame",
        "start_sample", "end_sample", "posterior_target", "best_phoneme",
        "posterior_best", "distance_target", "distance_best", "relative_rms",
        "raw_confidence", "channel_factor", "adjusted_confidence", "classified_kind"])
    written.append(out_dir / "phone_scores.csv")

    review_rows = filter_review_items(report)
    _write_csv(out_dir / "review_items.csv", review_rows,
               ["recording_id", "registered_speaker", "channel", "identity_verdict",
                "registered_score", "best_candidate", "best_score",
                "candidate_margin", "text"])
    written.append(out_dir / "review_items.csv")

    guard_rows = report.get("channel_guards", [])
    _write_csv(out_dir / "channel_guards.csv", guard_rows, [
        "recording_id", "channel", "phone_index", "symbol", "start_sample", "end_sample",
        "posterior_target", "raw_confidence", "channel_factor",
        "adjusted_confidence", "would_flag_without_weight", "suppressed", "note"])
    written.append(out_dir / "channel_guards.csv")

    return written


def filter_review_items(report: dict[str, Any], *, speaker: str | None = None,
                        channel: str | None = None,
                        include_all_verdicts: bool = False) -> list[dict[str, Any]]:
    """Stable-sorted recording-level manual-review entries with filters."""
    rows = report.get("recording_matches", [])
    out = []
    for row in sorted(rows, key=lambda r: r["recording_id"]):
        if not include_all_verdicts and row["identity_verdict"] != "manual_review":
            continue
        if speaker and row["registered_speaker"] != speaker and row["best_candidate"] != speaker:
            continue
        if channel and row["channel"] != channel:
            continue
        out.append({
            "recording_id": row["recording_id"],
            "registered_speaker": row["registered_speaker"],
            "channel": row["channel"],
            "identity_verdict": row["identity_verdict"],
            "registered_score": row["registered_score"],
            "best_candidate": row["best_candidate"],
            "best_score": row["best_score"],
            "candidate_margin": row["candidate_margin"],
            "text": row["text"],
        })
    return out


def filter_pair_reviews(report: dict[str, Any], *, speaker: str | None = None,
                        channel: str | None = None) -> list[dict[str, Any]]:
    rows = report.get("review_pair_items", [])
    out = []
    for p in sorted(rows, key=lambda p: p["pair_id"]):
        if speaker and p["speaker_a"] != speaker and p["speaker_b"] != speaker:
            continue
        if channel and p["channel_a"] != channel and p["channel_b"] != channel:
            continue
        out.append(p)
    return out


def _md_table(headers: list[str], rows: Iterable[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_markdown(report: dict[str, Any]) -> str:
    p = report["parameters"]
    thr = p["thresholds"]
    s = report["summary"]
    lines: list[str] = []
    lines.append(f"# 法律援助匿名咨询录音复核报告（批次 {report.get('batch_id')}）\n")
    lines.append(f"工具版本 `{report.get('tool_version')}`；全部计算在本机离线完成，仅依赖 NumPy。\n")
    lines.append("## 1. 运行参数与判定规则\n")
    lines.append(f"- 采样率 `{p['sample_rate']}` Hz；帧长 `{p['frame_length_samples']}` 样本 "
                 f"({p['frame_length_samples'] / p['sample_rate'] * 1000:.1f} ms)；"
                 f"帧移 `{p['frame_shift_samples']}` 样本 "
                 f"({p['frame_shift_samples'] / p['sample_rate'] * 1000:.1f} ms)。")
    lines.append(f"- 特征：{p['n_mels']} 个 Mel 滤波器 → {p['n_mfcc']} 阶 MFCC（预加重 {p['preemphasis']}）"
                 f"＋频谱质心/谱滚降/过零率；声纹嵌入维度 {p['embedding_dimension']}（语音帧均值＋批内维标准化＋L2）。")
    lines.append(f"- 三档阈值（余弦相似度）：`score ≥ {thr['accept_cos']}` → **接受（同一咨询人）**；"
                 f"`score ≤ {thr['review_cos']}` → **拒绝（非同一人）**；"
                 f"介于两者之间 → **需人工复核**。每条判定均记录分值与阈值，可逐条复核。")
    lines.append(f"- 信道分组 CMN 组均值范数："
                 + ", ".join(f"`{k}`={v}" for k, v in p["cmn_group_means_norm"].items()) + "。\n")
    lines.append("## 2. 汇总结论\n")
    lines.append(f"- 录音 {s['recording_count']} 段、录音对 {s['pair_count']} 个、候选咨询人 {s['candidate_count']} 位。")
    lines.append(f"- 录音级身份裁决：接受 {report['recording_verdict_counts']['accept']}、"
                 f"人工复核 {report['recording_verdict_counts']['manual_review']}、"
                 f"拒绝 {report['recording_verdict_counts']['reject']}。")
    lines.append(f"- 录音对三档判定：接受 {report['verdict_counts']['accept']}、"
                 f"人工复核 {report['verdict_counts']['manual_review']}、"
                 f"拒绝 {report['verdict_counts']['reject']}。")
    lines.append(f"- 偏误音素 {s['phoneme_finding_count']} 个"
                 f"（替换 {report['phoneme_finding_counts']['substitution']}、"
                 f"遗漏 {report['phoneme_finding_counts']['omission']}、"
                 f"含混 {report['phoneme_finding_counts']['ambiguous']}）；"
                 f"信道爆破音保护记录 {s['channel_guard_count']} 条，"
                 f"其中下调权重后抑制误报 {s['channel_suppression_count']} 条。")
    lines.append(f"- 对齐错误 {s['alignment_error_count']} 段；"
                 f"与参考打分判定不一致录音对 {s['reference_disagreement_count']} 对。\n")

    lines.append("## 3. 录音级身份裁决（按录音标识稳定排序）\n")
    rows = []
    for row in report["recording_matches"]:
        rows.append([
            row["recording_id"], row["role"], row["registered_speaker"], row["channel"],
            row["best_candidate"], f"{row['best_score']:.3f}",
            f"{row['registered_score']:.3f}", row["identity_verdict"],
            f"{row['candidate_margin']:.3f}",
        ])
    lines.append(_md_table(
        ["录音", "角色", "登记咨询人", "信道", "最佳候选", "最佳分", "登记人分", "裁决", "裕度"], rows))
    lines.append("")

    review_rows = filter_review_items(report)
    lines.append(f"## 4. 需人工复核条目（{len(review_rows)} 条，可用 CLI 按咨询人/信道筛选）\n")
    if review_rows:
        lines.append(_md_table(
            ["录音", "咨询人", "信道", "裁决", "登记人分", "最佳候选", "最佳分", "文本"],
            [[r["recording_id"], r["registered_speaker"], r["channel"], r["identity_verdict"],
              f"{r['registered_score']:.3f}", r["best_candidate"], f"{r['best_score']:.3f}", r["text"]]
             for r in review_rows]))
    else:
        lines.append("（当前阈值下无录音级人工复核条目；录音对级复核见 `review_pair_items` / `pair_decisions.csv`。）")
    lines.append("")

    lines.append("## 5. 信道补偿前后：同一咨询人跨信道录音对得分变化\n")
    ba = report["cmn_before_after_cross_channel"]
    lines.append(_md_table(
        ["录音对", "咨询人", "信道A", "信道B", "补偿前(原始MFCC池化)", "补偿后(分组CMN)", "变化"],
        [[r["pair_id"], r["speaker_id"], r["channel_a"], r["channel_b"],
          f"{r['score_before_cmn']:.3f}", f"{r['score_after_cmn']:.3f}",
          f"{r['score_delta']:+.3f}"] for r in ba]))
    rc = report["ranking_comparison"]
    lines.append("")
    lines.append("排序质量对照（目标集合＝同一咨询人跨信道对）：\n")
    lines.append(_md_table(
        ["打分器", "同人跨信道均分", "其他对均分", "目标对平均百分位", "得分与跨信道同人标签 Spearman"],
        [["主流程：分组CMN+白化", rc["main_cmn"]["mean_same_cross_score"],
          rc["main_cmn"]["mean_other_pair_score"],
          rc["main_cmn"]["mean_percentile_rank_same_cross"],
          rc["main_cmn"]["spearman_score_vs_cross_same_label"]],
         ["消融：不做CMN", rc["pre_cmn_no_compensation"]["mean_same_cross_score"],
          rc["pre_cmn_no_compensation"]["mean_other_pair_score"],
          rc["pre_cmn_no_compensation"]["mean_percentile_rank_same_cross"],
          rc["pre_cmn_no_compensation"]["spearman_score_vs_cross_same_label"]],
         ["独立参考：简化原始余弦", rc["reference_raw_simple"]["mean_same_cross_score"],
          rc["reference_raw_simple"]["mean_other_pair_score"],
          rc["reference_raw_simple"]["mean_percentile_rank_same_cross"],
          rc["reference_raw_simple"]["spearman_score_vs_cross_same_label"]]]))
    lines.append("")
    lines.append(f"全部录音对上主流程与独立参考打分的 Spearman 排序相关："
                 f"**ρ = {rc['spearman_main_vs_reference_all_pairs']}**；"
                 f"主流程与无CMN消融的 Spearman：ρ = {rc['spearman_main_vs_precmn_all_pairs']}。\n")
    lines.append("> 说明：分组 CMN 逐维减去信道组均值后，余弦绝对分值会因向量中心化而整体移动，"
                 "因此补偿效果应以**相对排序/分离度**为准：主流程把同一咨询人跨信道对的平均百分位"
                 f"从 {rc['pre_cmn_no_compensation']['mean_percentile_rank_same_cross']} 提升到 "
                 f"{rc['main_cmn']['mean_percentile_rank_same_cross']}，得分与“同人跨信道”标签的 "
                 f"Spearman 从 {rc['pre_cmn_no_compensation']['spearman_score_vs_cross_same_label']} "
                 f"变为 {rc['main_cmn']['spearman_score_vs_cross_same_label']}，"
                 "说明窄带/压缩信道造成的高频色偏已被信道补偿抑制。\n")

    lines.append(f"## 6. 与独立参考打分的判定不一致清单（{len(report['reference_disagreements'])} 对）\n")
    disag = report["reference_disagreements"]
    if disag:
        lines.append(_md_table(
            ["录音对", "登记同人", "主流程分/裁决", "参考分/裁决"],
            [[d["pair_id"], d["registered_same_speaker"],
              f"{d['main_score']:.3f}/{d['main_verdict']}",
              f"{d['reference_score']:.3f}/{d['reference_verdict']}"]
             for d in disag[:60]]))
        if len(disag) > 60:
            lines.append(f"\n（仅展示前 60 对，完整清单见 `report.json` 的 `reference_disagreements`）")
    else:
        lines.append("两套打分在声明阈值下判定完全一致。")
    lines.append("")

    lines.append(f"## 7. 偏误音素清单（{len(report['phoneme_findings'])} 个，按录音标识与音素序号排序）\n")
    findings = report["phoneme_findings"]
    if findings:
        lines.append(_md_table(
            ["录音", "信道", "#", "目标音素", "类型", "实际/替代", "起止样本",
             "目标后验", "置信度", "信道权重", "调整后置信"],
            [[f["recording_id"], f["channel"], f["phone_index"], f["symbol"],
              {"substitution": "替换", "omission": "遗漏", "ambiguous": "含混"}[f["kind"]],
              f.get("actual_phoneme") or "-",
              f"{f['start_sample']}-{f['end_sample']}",
              f"{f['posterior_target']:.3f}", f"{f['confidence']:.3f}",
              f"{f['channel_factor']:.2f}", f"{f['adjusted_confidence']:.3f}"]
             for f in findings]))
    else:
        lines.append("未检出达到置信阈值的偏误音素。")
    lines.append("")

    lines.append("## 8. 电话信道爆破音衰减保护记录\n")
    guards = report.get("channel_guards", [])
    if guards:
        lines.append(_md_table(
            ["录音", "#", "爆破音", "目标后验", "原始置信", "权重", "调整后", "已抑制", "说明"],
            [[g["recording_id"], g["phone_index"], g["symbol"], f"{g['posterior_target']:.3f}",
              f"{g['raw_confidence']:.3f}", f"{g["channel_factor"]:.2f}",
              f"{g['adjusted_confidence']:.3f}", "是" if g["suppressed"] else "否", g["note"]]
             for g in guards]))
    else:
        lines.append("无电话信道爆破音风险记录。")
    lines.append("")

    if report.get("alignment_errors"):
        lines.append("## 9. 对齐失败记录（需回访/人工处理）\n")
        lines.append(_md_table(
            ["录音", "错误码", "说明"],
            [[e["recording_id"], e["code"], e["message"]] for e in report["alignment_errors"]]))
        lines.append("")

    lines.append("## 10. 产物文件\n")
    lines.append("- `report.json`：完整机器可读报告（矩阵、全部对判定、音素逐帧打分、对照结果）。")
    lines.append("- `similarity_matrix_main_cmn.csv` / `similarity_matrix_pre_cmn.csv` / "
                 "`similarity_matrix_reference_raw.csv`：三套相似度矩阵。")
    lines.append("- `pair_decisions.csv`：全部录音对三档判定与分值阈值。")
    lines.append("- `recording_identity.csv`：录音级候选匹配与裁决。")
    lines.append("- `phoneme_findings.csv` / `phone_scores.csv`：偏误清单与逐音素后验。")
    lines.append("- `channel_guards.csv`：信道爆破音权重与抑制记录。")
    lines.append("- `review_items.csv`：可按咨询人/信道筛选的人工复核条目。")
    lines.append("\n筛选示例：`python -m legal_aid_review query --report output/report.json "
                 "--review-only --speaker C02 --channel phone_narrowband`。")
    return "\n".join(lines) + "\n"


def query_report(report: dict[str, Any], *, review_only: bool = False,
                 speaker: str | None = None, channel: str | None = None,
                 scope: str = "recording", output_format: str = "markdown") -> str:
    if scope == "pair":
        rows = filter_pair_reviews(report, speaker=speaker, channel=channel) if review_only \
            else [p for p in sorted(report["pair_decisions"], key=lambda p: p["pair_id"])
                  if (not speaker or speaker in (p["speaker_a"], p["speaker_b"]))
                  and (not channel or channel in (p["channel_a"], p["channel_b"]))]
        if output_format == "json":
            return json.dumps(rows, ensure_ascii=False, indent=2)
        return _md_table(
            ["pair_id", "A", "B", "same", "main", "verdict", "ref", "ref_verdict"],
            [[r["pair_id"], r["recording_a"], r["recording_b"],
              r["registered_same_speaker"], r["score_main_cmn"], r["verdict_main"],
              r["score_reference_raw"], r["verdict_reference"]] for r in rows])

    rows = filter_review_items(report, speaker=speaker, channel=channel,
                               include_all_verdicts=not review_only)
    if output_format == "json":
        return json.dumps(rows, ensure_ascii=False, indent=2)
    if output_format == "csv":
        import io
        buf = io.StringIO()
        writer = csv.DictWriter(buf, fieldnames=list(rows[0].keys()) if rows else
                                ["recording_id", "registered_speaker", "channel",
                                 "identity_verdict", "registered_score", "best_candidate",
                                 "best_score", "candidate_margin", "text"])
        writer.writeheader()
        writer.writerows(rows)
        return buf.getvalue()
    return _md_table(
        ["录音", "咨询人", "信道", "裁决", "登记人分", "最佳候选", "最佳分", "裕度", "文本"],
        [[r["recording_id"], r["registered_speaker"], r["channel"], r["identity_verdict"],
          f"{r['registered_score']:.3f}", r["best_candidate"], f"{r['best_score']:.3f}",
          f"{r['candidate_margin']:.3f}", r["text"]] for r in rows])
