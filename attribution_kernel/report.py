"""Markdown report rendering from the single canonical analysis result."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .common import write_text


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |"]
    lines.append("| " + " | ".join(["---"] * len(headers)) + " |")
    for row in rows:
        cells = []
        for value in row:
            text = "" if value is None else str(value)
            text = text.replace("|", "\\|").replace("\n", " ")
            cells.append(text)
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def _edge_direction(result: dict[str, Any], edge_id: str) -> str:
    for mapping in result.get("path_mappings", []):
        for segment in mapping.get("segments", []):
            if segment["edge_id"] == edge_id:
                return segment["direction"]
    return "unknown"


def render_markdown(context: dict[str, Any]) -> str:
    result = context["result"]
    recovery = context.get("recovery")
    data = context.get("data")
    topology = data["topology"] if data else None
    summary = result["summary"]
    policy = result.get("policy", {})

    lines: list[str] = []
    lines.append("# 朗读上传平台链路质量归因报告")
    lines.append("")
    lines.append("本报告由离线归因内核基于固定种子输入、事件序号排序和同一处理结果生成。")
    lines.append("")
    lines.append("## 1. 运行元信息")
    lines.append("")
    lines.append(f"- 结果标识：`{result.get('result_id')}`")
    lines.append(f"- 内核版本：`{result.get('kernel_version')}`")
    lines.append(f"- 固定种子：`{result.get('seed')}`")
    lines.append(f"- 拓扑版本：`{result.get('topology_version')}`")
    lines.append(f"- 拓扑文件 SHA256：`{result.get('topology_file_sha256')}`")
    lines.append(
        f"- 滑动窗口：`window_ms={policy.get('window_ms')}`，"
        f"健康阈值 `< {policy.get('health_threshold')}`，"
        f"最短暂化区间 `{policy.get('min_degraded_duration_ms', 0)}ms`"
    )
    lines.append(
        f"- 归因权重：重叠时长 `{policy.get('overlap_weight', 0.6)}`，"
        f"丢弃比例 `{policy.get('drop_weight', 0.4)}`"
    )
    lines.append(f"- 快照标识：`{result.get('snapshot_id')}`")
    lines.append("")

    lines.append("## 2. 拓扑装载与校验")
    lines.append("")
    validation = result.get("topology_validation", {})
    lines.append(
        f"- 有效节点：{validation.get('valid_node_count')}；有效链路段："
        f"{validation.get('valid_edge_count')}；拒绝记录：{validation.get('rejection_count')}"
    )
    lines.append(f"- 必需角色齐备：`{validation.get('required_roles_present')}`")
    if topology is not None:
        node_rows = [
            [node_id, node.get("role"), node.get("address"), node.get("port")]
            for node_id, node in sorted(topology.nodes.items())
        ]
        lines.append("")
        lines.append(_table(["节点标识", "角色", "地址", "端口"], node_rows))
    rejections = validation.get("rejections", [])
    lines.append("")
    if rejections:
        rejection_rows = [
            [
                item.get("record_type"),
                item.get("record_id"),
                item.get("reason_code"),
                item.get("message"),
            ]
            for item in rejections
        ]
        lines.append(_table(["记录类型", "记录标识", "拒绝原因码", "原因"], rejection_rows))
    else:
        lines.append("- 本次装载没有被拒绝的节点或链路段。")
    lines.append("")

    lines.append("## 3. 请求到链路段序列映射")
    lines.append("")
    mapping_rows = []
    for mapping in result.get("path_mappings", []):
        mapping_rows.append(
            [
                mapping["request_id"],
                mapping.get("teacher_id"),
                " → ".join(mapping["uplink_edge_ids"]),
                " → ".join(mapping["downlink_edge_ids"]),
            ]
        )
    lines.append(_table(["请求", "教师端", "上行序列（客户端→队列）", "下行序列（队列→客户端）"], mapping_rows))
    lines.append("")

    lines.append("## 4. 健康劣化区间")
    lines.append("")
    interval_rows = []
    for edge_id in sorted(result.get("degraded_intervals_by_edge", {})):
        intervals = result["degraded_intervals_by_edge"][edge_id]
        direction = _edge_direction(result, edge_id)
        if not intervals:
            interval_rows.append([edge_id, direction, "-", "-", "-", "无"])
            continue
        for interval in intervals:
            interval_rows.append(
                [
                    edge_id,
                    direction,
                    interval["interval_id"],
                    f"{interval['start_ms']}–{interval['end_ms']}",
                    interval.get("duration_ms"),
                    f"{interval.get('mean_health')}",
                ]
            )
    lines.append(
        _table(
            ["链路段", "方向", "区间ID", "逻辑时刻(ms)", "时长(ms)", "平均健康"],
            interval_rows,
        )
    )
    lines.append("")

    lines.append("## 5. 逐请求双向分段核算总览")
    lines.append("")
    request_rows = []
    for request in result.get("requests", []):
        attribution = request.get("attribution") or {}
        primary = attribution.get("primary_edge_id") or "未归因/不适用"
        direction = attribution.get("primary_direction") or "-"
        request_rows.append(
            [
                request["request_id"],
                request.get("teacher_id"),
                request["status"],
                request.get("uplink_total_ms", 0),
                request.get("downlink_total_ms", 0),
                request.get("bidirectional_total_ms", 0),
                sum(segment.get("dropped_bytes", 0) for segment in request.get("segment_details", [])),
                attribution.get("attribution_status"),
                primary,
                direction,
                attribution.get("score", 0.0),
            ]
        )
    lines.append(
        _table(
            [
                "请求",
                "教师",
                "状态",
                "上行ms",
                "下行ms",
                "双向总ms",
                "丢弃字节",
                "归因状态",
                "主因段",
                "方向",
                "得分",
            ],
            request_rows,
        )
    )
    lines.append("")
    lines.append(
        f"不变量校验：`all_segment_sums_match={summary.get('all_segment_sums_match')}`；"
        "每个正常请求的双向总时延等于其全部链路段分段时延之和。"
    )
    lines.append("")

    lines.append("## 6. 瓶颈段排序与方向归因")
    lines.append("")
    attributed = [
        request
        for request in result.get("requests", [])
        if (request.get("attribution") or {}).get("attribution_status") == "attributed"
    ]
    if not attributed:
        lines.append("- 没有请求与真实劣化区间重叠，全部明确标注为未归因。")
    for request in attributed:
        attribution = request["attribution"]
        lines.append(
            f"### {request['request_id']} → `{attribution['primary_edge_id']}` "
            f"({attribution['primary_direction']})"
        )
        lines.append("")
        ranking_rows = []
        for rank, candidate in enumerate(attribution.get("ranking", []), start=1):
            ranking_rows.append(
                [
                    rank,
                    candidate["edge_id"],
                    candidate["direction"],
                    candidate["e2e_overlap_ms"],
                    candidate["segment_overlap_ms"],
                    candidate["dropped_bytes"],
                    f"{candidate['drop_ratio']:.6f}",
                    f"{candidate['score']:.6f}",
                    ", ".join(candidate["degraded_interval_ids"]),
                ]
            )
        lines.append(
            _table(
                [
                    "排名",
                    "链路段",
                    "方向",
                    "端到端重叠ms",
                    "段内重叠ms",
                    "丢弃字节",
                    "丢弃比例",
                    "加权得分",
                    "劣化区间",
                ],
                ranking_rows,
            )
        )
        lines.append("")

    lines.append("## 7. 连接中断与局部重建比对")
    lines.append("")
    interrupted = [r for r in result.get("requests", []) if r.get("interruption")]
    if not interrupted:
        lines.append("- 输入流中没有连接中断事件。")
    else:
        interrupt_rows = []
        for request in interrupted:
            interruption = request["interruption"]
            interrupt_rows.append(
                [
                    request["request_id"],
                    request["status"],
                    interruption.get("time_ms"),
                    interruption.get("edge_id"),
                    interruption.get("stage"),
                    interruption.get("event_id"),
                ]
            )
        lines.append(
            _table(
                ["请求", "结果状态", "中断时刻ms", "中断段", "阶段", "事件"],
                interrupt_rows,
            )
        )
        lines.append("")
    if recovery:
        comparison = recovery["comparison"]
        lines.append(
            f"- 受影响请求：{', '.join(recovery.get('affected_request_ids', [])) or '无'}"
        )
        lines.append(
            f"- 快照重建请求：{', '.join(recovery.get('rebuilt_request_ids', [])) or '无'}"
        )
        lines.append(
            f"- 建连失败单独列出：{', '.join(recovery.get('setup_failed_request_ids', [])) or '无'}"
        )
        lines.append(
            f"- 其余请求沿用原结果：{len(recovery.get('reused_request_ids', []))} 个"
        )
        lines.append(
            f"- 局部重建 vs 全量重算：`matched={comparison['matched']}`，"
            f"比对请求 {comparison['compared_request_count']} 个、"
            f"链路段 {comparison['compared_segment_count']} 个、"
            f"差异 {comparison['difference_count']} 条。"
        )
        if comparison["differences"]:
            diff_rows = [
                [
                    item.get("request_id"),
                    item.get("edge_id") or "-",
                    item.get("field"),
                    item.get("local_value"),
                    item.get("full_value"),
                    item.get("reason_code"),
                ]
                for item in comparison["differences"]
            ]
            lines.append("")
            lines.append(_table(["请求", "段", "字段", "局部重建", "全量重算", "原因"], diff_rows))
    lines.append("")

    lines.append("## 8. 快照版本与历史保留策略")
    lines.append("")
    lines.append("- 逐请求链路段快照采用整文件原子替换，最新指针为 `output/snapshots/segment_snapshot.json`。")
    lines.append("- 每次运行另存不可变快照：`output/snapshots/runs/<snapshot_id>.json`。")
    lines.append("- 快照记录 `topology_version` 与 `topology_file_sha256`；恢复时若与当前拓扑不一致，内核拒绝混用并写出 `output/version_conflict.json`。")
    lines.append("- 历史归因记录追加写入 `output/attribution_history.jsonl`，不覆盖既有结论。")
    lines.append("- 中断请求在中断前一刻的逐段状态保存在快照 `requests.<id>.pre_interruption_state`，重建后仍可追溯。")
    lines.append("")

    lines.append("## 9. 诊断视图用法")
    lines.append("")
    lines.append("```bash")
    lines.append("python run_attribution.py query --output-dir output --request REQ-0005")
    lines.append("python run_attribution.py query --output-dir output --edge e-up-fp-rp --format json")
    lines.append("python run_attribution.py history --output-dir output --request REQ-0005")
    lines.append("```")
    lines.append("")
    lines.append("查询视图直接读取 `output/analysis_result.json`，因此其中的分段、丢弃、劣化区间和主因方向与本报告完全一致。")
    lines.append("")
    return "\n".join(lines)


def write_report(output_dir: Path | str, context: dict[str, Any]) -> Path:
    path = Path(output_dir) / "report.md"
    return write_text(path, render_markdown(context))
