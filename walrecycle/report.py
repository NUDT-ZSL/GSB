"""审计复核用的可读报告渲染（同时落 JSON 汇总）。"""

import json
import os

from .constants import DECISION_RECLAIM, REASON_DESCRIPTIONS
from .lsnutil import format_lsn


def _fmt_lsn(value):
    if value is None:
        return "NULL"
    return f"{value} ({format_lsn(value)})"


def render_text(scenario_name, coverage, decision, readback_mark=None):
    lines = []
    lines.append(f"WAL 段回收审计报告 — 场景 {scenario_name}")
    lines.append("=" * 78)

    lines.append("")
    lines.append("[1] 段—LSN 覆盖视图（闭区间）")
    for seg in coverage["segments"]:
        flag = "已归档" if seg["archived"] else "未归档"
        lines.append(
            f"  seg{seg['segno']:<3} [{seg['start_lsn']:>6}, {seg['end_lsn']:>6}] "
            f"LSN {format_lsn(seg['start_lsn'])}..{format_lsn(seg['end_lsn'])} {flag}"
        )
    if coverage["chain_breaks"]:
        for item in coverage["chain_breaks"]:
            lines.append(
                f"  [断链] seg{item['after_segno']} 之后缺失段号 {item['missing_segnos']}"
            )
    if coverage["lsn_holes"]:
        for item in coverage["lsn_holes"]:
            lines.append(
                f"  [LSN 空洞] seg{item['after_segno']} 与 seg{item['before_segno']} 之间 "
                f"缺失 LSN [{item['missing_lsn_from']}, {item['missing_lsn_to']}]"
            )
    if coverage["order_swaps"]:
        for item in coverage["order_swaps"]:
            lines.append(f"  [顺序异常] {item['message']}: {item}")
    if not (coverage["chain_breaks"] or coverage["lsn_holes"] or coverage["order_swaps"]):
        lines.append("  无断链 / 空洞 / 顺序异常。")

    lines.append("")
    lines.append("[2] 最小安全重做位点 M 的来源")
    for contributor in decision["safe_redo_contributors"]:
        tag = "  <- M" if contributor == decision["safe_redo_winner"] else ""
        extra = f" 规则 {contributor['rule']}" if "rule" in contributor else ""
        lines.append(
            f"  {contributor['kind']:<15} {contributor['name']:<24} "
            f"LSN {_fmt_lsn(contributor['lsn'])}{extra}{tag}"
        )
    lines.append(f"  => M = {_fmt_lsn(decision['safe_redo_lsn'])}")
    lines.append(
        "  副本参与情况: [ "
        + " ; ".join(
            f"{item['name']}={item['status']}[{item['rule']}"
            + (f",hold={item['hold_lsn']}" if item["hold_lsn"] is not None else "")
            for item in decision["resolved_replicas"]
        )
        + " ]"
    )

    lines.append("")
    lines.append("[3] 可截断最早段号")
    earliest = decision["earliest_truncatable_segno"]
    lines.append(
        f"  最早可回收段 = {('seg' + str(earliest)) if earliest is not None else '无可回收段'}；"
        f"M 所在段 = seg{decision['redo_owner_segment']}（保留）"
    )

    lines.append("")
    lines.append("[4] 逐段阻断原因清单（AR-1 主原因唯一，次级原因按优先级）")
    for entry in decision["entries"]:
        if entry["decision"] == DECISION_RECLAIM:
            lines.append(
                f"  seg{entry['segno']:<3} 可回收 (reclaim)  规则 {','.join(entry['applied_rules'])}"
            )
            continue
        lines.append(
            f"  seg{entry['segno']:<3} 保留 (retain)  主原因={entry['primary_reason']} "
            f"[{entry['primary_priority_ref']}] 规则 {','.join(entry['applied_rules'])}"
        )
        lines.append(f"        说明: {REASON_DESCRIPTIONS[entry['primary_reason']]}")
        for hit in entry["all_hit_reasons"]:
            detail = hit["detail"]
            if hit["reason"] == "REPLICA_LAG":
                who = ", ".join(
                    f"{ev['replica']}(hold={ev['hold_lsn']},{ev['rule']})"
                    for ev in detail["blocked_by"]
                )
                lines.append(f"        命中 {hit['reason']} ({hit['priority_ref']}): 阻挡副本 {who}")
            elif hit["reason"] == "WINDOW_NOT_COVERED":
                lines.append(
                    f"        命中 {hit['reason']} ({hit['priority_ref']}): "
                    f"窗口下界 {detail['window_lower_lsn']} 未越过段末尾 ({detail['boundary_rule']})"
                )
            elif hit["reason"] == "CHECKPOINT_REDO":
                lines.append(
                    f"        命中 {hit['reason']} ({hit['priority_ref']}): "
                    f"检查点 redo {detail['checkpoint_lsn']} @seg{detail['checkpoint_segment']}"
                )
            else:
                lines.append(f"        命中 {hit['reason']} ({hit['priority_ref']}): {detail}")

    lines.append("")
    lines.append("[5] CC-1 独立区间集合对照口径")
    cross = decision["cross_check"]
    lines.append(f"  论域 U   = {cross['universe_intervals']}")
    lines.append(f"  保留集 H = {cross['hold_intervals']}")
    lines.append(f"  回收集 R = U-H = {cross['reclaim_intervals']}")
    lines.append(f"  一致性   = {'通过 (CC-2)' if cross['matched'] else '不一致'}")
    traces = cross["hold_traces"]
    for replica_trace in traces["REPLICA_LAG"]:
        lines.append(
            f"  副本约束 {replica_trace['replica']} ({replica_trace['rule']}, "
            f"hold={replica_trace['hold_lsn']}) 保留区间 {replica_trace['tail_intervals']}"
        )
    window_trace = traces["WINDOW_NOT_COVERED"][0]
    lines.append(
        f"  窗口约束 hold>={window_trace['window_lower_lsn']} "
        f"保留区间 {window_trace['tail_intervals']} ({window_trace['boundary_rule']})"
    )
    cp_trace = traces["CHECKPOINT_REDO"][0]
    lines.append(
        f"  检查点约束 hold>={cp_trace['checkpoint_lsn']} "
        f"保留区间 {cp_trace['tail_intervals']}"
    )
    for item in traces["ARCHIVE_MISSING"]:
        lines.append(f"  归档缺失约束 seg{item['segno']} 区间 {item['interval']}")

    if readback_mark is not None:
        lines.append("")
        lines.append("[6] 旧快照回读（IS-4 过期识别）")
        lines.append(
            f"  快照 {readback_mark['snapshot_version']} 头部依据状态: "
            f"{readback_mark['header_basis_status']} {readback_mark['header_drifted_inputs']}"
        )
        for mark in readback_mark["entry_marks"]:
            lines.append(
                f"  seg{mark['segno']:<3} {mark['decision']:<7} {mark['basis_status']} "
                f"漂移来源={mark['drifted_inputs']}"
            )

    lines.append("")
    return "\n".join(lines) + "\n"


def write_run_outputs(output_dir, version, scenario_name, coverage, decision, text_report):
    snap_dir = os.path.join(output_dir, version)
    with open(os.path.join(snap_dir, "audit_report.txt"), "w", encoding="utf-8") as handle:
        handle.write(text_report)
    summary = {
        "scenario": scenario_name,
        "snapshot_version": version,
        "safe_redo_lsn": decision["safe_redo_lsn"],
        "safe_redo_winner": decision["safe_redo_winner"],
        "earliest_truncatable_segno": decision["earliest_truncatable_segno"],
        "redo_owner_segment": decision["redo_owner_segment"],
        "reclaim_segnos": decision["reclaim_segnos"],
        "coverage": coverage,
        "entries": decision["entries"],
        "cross_check": decision["cross_check"],
    }
    with open(os.path.join(snap_dir, "decision_report.json"), "w", encoding="utf-8") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    with open(os.path.join(output_dir, "latest_audit_report.txt"), "w", encoding="utf-8") as handle:
        handle.write(text_report)
