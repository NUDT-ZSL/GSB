"""放行结论汇总报告（机器可读 report.json + 人类可读 summary.md）。"""

from __future__ import annotations

from typing import Any


def build_report(*, loaded, requests, routing_doc, baseline_routing_doc,
                 shadow_run, baseline_run, violations, violation_summary,
                 diff, capacity) -> dict[str, Any]:
    cfg = loaded.config
    shadow_ids = {inst["id"] for inst in cfg["shadow_instances"]}

    trace_counts: dict[str, int] = {}
    trace_instances: set[str] = set()
    for trace in shadow_run["traces"]:
        trace_counts[trace["type"]] = trace_counts.get(trace["type"], 0) + 1
        trace_instances.add(trace["instance"])

    baseline_circuit_traces = [t for t in baseline_run["traces"]
                              if t["type"] in ("degrade_trigger", "degrade_clear",
                                               "circuit_open", "circuit_half_open",
                                               "circuit_closed")]
    baseline_injected = [r for r in baseline_run["records"]
                         if r["result"].get("injection_id")]
    shadow_injected = [r for r in shadow_run["records"]
                       if r["result"].get("injection_id")]

    routing_summary = routing_doc["summary"]
    routing_gate_pass = (
        routing_summary["total"] == len(requests)
        and routing_summary["routed"] + routing_summary["rejected"] == len(requests)
        and all(a["target_instance"] in shadow_ids for a in routing_doc["assignments"]
                if a["target_instance"] is not None)
        and all(a["route_code"] == cfg["rejection"]["code"] and a["reason"]
                for a in routing_doc["assignments"] if a["target_instance"] is None)
    )

    scope_gate_pass = (
        all(t["instance"] in shadow_ids for t in shadow_run["traces"])
        and all(inj["instance"] in shadow_ids for inj in loaded.injections)
        and not baseline_circuit_traces
        and not baseline_injected
    )

    isolation_pass = violation_summary["violation_count"] == 0
    bottleneck = capacity.get("bottleneck")
    capacity_fail = bool(bottleneck and bottleneck["overload"]
                         and bottleneck["rank_basis"]["queue_peak"] >= cfg["capacity"]["queue_warn"])
    capacity_warn = bool(capacity.get("overload_cells")) and not capacity_fail

    gates = [
        {"id": "config_validation_gate", "name": "启动配置与注入脚本校验",
         "status": "PASS", "detail": f"配置 sha256={loaded.config_sha256[:12]}，"
                                     f"规则 {len(cfg['routing_rules'])} 条，注入 {len(loaded.injections)} 条全部合法"},
        {"id": "routing_gate", "name": "染色落点与拒绝路由",
         "status": "PASS" if routing_gate_pass else "FAIL",
         "detail": f"共 {routing_summary['total']} 条：命中染色 {routing_summary['routed']}，"
                   f"未命中拒绝 {routing_summary['rejected']}；无静默默认落点"},
        {"id": "shadow_scope_gate", "name": "降级/熔断/注入仅影子侧生效",
         "status": "PASS" if scope_gate_pass else "FAIL",
         "detail": f"影子侧轨迹 {len(shadow_run['traces'])} 条，涉及实例 {sorted(trace_instances)}；"
                   f"基线独立回放熔断/降级轨迹 {len(baseline_circuit_traces)} 条、注入命中请求 {len(baseline_injected)} 条"},
        {"id": "isolation_gate", "name": "生产存储与租户隔离边界",
         "status": "PASS" if isolation_pass else "FAIL",
         "detail": (f"违规 {violation_summary['violation_count']} 条，涉及请求 "
                    f"{violation_summary['distinct_request_count']} 个，分类 {violation_summary['by_boundary_kind']}")
                   if not isolation_pass else "影子写入全部命中白名单且租户边界正确"},
        {"id": "capacity_gate", "name": "容量瓶颈与过载时段",
         "status": "FAIL" if capacity_fail else ("WARN" if capacity_warn else "PASS"),
         "detail": (f"瓶颈 {bottleneck['instance']} 时段 [{bottleneck['window_start_ms']},"
                    f"{bottleneck['window_end_ms']})：排队峰值 {bottleneck['rank_basis']['queue_peak']}，"
                    f"并发峰值 {bottleneck['rank_basis']['concurrency_peak']}/{bottleneck.get('workers', '')}，"
                    f"p95 {bottleneck['rank_basis']['p95_latency_ms']}ms")
                   if bottleneck else "无容量数据"},
    ]

    if not isolation_pass:
        decision = "BLOCK"
        decision_label = "不予放行（BLOCK）"
        reason = ("影子回放发现隔离违规：存在写入生产预览缓存或跨租户共享可见的请求，"
                  "必须修复写路径（下线 legacy-shared 生产兼容写、移除 shared 可见性）后以同种子重放并清零违规")
    elif capacity_fail:
        decision = "HOLD"
        decision_label = "暂缓放行（HOLD）"
        reason = f"隔离干净但 {bottleneck['instance']} 在 [{bottleneck['window_start_ms']}," \
                 f"{bottleneck['window_end_ms']}) 存在过载瓶颈，需扩容/调整染色权重后复核容量"
    elif capacity_warn:
        decision = "CONDITIONAL_GO"
        decision_label = "有条件放行（CONDITIONAL_GO）"
        reason = "隔离与路由通过，存在轻度容量告警时段，建议按容量报告预留扩容"
    else:
        decision = "GO"
        decision_label = "同意放行（GO）"
        reason = "路由、隔离、影子作用域与容量门禁全部通过"

    return {
        "schema": "plate-preview-release-report/v1",
        "project": cfg.get("project"),
        "seed": loaded.seed,
        "config_path": str(loaded.config_path),
        "config_sha256": loaded.config_sha256,
        "logical_clock": {"unit": "ms", "duration_ms": loaded.duration_ms,
                          "simulation_end_ms": max(shadow_run["simulation_end_ms"],
                                                   baseline_run["simulation_end_ms"])},
        "workload": {"total_requests": len(requests),
                     "channel_counts": _channel_counts(requests),
                     "scenario_tags": _tag_counts(requests)},
        "routing": routing_summary,
        "shadow_scope": {
            "injection_count": len(loaded.injections),
            "injection_schedule": [
                {"id": inj["id"], "instance": inj["instance"],
                 "start_ms": inj["start_ms"], "end_ms": int(inj["start_ms"]) + int(inj["duration_ms"]),
                 "extra_delay_ms": inj["extra_delay_ms"], "error_rate": inj["error_rate"]}
                for inj in loaded.injections],
            "shadow_trace_count": len(shadow_run["traces"]),
            "shadow_trace_type_counts": trace_counts,
            "shadow_trace_instances": sorted(trace_instances),
            "shadow_injected_request_count": len(shadow_injected),
            "baseline_circuit_trace_count": len(baseline_circuit_traces),
            "baseline_injected_request_count": len(baseline_injected),
            "scope_gate_pass": scope_gate_pass,
        },
        "isolation": violation_summary,
        "diff": {
            "compared_fields": diff["compared_fields"],
            "total_requests": diff["total_requests"],
            "diff_count": diff["diff_count"],
            "identical_count": diff["identical_count"],
            "changed_field_frequency": diff["changed_field_frequency"],
            "diff_request_ids": [item["request_id"] for item in diff["diffs"]],
        },
        "capacity": {
            "window_ms": capacity["window_ms"],
            "overload_cell_count": len(capacity["overload_cells"]),
            "overload_cells": capacity["overload_cells"],
            "bottleneck": bottleneck,
            "instance_summary": capacity["instance_summary"],
        },
        "gates": gates,
        "release_decision": decision,
        "release_decision_label": decision_label,
        "decision_reason": reason,
        "next_actions": _next_actions(violation_summary, bottleneck, diff),
    }


def _channel_counts(requests) -> dict[str, int]:
    counts: dict[str, int] = {}
    for req in requests:
        counts[req.channel] = counts.get(req.channel, 0) + 1
    return dict(sorted(counts.items()))


def _tag_counts(requests) -> dict[str, int]:
    counts: dict[str, int] = {}
    for req in requests:
        for tag in req.tags:
            counts[tag] = counts.get(tag, 0) + 1
    return dict(sorted(counts.items()))


def _next_actions(violation_summary, bottleneck, diff) -> list[str]:
    actions = []
    if violation_summary["violation_count"]:
        kinds = violation_summary["by_boundary_kind"]
        if kinds.get("prod_storage_write"):
            actions.append("移除/禁用新版本中 cache_profile=legacy-shared 的生产缓存直写兼容路径，"
                           "影子回放写目标必须收敛到 shadow-cache://*")
        if kinds.get("cross_tenant_visibility"):
            actions.append("取消 visibility=shared 的共享缓存命名空间，预览缓存按 tenant_id 分段隔离")
    if bottleneck and bottleneck.get("overload"):
        basis = bottleneck["rank_basis"]
        actions.append(
            f"对瓶颈实例 {bottleneck['instance']}（时段 "
            f"[{bottleneck['window_start_ms']},{bottleneck['window_end_ms']})）扩容 worker "
            f"或下调该渠道染色权重；复核排队峰值 {basis['queue_peak']}、p95 {basis['p95_latency_ms']}ms")
    if diff["diff_count"]:
        actions.append(f"比对清单含 {diff['diff_count']} 个差异请求（字段频次 "
                       f"{diff['changed_field_frequency']}），上线前需逐条确认差异为预期行为")
    return actions


def render_markdown(report: dict[str, Any], violations: list[dict[str, Any]],
                    traces_doc: dict[str, Any], diff: dict[str, Any],
                    capacity: dict[str, Any], routing_doc: dict[str, Any]) -> str:
    lines: list[str] = []
    lines.append("# 包装制版平台预览服务改版 — 影子回放放行报告")
    lines.append("")
    lines.append(f"- 固定种子：`{report['seed']}` ｜ 配置指纹：`{report['config_sha256'][:16]}`")
    lines.append(f"- 逻辑时钟：整数毫秒，总时长 {report['logical_clock']['duration_ms']}ms，"
                 f"回放结束于 {report['logical_clock']['simulation_end_ms']}ms（无真实挂钟等待）")
    lines.append(f"- 负载规模：{report['workload']['total_requests']} 条请求")
    lines.append("")
    lines.append(f"## 放行结论：{report['release_decision_label']}")
    lines.append("")
    lines.append(f"> {report['decision_reason']}")
    lines.append("")
    lines.append("### 门禁检查")
    lines.append("")
    lines.append("| 门禁 | 状态 | 依据 |")
    lines.append("| --- | --- | --- |")
    for gate in report["gates"]:
        lines.append(f"| {gate['name']} | {gate['status']} | {gate['detail']} |")
    lines.append("")

    lines.append("## 1. 逐请求落点（染色路由）")
    lines.append("")
    rs = report["routing"]
    lines.append(f"命中染色 {rs['routed']} 条，未命中拒绝 {rs['rejected']} 条，总计 {rs['total']} 条。")
    lines.append("")
    lines.append("| 规则序号 | 规则 ID | 渠道标签 | 落点实例 |")
    lines.append("| --- | --- | --- | --- |")
    for rule in routing_doc["rules"]:
        channels = ", ".join(rule["match_channels"])
        no = f"R-{rule['rule_no']:02d}" if rule.get("rule_no") else "—"
        lines.append(f"| {no} | {rule['rule_id'] or '—'} | `{channels}` | `{rule['instance']}` |")
    lines.append("")
    rejected = [a for a in routing_doc["assignments"] if a["target_instance"] is None]
    if rejected:
        lines.append("拒绝路由请求（不得静默落入任意实例）：")
        lines.append("")
        lines.append("| 请求标识 | 渠道 | 到达时刻 ms | 拒绝原因 |")
        lines.append("| --- | --- | --- | --- |")
        for item in rejected:
            lines.append(f"| `{item['request_id']}` | `{item['channel']}` | {item['arrival_ms']} | {item['reason']} |")
        lines.append("")

    lines.append("## 2. 降级与熔断触发轨迹（仅影子侧）")
    lines.append("")
    traces = traces_doc["shadow"]
    if traces:
        lines.append("| 序号 | 时刻 ms | 类型 | 实例 | 状态迁移 | 触发条件/指标 | 恢复判定 |")
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for trace in traces:
            conds = "；".join(trace.get("triggered_conditions", [])) or trace["type"]
            recovery = trace.get("recovery", {})
            if trace["type"] == "circuit_open" and recovery:
                recovery_text = (f"计划恢复@ {recovery.get('scheduled_recover_at_ms')}ms"
                                 f"（熔断 {recovery.get('recovery_ms')}ms 后）")
            elif trace["type"] == "circuit_half_open" and recovery:
                recovery_text = (f"实际恢复@ {recovery.get('recovered_at_ms')}ms，"
                                 f"逻辑历时 {recovery.get('elapsed_ms')}ms")
            else:
                recovery_text = "—"
            lines.append(f"| {trace['trace_seq']} | {trace['at_ms']} | `{trace['type']}` | "
                         f"`{trace['instance']}` | {trace['state_from']}→{trace['state_to']} | "
                         f"{conds} | {recovery_text} |")
    else:
        lines.append("本次回放未触发降级/熔断。")
    lines.append("")
    scope = report["shadow_scope"]
    lines.append(f"影子侧轨迹 {scope['shadow_trace_count']} 条；基线独立回放熔断/降级轨迹 "
                 f"{scope['baseline_circuit_trace_count']} 条、注入命中请求 "
                 f"{scope['baseline_injected_request_count']} 条 —— 故障与熔断效果仅在影子侧生效。")
    lines.append("")

    lines.append("## 3. 隔离违规清单（越界写证据）")
    lines.append("")
    iso = report["isolation"]
    lines.append(f"违规 {iso['violation_count']} 条，涉及请求 {iso['distinct_request_count']} 个；"
                 f"分类统计 {iso['by_boundary_kind']}。")
    lines.append("")
    if violations:
        lines.append("| 违规 ID | 请求标识 | 渠道 | 目标存储/目标 | 命中边界规则 | 产生时刻 ms |")
        lines.append("| --- | --- | --- | --- | --- | --- |")
        for v in violations:
            lines.append(f"| `{v['violation_id']}` | `{v['request_id']}` | `{v['channel']}` | "
                         f"`{v['target']}` | `{v['boundary_rule_id']}` | {v['produced_at_ms']} |")
        lines.append("")
        lines.append("证据样例：")
        lines.append("")
        for v in violations[:4]:
            lines.append(f"- `{v['violation_id']}` / `{v['request_id']}`：{v['evidence']}")
        lines.append("")

    lines.append("## 4. 影子 vs 基线逐字段比对")
    lines.append("")
    d = report["diff"]
    lines.append(f"比对字段：{', '.join(f'`{f}`' for f in d['compared_fields'])}")
    lines.append(f"差异请求 {d['diff_count']} 个，一致请求 {d['identical_count']} 个（一致请求不进入差异清单）。")
    lines.append(f"差异字段频次：{d['changed_field_frequency']}")
    lines.append("")
    if diff["diffs"]:
        lines.append("| 请求标识 | 影子状态 | 基线状态 | 差异字段 |")
        lines.append("| --- | --- | --- | --- |")
        for item in diff["diffs"]:
            lines.append(f"| `{item['request_id']}` | `{item['shadow_status']}` | "
                         f"`{item['baseline_status']}` | {', '.join(item['changed_field_names'])} |")
        lines.append("")

    lines.append("## 5. 容量汇总与瓶颈定位")
    lines.append("")
    bottleneck = capacity.get("bottleneck")
    if bottleneck:
        b = bottleneck["rank_basis"]
        lines.append(f"**瓶颈实例：`{bottleneck['instance']}`（{bottleneck['instance_label']}），"
                     f"时段 [{bottleneck['window_start_ms']}, {bottleneck['window_end_ms']}) ms**")
        lines.append("")
        lines.append(f"- 并发峰值 {b['concurrency_peak']}（workers={bottleneck['workers']}，"
                     f"峰值占用率 {b['concurrency_utilization_peak']}）")
        lines.append(f"- 排队峰值 {b['queue_peak']}（告警阈值 {b['queue_warn']}）")
        lines.append(f"- 耗时：avg {b['avg_latency_ms']}ms / p95 {b['p95_latency_ms']}ms / max {b['max_latency_ms']}ms"
                     f"（告警阈值 {int(b['latency_warn_ms'])}ms）")
        lines.append(f"- 过载依据：{'；'.join(b['overload_reasons'])}")
        lines.append("")
    lines.append("### 过载时段单元格")
    lines.append("")
    if capacity["overload_cells"]:
        lines.append("| 实例 | 时段 ms | 并发峰值 | 排队峰值 | p95 耗时 ms |")
        lines.append("| --- | --- | --- | --- | --- |")
        for cell in capacity["overload_cells"]:
            lines.append(f"| `{cell['instance']}` | [{cell['window_start_ms']},{cell['window_end_ms']}) | "
                         f"{cell['concurrency_peak']} | {cell['queue_peak']} | {cell['p95_latency_ms']} |")
    else:
        lines.append("无过载单元格。")
    lines.append("")
    lines.append("### 实例整体汇总")
    lines.append("")
    lines.append("| 实例 | workers | 请求数 | 并发峰值 | 排队峰值 | p95 耗时 ms | max 耗时 ms | 状态分布 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- |")
    for summary in capacity["instance_summary"]:
        lat = summary["latency_total_ms"]
        lines.append(f"| `{summary['instance']}` | {summary['workers']} | {summary['total_requests']} | "
                     f"{summary['concurrency_peak_overall']} | {summary['queue_peak_overall']} | "
                     f"{lat['p95_ms']} | {lat['max_ms']} | {summary['status_counts']} |")
    lines.append("")

    lines.append("## 6. 后续动作")
    lines.append("")
    for action in report["next_actions"]:
        lines.append(f"- {action}")
    lines.append("")
    lines.append("> 本报告全部数字均由 `preview_replay` 对固定种子负载的两次独立回放产出，"
                 "逐请求明细见同目录 JSON 产物，可通过 `python -m preview_replay.cli query` 复核。")
    return "\n".join(lines)
