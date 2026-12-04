"""把调度计划、恢复记录、淘汰清单、账目与比对结果写成中文可读报告。"""

from .io_utils import write_json


def write_plan_report(plan, issues, path):
    lines = ["# 批次调度计划", ""]
    dag = plan["dag"]
    lines.append("## 拓扑分层可调度序列")
    for index, layer in enumerate(dag["layers"]):
        lines.append(f"- 第 {index} 层: {', '.join(layer)}")
    lines.append("")
    lines.append("## 循环依赖与阻塞告警")
    if not dag["warnings"]:
        lines.append("- 无")
    for warning in dag["warnings"]:
        lines.append(f"- [{warning['type']}] {warning['detail']}")
    if dag["blocked"]:
        lines.append(f"- 不纳入调度的阻塞分片: {', '.join(dag['blocked'])}")
    if dag["cyclic"]:
        lines.append(f"- 不纳入调度的成环分片: {', '.join(dag['cyclic'])}")
    lines.append("")
    lines.append("## 批次明细")
    for batch in plan["batches"]:
        lines.append(
            f"- {batch['batch_id']}: 分片={batch['shards']} "
            f"GPU占用={batch['gpu_used']}/{batch['gpu_quota']} "
            f"预计耗时={batch['estimated_duration']} 槽时"
        )
        lines.append(
            f"    GPU分配={batch['gpu_allocation']} 批次边界={batch['batch_boundary']}"
        )
    lines.append("")
    lines.append("## 配额与依赖真值核对")
    if not issues:
        lines.append("- 全部批次不超配额且依赖有序")
    for issue in issues:
        line = f"- [{issue['type']}] {issue.get('batch_id', '')} {issue['detail']}"
        if "suggestion" in issue:
            line += f"；建议: {issue['suggestion']}"
        lines.append(line)
    write_json(path + ".json", {"plan": plan, "issues": issues})
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def write_recovery_report(state, path):
    lines = ["# 抢占恢复记录", ""]
    if not state["recoveries"]:
        lines.append("- 本场景无抢占/失败事件")
    for record in state["recoveries"]:
        lines.append(
            f"- 事件 {record['event_id']} ({record['kind']}) 命中 {record['shard_id']} "
            f"@clock={record['clock']}"
        )
        lines.append(
            f"    最近检查点={record['nearest_checkpoint']} 恢复偏移={record['resume_offset']}"
        )
        lines.append(f"    依据: {record['reason']}")
        lines.append(f"    反向重算闭包: {record['recovery_closure']}")
        if record.get("requeue"):
            lines.append(f"    已完成需回炉重排队: {record['requeue']}")
    lines.append("")
    lines.append("# 检查点淘汰清单")
    if not state["retention_log"]:
        lines.append("- 无检查点淘汰动作")
    for record in state["retention_log"]:
        for eviction in record["evictions"]:
            if eviction["checkpoint_id"] is None:
                lines.append(f"- [clock={record['clock']}] {eviction['reason']}")
            else:
                lines.append(
                    f"- [clock={record['clock']}] 淘汰 {eviction['checkpoint_id']} "
                    f"(last_used={eviction['last_used']}, pinned={eviction['pinned']}): "
                    f"{eviction['reason']}"
                )
    latest = state["retention_log"][-1] if state["retention_log"] else None
    if latest:
        lines.append("")
        lines.append(
            f"最终保留集合 ({latest['storage_used']}/{latest['storage_quota']} 单位): "
            f"{latest['retained']}"
        )
    write_json(path + ".json", {
        "recoveries": state["recoveries"],
        "retention_log": state["retention_log"],
    })
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def write_accounting_report(summary, path):
    lines = ["# GPU 槽时账目", ""]
    lines.append("| 批次 | GPU占用 | 配额 | 占用率 | 已完成槽时 | 重算槽时 | 待执行槽时 | 告警 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for batch in summary["batches"]:
        lines.append(
            f"| {batch['batch_id']} | {batch['gpu_used']} | {batch['gpu_quota']} | "
            f"{batch['usage_ratio']:.0%} | {batch['completed_slot_hours']} | "
            f"{batch['recompute_slot_hours']} | {batch['pending_slot_hours']} | "
            f"{batch['alert']} |"
        )
    totals = summary["totals"]
    lines.append("")
    lines.append(
        f"- 合计: 已完成={totals['completed_slot_hours']} "
        f"重算={totals['recompute_slot_hours']} 待执行={totals['pending_slot_hours']} "
        f"总槽时={totals['total_slot_hours']}"
    )
    lines.append("")
    lines.append("## 超限告警与下调建议")
    if not summary["alerts"]:
        lines.append("- 无")
    for alert in summary["alerts"]:
        lines.append(f"- [{alert['type']}] {alert['detail']}")
        lines.append(f"    建议: {alert['suggestion']}")
    write_json(path + ".json", summary)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")


def write_comparison_report(comparison, path):
    lines = ["# 局部重算 vs 全量重跑 逐分片比对", ""]
    if comparison["consistent"]:
        lines.append(
            f"- 结论: 一致（{comparison['shard_count']} 个分片的检查点偏移与最终指标全部相同）"
        )
    else:
        first = comparison["first_mismatch"]
        lines.append("- 结论: 不一致")
        lines.append(
            f"- 首个不一致分片: {first['shard_id']} 字段={first['field']} "
            f"偏移差={first['offset_delta']}"
        )
        lines.append(f"    局部值={first['local']} 全量值={first['full']}")
        lines.append(f"    差异来源归因: {first['cause']}")
        lines.append("")
        lines.append("## 全部差异")
        for item in comparison["all_mismatches"]:
            lines.append(
                f"- {item['shard_id']} {item['field']}: local={item['local']} "
                f"full={item['full']} delta={item['offset_delta']} ({item['cause']})"
            )
    write_json(path + ".json", comparison)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(lines) + "\n")
