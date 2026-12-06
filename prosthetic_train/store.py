"""记录文件、检查点与 CSV 导出。

- 记录文件（JSON，路径由 ``--output`` 指定）保存各时刻关节状态、唯一执行序列、
  裁决日志、异常事件与（修订流程的）比对结论。
- 检查点文件与记录同目录、后缀 ``.checkpoint.json``，每个时刻完成后原子落盘，
  保存完整运行时状态（关节角度/疲劳、保护锁存、顺延队列、已产生账目），供重启续算。
- 同名伴生 CSV：``ledger.csv`` / ``events.csv`` / ``arbitration.csv``，便于表格复核。
"""

from __future__ import annotations

import csv
import os
from typing import Any

from .config import ACTIONS_FILE, JOINTS_FILE, RULES_FILE, Config
from .fp import dump_json, load_json, sha256_file


def config_fingerprint(config: Config) -> dict[str, str]:
    base = config.config_dir
    fingerprints: dict[str, str] = {}
    for filename in (JOINTS_FILE, ACTIONS_FILE, RULES_FILE):
        path = os.path.join(base, filename)
        if os.path.isfile(path):
            fingerprints[filename] = sha256_file(path)
    return fingerprints


def checkpoint_path_for(record_path: str) -> str:
    return record_path + ".checkpoint.json"


def save_record(record_path: str, record: dict[str, Any]) -> None:
    dump_json(record_path, record)
    export_csvs(os.path.dirname(os.path.abspath(record_path)), record)


def read_record(record_path: str) -> dict[str, Any]:
    return load_json(record_path)


def save_checkpoint(record_path: str, checkpoint: dict[str, Any]) -> str:
    path = checkpoint_path_for(record_path)
    dump_json(path, checkpoint)
    return path


def read_checkpoint(record_path: str) -> dict[str, Any]:
    return load_json(checkpoint_path_for(record_path))


def checkpoint_exists(record_path: str) -> bool:
    return os.path.isfile(checkpoint_path_for(record_path))


def export_csvs(out_dir: str, record: dict[str, Any]) -> None:
    os.makedirs(out_dir, exist_ok=True)
    scale = record.get("fixed_point_scale", 1000)

    ledger_path = os.path.join(out_dir, "ledger.csv")
    with open(ledger_path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "t", "joint", "joint_name", "level",
            "angle_fp", "angle_deg", "angle_clamped",
            "fatigue_fp", "fatigue", "fatigue_phase",
            "action_torque_fp", "action_torque_Nm",
            "fatigue_contrib_fp", "fatigue_contrib_Nm",
            "demand_fp", "demand_Nm",
            "limit_fp", "limit_Nm", "safety_fp", "safety_Nm",
            "applied_fp", "applied_Nm", "protection_code", "protection_active",
        ])
        joint_meta = record.get("structure_summary", {}).get("joints", {})
        for tick in record["ticks"]:
            for jid, row in tick["joints"].items():
                meta = joint_meta.get(jid, {})
                writer.writerow([
                    tick["t"], jid, meta.get("name", ""), meta.get("level", ""),
                    row["angle_fp"], f"{row['angle_fp'] / scale:.3f}", row["angle_clamped"],
                    row["fatigue_fp"], f"{row['fatigue_fp'] / scale:.3f}", row.get("fatigue_phase", ""),
                    row["action_torque_fp"], f"{row['action_torque_fp'] / scale:.3f}",
                    row["fatigue_contrib_fp"], f"{row['fatigue_contrib_fp'] / scale:.3f}",
                    row["demand_fp"], f"{row['demand_fp'] / scale:.3f}",
                    row["limit_fp"], f"{row['limit_fp'] / scale:.3f}",
                    row["safety_fp"], f"{row['safety_fp'] / scale:.3f}",
                    row["applied_fp"], f"{row['applied_fp'] / scale:.3f}",
                    row.get("protection_code") or "", row.get("protection_active", False),
                ])

    events_path = os.path.join(out_dir, "events.csv")
    with open(events_path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "event_id", "t", "joint", "joint_name", "level",
            "demand_Nm", "safety_Nm", "limit_Nm", "excess_over_safety_Nm",
            "hard_limit_breach", "action_torque_Nm", "fatigue_contrib_Nm",
            "fatigue_level", "source_actions", "verdict", "attribution_basis",
            "protection_code", "protection_label", "applied_Nm",
        ])
        for event in record.get("events", []):
            attr = event.get("attribution", {})
            writer.writerow([
                event["event_id"], event["t"], event["joint"], event.get("joint_name", ""),
                event.get("level", ""),
                f"{event['demand_fp'] / scale:.3f}", f"{event['safety_fp'] / scale:.3f}",
                f"{event['limit_fp'] / scale:.3f}", f"{event['excess_over_safety_fp'] / scale:.3f}",
                event["hard_limit_breach"],
                f"{event['action_torque_fp'] / scale:.3f}",
                f"{event['fatigue_contrib_fp'] / scale:.3f}",
                f"{event['fatigue_level_fp'] / scale:.3f}",
                "|".join(event.get("source_action_ids", [])),
                attr.get("verdict", ""), attr.get("basis", ""),
                event.get("protection_code", ""), event.get("protection_label", ""),
                f"{event.get('applied_fp', 0) / scale:.3f}",
            ])

    arb_path = os.path.join(out_dir, "arbitration.csv")
    with open(arb_path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "t", "order", "action_id", "action_name", "joint", "priority",
            "outcome", "provenance", "deferred_from", "basis_rule_id", "reason",
        ])
        for decision in record.get("decisions", []):
            writer.writerow([
                decision["t"], decision.get("order") if decision.get("order") is not None else "",
                decision["action_id"], decision.get("action_name", ""), decision.get("joint", ""),
                decision.get("priority", ""), decision["outcome"],
                decision.get("provenance", "natural"),
                decision.get("deferred_from") if decision.get("deferred_from") is not None else "",
                decision.get("basis_rule_id") or "", decision.get("reason", ""),
            ])


def render_text_report(record: dict[str, Any]) -> str:
    """生成人类可读的逐时刻账目文本（同时打印到 stdout 与 report.txt）。"""
    scale = record.get("fixed_point_scale", 1000)
    lines: list[str] = []
    lines.append("=" * 104)
    lines.append(f"假肢训练逐时刻账目  format={record.get('format')}  seed={record.get('seed')} "
                 f"horizon={record.get('horizon')}  scale=1/{scale}")
    lines.append("=" * 104)
    header = f"{'t':>2} | {'joint':<6} | {'angle°':>8} | {'fatigue':>7} | {'actTorq':>8} | {'fatTorq':>8} | {'demand':>8} | {'applied':>8} | protect"
    lines.append(header)
    lines.append("-" * 104)
    for tick in record["ticks"]:
        for jid, row in tick["joints"].items():
            lines.append(
                f"{tick['t']:>2} | {jid:<6} | {row['angle_fp'] / scale:>8.3f} | "
                f"{row['fatigue_fp'] / scale:>7.3f} | {row['action_torque_fp'] / scale:>8.3f} | "
                f"{row['fatigue_contrib_fp'] / scale:>8.3f} | {row['demand_fp'] / scale:>8.3f} | "
                f"{row['applied_fp'] / scale:>8.3f} | {row.get('protection_code') or '-'}"
            )
        seq = tick.get("execution_sequence", [])
        if seq:
            lines.append("       执行序列: " + " -> ".join(
                f"#{item['order']}{item['action_id']}(p{item['priority']}"
                + (f",defer@{item['deferred_from']}" if item.get("deferred_from") is not None else "")
                + ")" for item in seq))
        for decision in tick.get("decisions", []):
            if decision["outcome"] != "executed":
                lines.append(f"       裁决: [{decision['outcome']}] {decision['action_id']} @t={decision['t']} "
                             f"— {decision['reason']}")
        for event in record.get("events", []):
            if event["t"] == tick["t"]:
                attr = event.get("attribution", {})
                lines.append(
                    f"       !! 事件 {event['event_id']} {event['joint']} demand={event['demand_fp'] / scale:.3f}N·m "
                    f"safety={event['safety_fp'] / scale:.3f} sources={','.join(event['source_action_ids'])} "
                    f"fatigue+={event['fatigue_contrib_fp'] / scale:.3f} verdict={attr.get('verdict')} "
                    f"protect={event['protection_code']} applied={event.get('applied_fp', 0) / scale:.3f}"
                )
    lines.append("-" * 104)
    lines.append(f"异常受力事件合计: {len(record.get('events', []))}")
    for event in record.get("events", []):
        attr = event.get("attribution", {})
        lines.append(f"  - {event['event_id']} t={event['t']} {event['joint']}({event.get('joint_name', '')}, "
                     f"level={event['level']}) 归因={attr.get('verdict')}")
        lines.append(f"      依据: {attr.get('basis')}")
        lines.append(f"      保护: {event['protection_code']}《{event['protection_label']}》")
    comparison = record.get("comparison")
    if comparison:
        lines.append("-" * 104)
        lines.append(f"局部/全量比对: consistent={comparison.get('consistent')} "
                     f"diffs={comparison.get('diff_count')} events_consistent={comparison.get('events_consistent')}")
        if comparison.get("first_divergence_summary"):
            lines.append("  " + comparison["first_divergence_summary"])
            if comparison.get("divergence_explanation"):
                lines.append("  " + comparison["divergence_explanation"])
    lines.append("=" * 104)
    return "\n".join(lines)
