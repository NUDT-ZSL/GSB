"""把归属片段与巢口影像巡检时刻表对齐，产出可人工复核清单。"""
from __future__ import annotations

from pathlib import Path

from .config import ATTRIB_BOX, ATTRIB_ECHO, ATTRIB_UNCERTAIN
from .io_utils import write_csv, write_json

CHECKLIST_FIELDS = [
    "checklist_id", "sample_id", "segment_id",
    "start_sample", "end_sample", "start_sec", "end_sec", "duration_sec",
    "attribution_category", "confidence", "review_priority", "suggested_action",
    "dominant_state", "state_purity",
    "nf_ratio_median_db", "resid_far_corr_segment", "near_far_corr_segment",
    "consensus_delay_samples", "delay_consistency",
    "inspection_ids", "inspection_times_sec", "linked_double_interval_ids",
    "evidence_basis", "reviewer_decision", "reviewer_note",
]

CATEGORY_CN = {
    ATTRIB_BOX: "箱内活动(须开箱)",
    ATTRIB_ECHO: "外部回声泄漏(可排除)",
    ATTRIB_UNCERTAIN: "不确定(人工复核)",
}


def build_checklist_rows(all_segments: list[dict]) -> list[dict]:
    rows = []
    # 固定排序：样本目录顺序 + 时间顺序，保证重复运行行序一致。
    ordered = sorted(all_segments, key=lambda r: (r["sample_id"], r["start_sample"],
                                                 r["segment_id"]))
    counters: dict[str, int] = {}
    for seg in ordered:
        sid = seg["sample_id"]
        counters[sid] = counters.get(sid, 0) + 1
        start_sec = round(seg["start_sample"] / 8000.0, 3)
        end_sec = round(seg["end_sample"] / 8000.0, 3)
        rows.append({
            "checklist_id": f"CL-{sid}-{counters[sid]:02d}",
            "sample_id": sid,
            "segment_id": seg["segment_id"],
            "start_sample": seg["start_sample"],
            "end_sample": seg["end_sample"],
            "start_sec": start_sec,
            "end_sec": end_sec,
            "duration_sec": seg["duration_sec"],
            "attribution_category": seg["attribution_category"],
            "confidence": seg["confidence"],
            "review_priority": seg["review_priority"],
            "suggested_action": seg["suggested_action"],
            "dominant_state": seg["dominant_state"],
            "state_purity": seg["state_purity"],
            "nf_ratio_median_db": seg["nf_ratio_median_db"],
            "resid_far_corr_segment": seg["resid_far_corr_segment"],
            "near_far_corr_segment": seg["near_far_corr_segment"],
            "consensus_delay_samples": seg["consensus_delay_samples"],
            "delay_consistency": seg["delay_consistency"],
            "inspection_ids": seg["inspection_ids"],
            "inspection_times_sec": seg["inspection_times_sec"],
            "linked_double_interval_ids": seg["linked_double_interval_ids"],
            "evidence_basis": seg["evidence_basis"],
            "reviewer_decision": "",
            "reviewer_note": "",
        })
    return rows


def write_review_outputs(out_dir: Path, checklist_rows: list[dict],
                         schedule: list[dict], cfg_dict: dict) -> dict:
    review_dir = out_dir / "review"
    review_dir.mkdir(parents=True, exist_ok=True)
    write_csv(review_dir / "review_checklist.csv", checklist_rows, CHECKLIST_FIELDS)
    write_json(review_dir / "review_checklist.json", {
        "schema": "beehive-review-checklist/v1",
        "note": "reviewer_decision/reviewer_note 留空供养蜂人员人工填写；其余字段由固定配置与种子生成。",
        "category_legend_cn": CATEGORY_CN,
        "schedule": schedule,
        "config": cfg_dict,
        "items": checklist_rows,
    })

    counts = {ATTRIB_BOX: 0, ATTRIB_ECHO: 0, ATTRIB_UNCERTAIN: 0}
    for row in checklist_rows:
        counts[row["attribution_category"]] = counts.get(row["attribution_category"], 0) + 1

    lines: list[str] = []
    lines.append("# 蜂箱夜间巡检 · 人工复核清单")
    lines.append("")
    lines.append("本清单由固定种子与固定配置离线生成；同一输入重复运行内容逐字段一致。")
    lines.append("时间基为各录音起点 T+0；采样率 8000 Hz，1 采样 = 0.125 ms。")
    lines.append("")
    lines.append(f"- 清单条目总数：{len(checklist_rows)}")
    lines.append(f"- 箱内活动（须开箱查看，P1）：{counts[ATTRIB_BOX]}")
    lines.append(f"- 外部回声泄漏（可排除，P3）：{counts[ATTRIB_ECHO]}")
    lines.append(f"- 证据不足/双讲混合（人工复核，P2）：{counts[ATTRIB_UNCERTAIN]}")
    lines.append("")
    lines.append("巡检时刻表：")
    for e in schedule:
        lines.append(f"- `{e['inspection_id']}` @ {float(e['time_sec']):.2f}s "
                     f"{e['location']} — {e['check_item']}")
    lines.append("")
    lines.append("## 复核条目")
    lines.append("")
    for row in checklist_rows:
        cn = CATEGORY_CN[row["attribution_category"]]
        insp = row["inspection_ids"] or "无（未跨越巡检时刻）"
        lines.append(
            f"### {row['checklist_id']} | {row['sample_id']} | {cn} "
            f"| 置信度 {row['confidence']:.3f} | 优先级 {row['review_priority']}"
        )
        lines.append("")
        lines.append(f"- 时间/采样点：{row['start_sec']:.3f}s–{row['end_sec']:.3f}s "
                     f"（samples {row['start_sample']}–{row['end_sample']}，"
                     f"时长 {row['duration_sec']:.3f}s）")
        lines.append(f"- 建议动作：`{row['suggested_action']}`；主导状态：`{row['dominant_state']}`"
                     f"（纯度 {row['state_purity']:.2f}）")
        lines.append(f"- 对齐巡检条目：{insp}"
                     + (f"（时刻 {row['inspection_times_sec']}）" if row['inspection_times_sec'] else ""))
        if row["linked_double_interval_ids"]:
            lines.append(f"- 关联双讲区间：{row['linked_double_interval_ids']}")
        lines.append(f"- 关键证据：能量比 {row['nf_ratio_median_db']:+.2f} dB；"
                     f"残差-远端相关 {row['resid_far_corr_segment']:.3f}；"
                     f"近端-远端相关 {row['near_far_corr_segment']:.3f}；"
                     f"共识延迟 {row['consensus_delay_samples'] or '无远端参考'} 采样；"
                     f"延迟一致性 {row['delay_consistency']:.2f}")
        lines.append(f"- 判定依据：{row['evidence_basis']}")
        lines.append("- 人工复核结论：__________  复核人：__________  日期：__________")
        lines.append("")

    md_path = review_dir / "review_checklist.md"
    md_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {"checklist_csv": str(review_dir / "review_checklist.csv"),
            "checklist_json": str(review_dir / "review_checklist.json"),
            "checklist_md": str(md_path), "counts": counts}
