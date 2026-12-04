"""把裁决结果渲染为运维可读的 Markdown 账目报告。"""

from __future__ import annotations

from typing import Any


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def render_report(result: dict[str, Any], run_id: str, input_files: dict[str, str]) -> str:
    summary = result["summary"]
    counts = summary["counts"]
    params = summary["pool_params"]
    lines: list[str] = []
    lines.append("# 船坞检测资料汇聚网关 —— 离线裁决报告")
    lines.append("")
    lines.append(f"- 运行标识：`{run_id}`")
    lines.append(f"- 种子：`{summary['seed']}`；事件数：{counts['events']}；逻辑推进终点：t={summary['time_horizon_t']}ms")
    lines.append(
        f"- 连接池参数：最大连接数 `{params['max_connections']}`、"
        f"每连接并发上限 `{params['max_per_connection']}`、空闲超时 `{params['idle_timeout_ms']}ms`"
    )
    lines.append(f"- 输入文件哈希：`{input_files}`")
    lines.append("")

    lines.append("## 1. 总览")
    lines.append("")
    lines.append(_table(
        ["指标", "数值"],
        [
            ["ClientHello 解析成功 / 失败", f"{counts['parse_ok']} / {counts['parse_failed']}"],
            ["路由成功", counts["route_routed"]],
            ["拒绝：服务名完全未登记", counts["rejected_sni_not_registered"]],
            ["拒绝：服务已登记但无可用证书", counts["rejected_cert_no_usable"]],
            ["池判定总数（复用+新建）", counts["pool_assignments"]],
            ["复用判定 / 新建判定", f"{counts['reuse_decisions']} / {counts['create_decisions']}"],
            ["等待入队次数（并发触顶）", counts["queue_enqueues"]],
            ["上游连接打开数", counts["connection_opens"]],
            ["空闲超时回收连接数", counts["connections_idle_reclaimed"]],
            ["瞬断关闭连接数", counts["connections_closed_by_outage"]],
            ["瞬断转投（成功 / 不可达）", f"{counts['transfers_redirected']} / {counts['transfers_unreachable']}"],
        ],
    ))
    lines.append("")
    identity = summary["accounting_identities"]
    invariants = summary["invariants"]
    lines.append(
        f"- 复用账目恒等：各后端复用次数之和={identity['sum_backend_reuse_counts']}，"
        f"台账复用判定={identity['ledger_reuse_decisions']}，"
        f"一致={identity['reuse_identity_ok']}。"
    )
    lines.append(
        f"- 容量不变量：全程峰值活跃连接={invariants['max_open_observed']}"
        f"（上限 {invariants['max_connections_limit']}，未超限={invariants['open_cap_never_exceeded']}）；"
        f"单连接峰值并发={invariants['max_per_connection_concurrency_observed']}"
        f"（上限 {params['max_per_connection']}，未超限={invariants['per_conn_cap_never_exceeded']}）。"
    )
    lines.append("")

    lines.append("## 2. ClientHello 解析失败记录")
    lines.append("")
    failed = [row for row in result["parse_records"] if row["status"] == "failed"]
    if failed:
        lines.append(_table(
            ["连接编号", "到达时刻 t(ms)", "失败分类", "错误字节偏移", "详情"],
            [[row["conn_ref"], row["arrival_t"], row["failure_category_zh"], row["error_offset"], row["failure_detail"]]
             for row in failed],
        ))
    else:
        lines.append("无解析失败记录。")
    lines.append("")

    lines.append("## 3. 路由拒绝清单")
    lines.append("")
    rejected = [row for row in result["route_records"] if row["decision"] == "rejected"]
    if rejected:
        lines.append(_table(
            ["连接编号", "时刻", "SNI", "拒绝类别", "归属后端", "拒绝依据"],
            [[row["conn_ref"], row["arrival_t"], row["sni"], row["rejection_category_zh"],
              row["backend_id"] or "-", row["basis"]] for row in rejected],
        ))
    else:
        lines.append("无路由拒绝。")
    lines.append("")

    lines.append("## 4. 瞬断转投清单")
    lines.append("")
    if result["transfers"]:
        lines.append(_table(
            ["转投ID", "时刻", "连接", "触发", "放弃后端", "目标后端", "原因", "转投后等待(ms)", "状态"],
            [[item["transfer_id"], item["t"], item["conn_ref"], item["trigger"],
              item["source_backend"], item["target_backend"] or "无健康后端",
              item["reason_code"], item["xfer_wait_ms"] if item["xfer_wait_ms"] is not None else "-",
              item["status"]] for item in result["transfers"]],
        ))
    else:
        lines.append("无瞬断转投事件。")
    lines.append("")

    lines.append("## 5. 后端复用效率账目与诊断")
    lines.append("")
    lines.append(_table(
        ["后端", "权重", "判定数", "复用", "新建", "复用率", "每连接均复用",
         "空闲回收", "瞬断关闭", "触顶入队", "最长等待ms", "峰值连接", "峰值并发",
         "转投出/入", "转投最长等待ms", "证书拒绝"],
        [[a["backend_id"], a["static_weight"], a["assignments"], a["reuse_decisions"],
          a["create_decisions"],
          f"{a['reuse_rate']:.3f}" if a["reuse_rate"] is not None else "-",
          a["avg_reuse_per_connection"], a["connections_closed_idle_timeout"],
          a["connections_closed_backend_outage"], a["cap_touch_count"], a["max_queue_wait_ms"],
          f"{a['peak_open_conns']}/{params['max_connections']}",
          f"{a['peak_total_concurrency']}/{params['max_connections'] * params['max_per_connection']}",
          f"{a['transfer_redirected_out']}/{a['transfer_in_count']}",
          a["transfer_wait_max_ms"], a["cert_rejections_attributed"]]
         for a in result["backend_accounts"]],
    ))
    lines.append("")
    for account in result["backend_accounts"]:
        diagnosis = account["diagnosis"]
        lines.append(f"### {account['backend_id']}（{account.get('backend_name') or ''}）")
        lines.append("")
        lines.append(f"- 诊断标签：`{', '.join(diagnosis['diagnosis_codes']) or 'NONE'}`；主导结论：`{diagnosis['primary_diagnosis']}`")
        lines.append(f"- 结论：{diagnosis['diagnosis_text']}")
        lines.append(f"- 调参建议：{diagnosis['tuning_suggestion']}")
        lines.append("")

    lines.append("## 6. 全局诊断")
    lines.append("")
    lines.append(summary["global_diagnosis"])
    lines.append("")
    lines.append("## 7. 产物与复核")
    lines.append("")
    lines.append("- 逐连接轨迹：`connection_traces.jsonl`（含解析、路由依据、池快照、转投链与最终归属）")
    lines.append("- 有序裁决台账：`pool_events.jsonl`（连接开关、池判定、入队、完成、回收、转投）")
    lines.append("- 连接生命周期：`connections.jsonl`（每条上游连接的空闲起止与关闭原因）")
    lines.append("- 独立比对：`python tools/independent_pool_check.py <run_dir>`")
    lines.append("- 参数对比：`python tools/compare_runs.py <run_dir_a> <run_dir_b>`")
    lines.append("")
    return "\n".join(lines)
