"""把选举记录、迁移表、角色轨迹与连续性报告持久化为本地文件（要求 7）。"""
from __future__ import annotations

import csv
import json
import os
from typing import Any, Dict, List


def write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(obj, handle, ensure_ascii=False, indent=2)
        handle.write("\n")


def write_jsonl(path: str, rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


MIGRATION_CSV_FIELDS = [
    "election_id", "time", "seq", "order", "shard", "shard_name", "owner_node",
    "old_node", "new_node", "position_before", "position_before_time",
    "position_after", "resume_next_index", "confirm_method", "confirmed_position",
    "outcome", "dependency_gate_satisfied", "reason",
]


def write_migrations_csv(path: str, rows: List[Dict[str, Any]]) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=MIGRATION_CSV_FIELDS,
                                extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def _md_table(headers: List[str], rows: List[List[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |",
             "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join("" if value is None else str(value) for value in row) + " |")
    return "\n".join(lines)


def render_markdown(scenario: str, result: Dict[str, Any],
                    comparison: Dict[str, Any], validation: Dict[str, Any]) -> str:
    cfg = result["config"]
    cont = result["continuity"]
    lines: List[str] = []
    lines.append("# 故障转移推演报告 · %s" % scenario)
    lines.append("")
    lines.append("- 观测站：%s" % result["model_summary"].get("station"))
    lines.append("- 固定种子：`%s`；逻辑 horizon：%s；租约时长/宽限：%s/%s ticks"
                 % (result.get("seed"), result["run_meta"]["logical_horizon"],
                    cfg["lease_duration"], cfg["grace_period"]))
    lines.append("- 事件数：%s；逻辑时刻数：%s；同步段数：%s"
                 % (result["run_meta"]["event_count"],
                    result["run_meta"]["instant_count"],
                    result["run_meta"]["segment_count"]))
    lines.append("- 参考状态机逐事件核对：**%s**（分歧数 %s）"
                 % (comparison["status"], comparison["divergence_count"]))
    if comparison.get("first_divergence"):
        diff = comparison["first_divergence"]
        lines.append("- 首个分歧：事件序号 `%s`，组件 `%s`，字段 `%s`；待测=%r，参考=%r"
                     % (diff["event_seq"], diff["component"], diff["field"],
                        diff["sut_value"], diff["reference_value"]))
    lines.append("")

    lines.append("## 1. 选举与协调者变更")
    lines.append("")
    if not result["elections"]:
        lines.append("（无选举记录）")
    for election in result["elections"]:
        trigger = election["trigger"]
        lines.append("### %s @逻辑时刻 %s（事件序号 %s）"
                     % (election["election_id"], election["time"], election["seq"]))
        lines.append("")
        lines.append("- 触发原因：`%s`；%s" % (trigger["kind"], trigger.get("detail", "")))
        lines.append("- 原协调者：`%s`；参与竞选集合：`%s`"
                     % (election["outgoing_coordinator"],
                        ", ".join(election["candidate_set"]) or "（无）"))
        if election["no_coordinator"]:
            lines.append("- **结果：无协调者**。原因：%s"
                         % election["no_coordinator_reason"])
        else:
            lines.append("- **新协调者：`%s`**；决胜依据：`%s`"
                         % (election["elected"], election["decision_basis"]))
        round_rows = []
        for round_record in election["rounds"]:
            round_rows.append([
                round_record["level"], round_record["criterion"],
                round_record.get("max_value"),
                ", ".join(round_record["survivors_before"]),
                ", ".join(round_record["survivors_after"]),
                "; ".join("%s=%s" % (item["node"], item["value"])
                          for item in round_record["eliminated"]),
            ])
        if round_rows:
            lines.append("")
            lines.append(_md_table(
                ["轮次", "比较层级", "最大值", "比较前存活", "比较后存活", "被淘汰"],
                round_rows))
        excluded_rows = [[item["node"], "; ".join(item["reasons"])]
                         for item in election["excluded"] if item["reasons"]]
        if excluded_rows:
            lines.append("")
            lines.append("排除明细：")
            lines.append(_md_table(["节点", "排除原因"], excluded_rows))
        lines.append("")

    lines.append("## 2. 任务迁移表（按分片依赖先行排序）")
    lines.append("")
    if result["migrations"]:
        rows = []
        for row in result["migrations"]:
            rows.append([
                row["election_id"], row["time"], row["seq"], row["order"], row["shard"],
                row["owner_node"], row["old_node"], row["new_node"],
                row["position_before"], row["position_after"], row["outcome"],
                row["confirm_method"], "是" if row["dependency_gate_satisfied"] else "否",
            ])
        lines.append(_md_table(
            ["选举", "时刻", "事件序", "顺序", "分片", "归属站点", "原节点", "新节点",
             "迁移前位点", "迁移后位点", "续接结果", "确认方式", "依赖门禁"],
            rows))
    else:
        lines.append("（无迁移记录）")
    lines.append("")

    lines.append("## 3. 故障转移窗口与同步连续性")
    lines.append("")
    window_rows = [[w["election_id"], w["trigger_time"], w["trigger_seq"],
                    w["trigger_kind"], w["old_node"], w["new_node"],
                    w["window_start"], w["window_end"],
                    "已恢复接管" if w["resumed"] else "无协调者"]
                   for w in cont["failover_windows"]]
    if window_rows:
        lines.append(_md_table(
            ["选举", "触发时刻", "事件序", "触发类型", "原节点", "新节点",
             "窗口起", "窗口止", "状态"], window_rows))
        lines.append("")
    totals = cont["totals"]
    lines.append("- 丢失窗口：**%s** 段，共 %s 个到达点；受影响分片：`%s`"
                 % (totals["loss_windows"], totals["loss_points"],
                    ", ".join(totals["affected_loss_shards"]) or "无"))
    lines.append("- 重复同步段：**%s** 段，共 %s 个序号点；受影响分片：`%s`"
                 % (totals["duplicate_segments"], totals["duplicate_points"],
                    ", ".join(totals["affected_duplicate_shards"]) or "无"))
    lines.append("")
    if cont["loss_windows"]:
        lines.append("### 丢失窗口明细")
        lines.append("")
        lines.append(_md_table(
            ["编号", "分片", "序号区间", "起始时刻", "结束时刻", "点数", "关联选举"],
            [[w["id"], w["shard"], "%d..%d" % (w["index_start"], w["index_end"]),
              w["start_time"], w["end_time"], w["point_count"],
              w.get("related_election_id")] for w in cont["loss_windows"]]))
        lines.append("")
    if cont["duplicate_segments"]:
        lines.append("### 重复同步段明细")
        lines.append("")
        lines.append(_md_table(
            ["编号", "分片", "回退序号区间", "数据时间区间", "原始节点/段",
             "重放节点/段", "重放时刻", "回退前→后", "关联选举"],
            [[d["id"], d["shard"], "%d..%d" % (d["index_start"], d["index_end"]),
              "%s..%s" % (d["data_start_time"], d["data_end_time"]),
              "%s/%s" % (d["original_node"], d["original_segment_id"]),
              "%s/%s" % (d["replay_node"], d["replay_segment_id"]),
              d["resync_time"],
              "%s→%s" % (d["rollback_from_position"], d["rollback_to_position"]),
              d.get("related_election_id")]
             for d in cont["duplicate_segments"]]))
        lines.append("")

    lines.append("## 4. 节点角色变化轨迹（摘要）")
    lines.append("")
    role_rows = [[r["time"], r["seq"], r["node"], "%s→%s" % (r["from_role"], r["to_role"]),
                  r.get("node_state"), r["reason"]]
                 for r in result["role_trajectory"]]
    lines.append(_md_table(
        ["时刻", "事件序", "节点", "角色变化", "节点状态", "原因/依据"], role_rows))
    lines.append("")
    lines.append("## 5. 持久化记录文件")
    lines.append("")
    lines.append("- `elections.jsonl`：完整选举记录（触发时刻/序号/候选集/逐级依据）")
    lines.append("- `migrations.json` / `migrations.csv`：任务迁移表")
    lines.append("- `role_trajectory.jsonl`：节点角色变化轨迹")
    lines.append("- `lease_trajectory.jsonl`：逐节点租约相位迁移轨迹")
    lines.append("- `link_trajectory.jsonl`：链路状态变化轨迹")
    lines.append("- `sync_segments.jsonl`：同步段台账")
    lines.append("- `continuity_report.json`：丢失窗口与重复同步段结论")
    lines.append("- `comparison_report.json`：独立参考状态机逐事件核对结果")
    lines.append("- `validation_report.json` / `node_link_model.json` / `run_summary.json`")
    lines.append("")
    return "\n".join(lines)


def persist_run(records_dir: str, scenario: str, result: Dict[str, Any],
                comparison: Dict[str, Any], validation: Dict[str, Any]) -> None:
    os.makedirs(records_dir, exist_ok=True)
    write_json(os.path.join(records_dir, "validation_report.json"), validation)
    write_json(os.path.join(records_dir, "node_link_model.json"),
               result["model_summary"])
    write_jsonl(os.path.join(records_dir, "lease_trajectory.jsonl"),
                result["lease_trajectory"])
    write_jsonl(os.path.join(records_dir, "role_trajectory.jsonl"),
                result["role_trajectory"])
    write_jsonl(os.path.join(records_dir, "link_trajectory.jsonl"),
                result["link_trajectory"])
    write_jsonl(os.path.join(records_dir, "elections.jsonl"), result["elections"])
    write_json(os.path.join(records_dir, "migrations.json"), result["migrations"])
    write_migrations_csv(os.path.join(records_dir, "migrations.csv"),
                         result["migrations"])
    write_jsonl(os.path.join(records_dir, "sync_segments.jsonl"),
                result["sync_segments"])
    write_json(os.path.join(records_dir, "continuity_report.json"),
               result["continuity"])
    write_json(os.path.join(records_dir, "comparison_report.json"), comparison)
    summary = {
        "scenario": scenario,
        "seed": result.get("seed"),
        "status": comparison["status"],
        "counts": result["run_meta"],
        "continuity_totals": result["continuity"]["totals"],
        "comparison_counts": comparison["counts"],
        "first_divergence": comparison.get("first_divergence"),
        "files": ["validation_report.json", "node_link_model.json",
                  "lease_trajectory.jsonl", "role_trajectory.jsonl",
                  "link_trajectory.jsonl", "elections.jsonl", "migrations.json",
                  "migrations.csv", "sync_segments.jsonl", "continuity_report.json",
                  "comparison_report.json", "report.md", "run_summary.json"],
    }
    write_json(os.path.join(records_dir, "run_summary.json"), summary)
    markdown = render_markdown(scenario, result, comparison, validation)
    with open(os.path.join(records_dir, "report.md"), "w", encoding="utf-8") as handle:
        handle.write(markdown)
