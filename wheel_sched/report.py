"""结果落盘（CSV/JSON/Markdown）与抽取准确率评估。"""
from __future__ import annotations

import csv
import json
import os
from collections import Counter
from typing import Any, Optional

from .extract import DefectEvent


def write_csv(path: str, rows: list[dict[str, Any]], fieldnames: Optional[list[str]] = None) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    if not rows:
        # 空表也写表头（调用方提供 fieldnames）。
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fieldnames or [])
            writer.writeheader()
        return
    if fieldnames is None:
        fieldnames = list(rows[0].keys())
    with open(path, "w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)


def write_json(path: str, payload: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, default=str)


def evaluate_extraction(
    events: list[DefectEvent], ground_truth: dict[str, Any]
) -> dict[str, Any]:
    """以人工标注为基准评估事件抽取准确率（事件级精确匹配）。

    匹配键：(record_id, defect_type, severity, mileage_km)，使用多重集计数，
    同时给出精确率/召回率/F1 与逐条差异，供验收脚本断言。
    """
    truth_keys: Counter[tuple] = Counter()
    truth_records: dict[str, list[dict]] = {}
    for record in ground_truth.get("records", []):
        rid = record["record_id"]
        truth_records[rid] = record.get("events", [])
        for event in record.get("events", []):
            truth_keys[(rid, event["type"], event.get("severity"), event.get("mileage_km"))] += 1

    pred_keys: Counter[tuple] = Counter()
    for event in events:
        pred_keys[(event.record_id, event.defect_type, event.severity, event.mileage_km)] += 1

    tp = sum((truth_keys & pred_keys).values())
    pred_total = sum(pred_keys.values())
    truth_total = sum(truth_keys.values())
    precision = tp / pred_total if pred_total else 0.0
    recall = tp / truth_total if truth_total else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

    missing = []
    extra = []
    for key, count in (truth_keys - pred_keys).items():
        missing.append({"key": list(key), "count": count})
    for key, count in (pred_keys - truth_keys).items():
        extra.append({"key": list(key), "count": count})

    # 记录级准确率：该记录的事件集合完全一致。
    record_total = len(truth_records)
    record_exact = 0
    pred_by_record: dict[str, Counter] = {}
    for event in events:
        pred_by_record.setdefault(event.record_id, Counter())[
            (event.defect_type, event.severity, event.mileage_km)
        ] += 1
    for rid, expected in truth_records.items():
        expected_counter = Counter(
            (e["type"], e.get("severity"), e.get("mileage_km")) for e in expected
        )
        if expected_counter == pred_by_record.get(rid, Counter()):
            record_exact += 1

    return {
        "truth_event_count": truth_total,
        "predicted_event_count": pred_total,
        "true_positive": tp,
        "precision": round(precision, 6),
        "recall": round(recall, 6),
        "f1": round(f1, 6),
        "record_count": record_total,
        "record_exact_count": record_exact,
        "record_exact_accuracy": round(record_exact / record_total, 6) if record_total else 0.0,
        "missing_events": missing,
        "extra_events": extra,
    }


def render_markdown(result: dict[str, Any]) -> str:
    meta = result["meta"]
    obj = result["objective"]
    lines: list[str] = []
    lines.append("# 轮对检修调度方案报告")
    lines.append("")
    lines.append(f"- 运行标签：`{meta.get('label')}`（run_id={meta.get('run_id')}）")
    lines.append(f"- 数据目录：`{meta.get('data_dir')}`")
    lines.append(
        f"- 检修窗口：{meta.get('window_start_iso')} ~ {meta.get('window_end_iso')}"
        f"（共 {meta.get('window_len_min')} 分钟）"
    )
    lines.append(
        f"- 求解器：{meta.get('solver_status')}；时间预算 {meta.get('budget_sec')}s，"
        f"实际用时 {meta.get('elapsed_sec')}s，种子 {meta.get('seed')}"
    )
    lines.append(
        f"- 最优性：{'已由穷举核对一致' if meta.get('exhaustive_verified') and meta.get('reached_optimum') else '启发式返回当前最优可行方案，未证明全局最优'}"
    )
    lines.append("")
    lines.append("## 目标值")
    lines.append("")
    lines.append(f"- 总目标（加权等待 + 切换成本）：**{obj['total']:.4f}**")
    lines.append(f"- 加权等待分量：{obj['wait_component']:.4f}")
    lines.append(f"- 工位切换分量：{obj['switch_component']:.4f}")
    if result.get("exhaustive"):
        ex = result["exhaustive"]
        lines.append(
            f"- 小规模穷举核对：枚举 {ex['schedules_evaluated']} 个方案，"
            f"可行 {ex['feasible_schedules']} 个，穷举最优 {ex['optimum_objective']:.4f}，"
            f"启发式 {ex['heuristic_objective']:.4f}，一致={ex['matches']}"
        )
    lines.append("")

    if result.get("extraction_accuracy"):
        acc = result["extraction_accuracy"]
        lines.append("## 缺陷抽取准确率（对照人工标注）")
        lines.append("")
        lines.append(
            f"- 事件级 P/R/F1：{acc['precision']:.4f} / {acc['recall']:.4f} / {acc['f1']:.4f}"
            f"（标注 {acc['truth_event_count']}，抽取 {acc['predicted_event_count']}，TP {acc['true_positive']}）"
        )
        lines.append(
            f"- 记录级完全一致：{acc['record_exact_count']}/{acc['record_count']}"
        )
        lines.append("")

    lines.append("## 检修顺序与工位分配")
    lines.append("")
    lines.append("| 工位内顺序 | 轮对 | 工位 | 人员 | 开始 | 结束 | 等待(min) | 等级 | 权重 | 风险分 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    for plan in sorted(result["plan"], key=lambda p: (p["station_id"], p["order_index"])):
        lines.append(
            f"| {plan['order_index'] + 1} | {plan['wheel_id']} | {plan['station_id']} "
            f"({plan['station_name']}) | {plan['person_name']} | {plan['start_iso'][11:16]} "
            f"| {plan['end_iso'][11:16]} | {plan['wait_min']} | {plan['severity']} | "
            f"{plan['priority_weight']:.4f} | {plan['risk_score']:.2f} |"
        )
    lines.append("")

    lines.append("## 优先复核清单（按风险分降序）")
    lines.append("")
    lines.append("| 排名 | 轮对 | 风险分 | 等待(min) | 优先级权重 | 处置建议 | 优先复核 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    action_by_wheel = {d["wheel_id"]: d["action"] for d in result["dispositions"]}
    for entry in result["review_list"]:
        lines.append(
            f"| {entry['rank']} | {entry['wheel_id']} | {entry['risk_score']:.2f} "
            f"(核对 {entry['risk_check']:.2f}) | {entry['wait_min']} | "
            f"{entry['priority_weight']:.4f} | {action_by_wheel.get(entry['wheel_id'], '')} | "
            f"{'是' if entry['priority_review'] else ''} |"
        )
    lines.append("")

    lines.append("## 约束违背与异常清单")
    lines.append("")
    if not result["violations"]:
        lines.append("未发现约束违背。")
    else:
        lines.append(
            "| 类别 | 级别 | 轮对 | 工位 | 时段 | 说明 | 最小修正建议 |"
        )
        lines.append("| --- | --- | --- | --- | --- | --- | --- |")
        for v in result["violations"]:
            time_range = v.get("time_range") or (
                f"{v['start_iso'][11:16]}~{v['end_iso'][11:16]}" if v.get("start_iso") else ""
            )
            detail = v["detail"].replace("|", "／").replace("\n", " ")
            suggestion = v["suggestion"].replace("|", "／").replace("\n", " ")
            lines.append(
                f"| {v['category']} | {v['severity']} | {v.get('wheel_id') or ''} | "
                f"{v.get('station_id') or ''} | {time_range} | {detail} | {suggestion} |"
            )
    lines.append("")

    lines.append("## 隔离记录")
    lines.append("")
    if not result["quarantine"]:
        lines.append("无隔离记录。")
    else:
        lines.append("| 记录 | 轮对 | 原因 | 说明 |")
        lines.append("| --- | --- | --- | --- |")
        for q in result["quarantine"]:
            lines.append(
                f"| {q['record_id']} | {q['wheel_id']} | {q['reason_code']} | "
                f"{q['reason_detail'].replace('|', '／')} |"
            )
    lines.append("")
    return "\n".join(lines)
