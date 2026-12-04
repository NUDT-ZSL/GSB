"""CSV 清单与 Markdown 裁决报告渲染。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Iterable


def write_csv(path: Path, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = []
        for row in rows:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            normalized = {}
            for key in fieldnames:
                value = row.get(key, "")
                if isinstance(value, (dict, list)):
                    value = json.dumps(value, ensure_ascii=False, sort_keys=True)
                normalized[key] = value
            writer.writerow(normalized)


def write_all_csvs(result: dict[str, Any], events: list[dict[str, Any]], report_dir: Path | str) -> list[Path]:
    directory = Path(report_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths: list[Path] = []

    def emit(filename: str, rows: list[dict[str, Any]], fieldnames: list[str] | None = None) -> Path:
        path = directory / filename
        write_csv(path, rows, fieldnames)
        paths.append(path)
        return path

    emit("send_manifest.csv", sorted(events, key=lambda e: int(e["send_seq"])), [
        "send_seq", "event_id", "device_id", "device_seq", "segment_id",
        "payload_bytes", "send_time_ms", "marker_id", "frame_index", "scenario_tag",
    ])
    emit("segment_verdicts.csv", sorted(result["segment_outcomes"], key=lambda r: int(r["send_seq"])), [
        "event_id", "send_seq", "device_id", "device_seq", "segment_id", "scenario_tag",
        "status", "trigger_basis", "trigger_history", "retransmit_count", "timeout_count",
        "fast_retrans_count", "max_dup_ack_count", "first_send_time_ms",
        "first_delivery_time_ms", "delivery_attempt", "duplicate_arrival_count",
        "out_of_window_count", "failure_reason",
    ])
    emit("send_attempts.csv", result["send_attempts"])
    emit("rto_events.csv", result["rto_events"])
    emit("ack_events.csv", result["ack_events"])
    emit("timeout_events.csv", result["timeout_events"])
    emit("retransmissions.csv", result["retransmissions"])
    emit("link_events.csv", result["link_events"])
    emit(
        "restored_sequence.csv",
        sorted(result["deliveries"], key=lambda r: (r["device_id"], int(r["device_seq"]))),
        [
            "delivery_id", "device_id", "device_seq", "event_id", "segment_id",
            "payload_bytes", "arrival_time_ms", "delivery_time_ms", "attempt",
            "delivery_order_stream", "buffer_wait_ms", "flush_batch_id", "ledger_writes",
        ],
    )
    emit("duplicate_delivery_list.csv", result["duplicates"])
    emit("out_of_window_records.csv", result["out_of_window"])
    emit("receiver_events.csv", result["receiver_events"])
    emit("sequence_comparison.csv", sorted(result["sequence_comparison"], key=lambda r: int(r["send_seq"])))
    emit("throughput_overall.csv", [result["throughput"]["overall"]])
    emit("throughput_by_device.csv", result["throughput"]["by_device"])
    emit("throughput_by_segment.csv", result["throughput"]["by_segment"])
    return paths


def md_table(headers: list[str], rows: Iterable[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "| " + " | ".join(["---"] * len(headers)) + " |"]
    for row in rows:
        lines.append("| " + " | ".join("" if cell is None else str(cell) for cell in row) + " |")
    return "\n".join(lines)


def human_bytes(value: int | float) -> str:
    value = float(value)
    for unit in ("B", "KiB", "MiB", "GiB"):
        if value < 1024 or unit == "GiB":
            return f"{value:.2f} {unit}" if unit != "B" else f"{int(value)} B"
        value /= 1024
    return f"{value:.2f} GiB"


def render_adjudication_report(result: dict[str, Any], config: dict[str, Any]) -> str:
    summary = result["summary"]
    lines: list[str] = []
    lines.append("# 标记点轨迹链路离线裁决报告")
    lines.append("")
    lines.append("## 运行参数")
    lines.append("")
    lines.append(md_table(["参数", "值"], [
        ["固定种子 seed", config["seed"]],
        ["事件数 / 设备数 / 链路段数", f"{summary['event_count']} / {summary['device_count']} / {summary['segment_count']}"],
        ["推进终点 t(ms)", summary["time_horizon_ms"]],
        ["RTO 初值/最小/最大(ms)", f"{config['rto_initial_ms']} / {config['rto_min_ms']} / {config['rto_max_ms']}"],
        ["退避倍数 / 快速重传阈值 / 最大重传", f"{config['backoff_factor']} / {config['fast_retransmit_threshold']} / {config['max_retransmissions']}"],
        ["丢包率 / 乱序深度 / 确认丢失率 / 重组窗口", f"{config['loss_rate']} / {config['reorder_depth']} / {config['ack_loss_rate']} / {config['reorder_window']}"],
    ]))
    lines.append("")

    lines.append("## 总览")
    lines.append("")
    lines.append(md_table(["指标", "数值"], [
        ["首次发送事件", summary["event_count"]],
        ["实际唯一交付事件", summary["delivered_unique_event_count"]],
        ["最终缺失事件", summary["missing_event_count"]],
        ["重复到达记录（接收端均去重）", summary["duplicate_arrival_count"]],
        ["越界丢弃记录", summary["out_of_window_count"]],
        ["发送尝试总数（含重传）", summary["send_attempt_count"]],
        ["重传记录总数", summary["retransmission_count"]],
        ["快速重传 / 超时重传", f"{summary['fast_retransmit_count']} / {summary['timeout_retransmit_count']}"],
        ["超时事件 / 放弃段", f"{summary['timeout_event_count']} / {summary['abandoned_segment_count']}"],
        ["确认报文 / RTO 变化记录", f"{summary['ack_message_count']} / {summary['rto_event_count']}"],
        ["首次载荷字节 / 重传载荷字节", f"{summary['first_send_payload_bytes']} / {summary['retransmit_payload_bytes']}"],
        ["总发送载荷字节 / 唯一交付载荷字节", f"{summary['total_sent_payload_bytes']} / {summary['delivered_payload_bytes']}"],
        ["载荷有效率（交付/总发送）", f"{summary['payload_efficiency']:.4f}"],
        ["重传字节相对首次载荷开销", f"{summary['retrans_overhead_ratio'] * 100:.2f}%"],
    ]))
    lines.append("")

    lines.append("## 关键分支逐段裁决")
    lines.append("")
    anchor_rows = [
        row for row in result["segment_outcomes"]
        if row["scenario_tag"] not in ("filler", "baseline")
    ]
    lines.append(md_table(
        ["事件", "设备/序号", "段", "场景", "状态", "触发依据", "重传次数", "超时", "快重传", "重复到达", "越界", "交付时刻"],
        [[
            row["event_id"], f"{row['device_id']}#{row['device_seq']}", row["segment_id"],
            row["scenario_tag"], row["status"], row["trigger_basis"], row["retransmit_count"],
            row["timeout_count"], row["fast_retrans_count"], row["duplicate_arrival_count"],
            row["out_of_window_count"], row["first_delivery_time_ms"],
        ] for row in anchor_rows],
    ))
    lines.append("")

    lines.append("## 重传触发记录")
    lines.append("")
    if result["retransmissions"]:
        lines.append(md_table(
            ["重传ID", "事件", "设备/序号", "时刻(ms)", "依据", "触发原因", "重复确认原因", "触发时RTO(ms)", "退避后RTO(ms)", "上一尝试线索"],
            [[
                row["retrans_id"], row["event_id"], f"{row['device_id']}#{row['device_seq']}",
                row["retransmit_time_ms"], row["trigger_basis"], row["trigger_reason"],
                row["duplicate_ack_reason"], row["rto_at_trigger_ms"],
                row.get("rto_after_backoff_ms", "—"), row["previous_attempt_failure_reason"],
            ] for row in result["retransmissions"]],
        ))
    else:
        lines.append("无重传记录。")
    lines.append("")

    lines.append("## RTO 观测与变化")
    lines.append("")
    lines.append("Karn 算法下，覆盖重传样本的确认只记录排除事件；只有首次发送样本更新 SRTT/RTTVAR。")
    lines.append("")
    lines.append(md_table(
        ["RTO记录", "时刻", "范围", "对象", "前值", "后值", "触发", "样本归属", "RTT样本", "SRTT", "RTTVAR"],
        [[
            row["rto_event_id"], row["time_ms"], row["scope_type"], row["scope_id"],
            row["before_rto_ms"], row["after_rto_ms"], row["trigger_kind"],
            row["sample_attribution"], row.get("rtt_sample_ms", "—"),
            row.get("smoothed_rtt_ms", "—"), row.get("rtt_variance_ms", "—"),
        ] for row in result["rto_events"]],
    ))
    lines.append("")

    lines.append("## 接收端还原与异常清单")
    lines.append("")
    lines.append(f"- 唯一还原交付序列：`reports/restored_sequence.csv`，共 {len(result['deliveries'])} 条。")
    lines.append(f"- 逐条比对：`reports/sequence_comparison.csv`。")
    lines.append(f"- 重复交付清单：`reports/duplicate_delivery_list.csv`，共 {len(result['duplicates'])} 条。")
    lines.append(f"- 越界记录：`reports/out_of_window_records.csv`，共 {len(result['out_of_window'])} 条。")
    lines.append("")
    if result["duplicates"]:
        lines.append(md_table(
            ["重复ID", "事件", "设备/序号", "到达时刻", "尝试", "类型", "接收端下一序号", "处置"],
            [[
                row["duplicate_id"], row["event_id"], f"{row['device_id']}#{row['device_seq']}",
                row["arrival_time_ms"], row["attempt"], row["duplicate_type"],
                row["receiver_next_seq"], "去重抑制，台账只写一次",
            ] for row in result["duplicates"]],
        ))
        lines.append("")
    if result["out_of_window"]:
        lines.append(md_table(
            ["越界ID", "事件", "设备/序号", "到达时刻", "窗口[起,止]", "下一序号", "处置"],
            [[
                row["out_of_window_id"], row["event_id"], f"{row['device_id']}#{row['device_seq']}",
                row["arrival_time_ms"], f"[{row['window_start_seq']},{row['window_end_seq']}]",
                row["receiver_next_seq"], row["action"],
            ] for row in result["out_of_window"]],
        ))
        lines.append("")

    lines.append("## 吞吐与有效载荷占比")
    lines.append("")
    lines.append("### 分设备")
    lines.append("")
    lines.append(md_table(
        ["设备", "事件", "首传字节", "重传字节", "总发送字节", "交付字节", "发送吞吐 B/s", "接收交付吞吐 B/s", "有效率", "重传开销%"],
        [[
            row["scope_id"], row["event_count"], row["first_send_bytes"], row["retransmit_bytes"],
            row["total_sent_bytes"], row["delivered_unique_payload_bytes"],
            row["sender_throughput_Bps"], row["receiver_delivery_throughput_Bps"],
            f"{row['payload_efficiency']:.4f}", f"{row['retransmit_overhead_percent']:.2f}",
        ] for row in result["throughput"]["by_device"]],
    ))
    lines.append("")
    lines.append("### 分链路段")
    lines.append("")
    lines.append(md_table(
        ["链路段", "事件", "首传字节", "重传字节", "总发送字节", "交付字节", "发送吞吐 B/s", "接收交付吞吐 B/s", "有效率", "重传开销%"],
        [[
            row["scope_id"], row["event_count"], row["first_send_bytes"], row["retransmit_bytes"],
            row["total_sent_bytes"], row["delivered_unique_payload_bytes"],
            row["sender_throughput_Bps"], row["receiver_delivery_throughput_Bps"],
            f"{row['payload_efficiency']:.4f}", f"{row['retransmit_overhead_percent']:.2f}",
        ] for row in result["throughput"]["by_segment"]],
    ))
    lines.append("")
    overall = result["throughput"]["overall"]
    lines.append(
        f"- 丢包/重传额外字节：重传载荷 `{overall['extra_retransmit_bytes']}` B；"
        f"丢失尝试载荷 `{overall['lost_attempt_bytes']}` B；"
        f"重复到达载荷 `{overall['duplicate_arrival_bytes']}` B；"
        f"越界丢弃载荷 `{overall['out_of_window_bytes']}` B。"
    )
    lines.append("")
    lines.append("完整逐行账目见同目录 CSV 与 `verdict.db`；归因结论运行 `attribute` 子命令生成。")
    return "\n".join(lines) + "\n"
